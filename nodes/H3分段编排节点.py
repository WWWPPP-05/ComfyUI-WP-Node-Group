# -*- coding: utf-8 -*-
"""H3 分段编排节点 v0.1（骨架 + 单段采样）。

把「MiniMax H3 参考生成视频 + 自定义采样器(高级)」这条链路收进一个节点，
后续版本在此骨架上叠加：多段卡片式分段、段间 prev_latent 自动衔接、
视频拼接直接出成片。

当前 v0.1 能力：
- 公共资源输入：model / clip / video_vae / audio_vae（可选）
- 尺寸三控件：宽高比(下拉) + 百万像素 + 倍数 → 联动换算 width/height
- 时长：直接填「秒」，内部换算成 24fps 帧数并 snap 到 H3 的 17k+5 网格
- 采样：内部调用官方核心 MiniMaxH3ReferenceToVideo + SamplerCustomAdvanced
- 输出：单段 latent

采样器高级内部固定用：RandomNoise + BasicGuider + KSamplerSelect + ManualSigmas
（与你现有工作流一致的配置，后续可把 seed/sigmas/sampler 提为节点输入）。
"""
import math
import os
import re
import threading
from collections import OrderedDict

import torch

import nodes
import folder_paths
import comfy.samplers
import comfy.sd
import comfy.utils
import comfy.model_management
from comfy.utils import ProgressBar
from comfy_api.latest import io
from comfy_api.latest import InputImpl

# 官方核心节点类（内部直接复用，避免重复实现采样链路）
from comfy_extras.nodes_minimax_h3 import MiniMaxH3ReferenceToVideo
from comfy_extras.nodes_audio import load as _load_audio_waveform
from comfy_extras.nodes_custom_sampler import (
    BasicGuider,
    BasicScheduler,
    KSamplerSelect,
    RandomNoise,
    SamplerCustomAdvanced,
)

# 自有节点：段间衔接（prev_latent 续接）+ 视频拼接（多段解码裁剪成片）
from .H3段间衔接节点 import H3SegmentBridge
from .H3视频拼接节点 import H3VideoConcat


# ── 后台监控让路：本节点是多段长任务，运行期间暂停「输出监测 + 素材库校准」
#    等后台重 I/O，避免与采样抢 CPU/磁盘（用户诉求：运行工作流时不要监控）。
#    全部 try/except 兜底：相关模块/单例不存在或异常时静默跳过，绝不影响采样。──
def _pause_background_monitors():
    try:
        from ..asset_output_monitor import output_monitor
        output_monitor.pause()
    except Exception:
        pass
    try:
        from ..asset_library import asset_library
        asset_library.pause_background()
    except Exception:
        pass


def _resume_background_monitors():
    try:
        from ..asset_output_monitor import output_monitor
        output_monitor.resume()
    except Exception:
        pass
    try:
        from ..asset_library import asset_library
        asset_library.resume_background()
    except Exception:
        pass


# ── LoRA 缓存加载（复用 LoRA堆加载器节点 的逻辑，模块级 LRU 缓存）──
_LORA_CACHE = OrderedDict()
_LORA_LOCK = threading.Lock()
_LORA_CACHE_MAX = 5


def _load_lora_cached(lora_name):
    """带 LRU 缓存加载 LoRA 权重，文件不存在返回 None。"""
    lora_path = folder_paths.get_full_path("loras", lora_name)
    if lora_path is None:
        return None
    try:
        mtime = os.path.getmtime(lora_path)
    except OSError:
        return None
    with _LORA_LOCK:
        entry = _LORA_CACHE.get(lora_name)
        if entry is not None and entry[0] == mtime:
            _LORA_CACHE.move_to_end(lora_name)
            return entry[1]
    lora = comfy.utils.load_torch_file(lora_path, safe_load=True)
    try:
        mtime = os.path.getmtime(lora_path)
    except OSError:
        pass
    with _LORA_LOCK:
        _LORA_CACHE[lora_name] = (mtime, lora)
        _LORA_CACHE.move_to_end(lora_name)
        while len(_LORA_CACHE) > _LORA_CACHE_MAX:
            _LORA_CACHE.popitem(last=False)
    return lora


def _apply_lora(model, lora_name, strength):
    """把单个 LoRA 应用到模型（clone 后打补丁），失败返回原模型。"""
    if not lora_name or lora_name in ("无", "（暂无LoRA）"):
        return model
    try:
        strength = float(strength) if strength is not None else 1.0
    except (TypeError, ValueError):
        strength = 1.0
    strength = max(-4.0, min(4.0, strength))
    if strength == 0.0:
        return model
    try:
        lora = _load_lora_cached(lora_name)
    except Exception as e:
        print(f"[WP H3分段编排] LoRA \"{lora_name}\" 加载失败: {e}")
        return model
    if lora is None:
        print(f"[WP H3分段编排] LoRA \"{lora_name}\" 找不到文件")
        return model
    try:
        model, _ = comfy.sd.load_lora_for_models(model, None, lora, strength, 0)
    except Exception as e:
        print(f"[WP H3分段编排] LoRA \"{lora_name}\" 应用失败: {e}")
    return model


def _apply_loras(model, loras):
    """把一组 LoRA 逐个叠加到模型上（每段独立生效，按列表顺序依次打补丁）。

    loras 支持两种形态：
    - 列表：`[{"name": "...", "strength": 1.0}, ...]`
    - 兼容旧格式：`{"lora": "...", "lora_strength": 1.0}` 单条（走 _apply_lora）
    """
    if not loras:
        return model
    # 兼容旧单字段格式（前端升级前的存量数据）
    if isinstance(loras, dict):
        name = loras.get("lora") or loras.get("name") or ""
        strength = loras.get("lora_strength", loras.get("strength", 1.0))
        return _apply_lora(model, name, strength)
    if not isinstance(loras, list):
        return model
    out = model
    for item in loras:
        if not isinstance(item, dict):
            continue
        name = (item.get("name") or "").strip()
        if not name:
            continue
        strength = item.get("strength", 1.0)
        out = _apply_lora(out, name, strength)
    return out

# ── 参考媒体加载缓存：同名文件跨段只加载/解码一次 ──
# 逐段重复 load_image / VideoFromFile / load_audio 是纯重复 I/O（尤其参考图会被
# 每段重新 VAE 编码 + CLIP 视觉编码，编码在官方节点内部、无法缓存，但加载/解码
# 可以）。按「文件名 → (mtime, 结果)」缓存，文件变更自动失效。
# 使用 LRU 上限避免长任务/多次 run 时缓存无界增长（参考视频张量单条可达数百 MB）。
_REF_MEDIA_CACHE = OrderedDict()
_REF_MEDIA_LOCK = threading.Lock()
_REF_MEDIA_CACHE_MAX = 32


def _ref_media_put(key, mtime, value):
    """带 LRU 淘汰写入参考媒体缓存。"""
    with _REF_MEDIA_LOCK:
        _REF_MEDIA_CACHE[key] = (mtime, value)
        _REF_MEDIA_CACHE.move_to_end(key)
        while len(_REF_MEDIA_CACHE) > _REF_MEDIA_CACHE_MAX:
            _REF_MEDIA_CACHE.popitem(last=False)

FPS = 24.0

# 宽高比下拉选项（与官方 ResolutionSelector 对齐）
ASPECT_RATIO_OPTIONS = [
    "1:1 (Square)",
    "2:3 (Portrait Photo)",
    "3:2 (Photo)",
    "3:4 (Portrait Standard)",
    "4:3 (Standard)",
    "9:16 (Portrait Widescreen)",
    "16:9 (Widescreen)",
    "21:9 (Ultrawide)",
]
ASPECT_RATIOS = {
    "1:1 (Square)": (1, 1),
    "2:3 (Portrait Photo)": (2, 3),
    "3:2 (Photo)": (3, 2),
    "3:4 (Portrait Standard)": (3, 4),
    "4:3 (Standard)": (4, 3),
    "9:16 (Portrait Widescreen)": (9, 16),
    "16:9 (Widescreen)": (16, 9),
    "21:9 (Ultrawide)": (21, 9),
}


def _seconds_to_length(seconds):
    """秒 → H3 帧数（24fps），snap 到 17k+5 网格，不再封顶 158 帧。

    吸附方向与官方 `align_frame_count`（while n%17!=5: n+=1）一致：向上吸附 ceil。
      5 + 17 * ceil((max(5, round(秒*24)) - 5) / 17)

    向上吸附保证「实际时长 ≥ 请求时长」：9s→226 帧(9.42s)，不会像就近吸附那样
    落到 209 帧(8.71s) 导致出片偏短（播放器显示 0:08 的「少一秒」根因）。

    上限不再在此函数内硬编码：单段 = 不封顶（超出训练区间由调用方告警）；
    多段 = 调用方按 15s（362 帧，官方 trained range 上界）截断。段间引导的
    锚区机制与段长无关，故放开不影响接缝质量。

    配对表（向上吸附，无封顶）：
      3s→73  4s→107  5s→124  6s→158  7s→175  8s→192  9s→226
      10s→243  11s→277  12s→294  13s→328  14s→345  15s→362
    """
    try:
        sec = float(seconds)
    except (TypeError, ValueError):
        sec = 5.0
    frames = max(5, round(sec * FPS))
    snapped = 5 + 17 * math.ceil((frames - 5) / 17)
    return max(5, snapped)


def _resolution(aspect_ratio, megapixels, multiple):
    """尺寸三控件联动，等价官方 ResolutionSelector.execute 的算法。

    scale = sqrt(megapixels * 1024^2 / (w_ratio * h_ratio))
    width  = round(w_ratio * scale / multiple) * multiple
    """
    w_ratio, h_ratio = ASPECT_RATIOS.get(aspect_ratio, (16, 9))
    try:
        mp = float(megapixels)
    except (TypeError, ValueError):
        mp = 1.0
    try:
        mult = int(multiple)
    except (TypeError, ValueError):
        mult = 8
    if mult < 1:
        mult = 8
    total_pixels = mp * 1024 * 1024
    scale = math.sqrt(total_pixels / (w_ratio * h_ratio))
    width = round(w_ratio * scale / mult) * mult
    height = round(h_ratio * scale / mult) * mult
    return max(32, width), max(32, height)


class H3SegmentDirector:
    """🐳 WP H3分段编排 — 单段采样骨架。"""

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "model": ("MODEL", {"tooltip": "MiniMax H3 UNET"}),
                "clip": ("CLIP", {"tooltip": "qwen3vl CLIP"}),
                "video_vae": ("VAE", {"tooltip": "H3 视频 VAE"}),
                "宽高比": (ASPECT_RATIO_OPTIONS, {"default": "16:9 (Widescreen)", "tooltip": "输出画面宽高比"}),
                "百万像素": ("FLOAT", {"default": 1.0, "min": 0.1, "max": 16.0, "step": 0.01, "tooltip": "目标总像素（1.0 ≈ 1024×1024）"}),
                "倍数": ("INT", {"default": 8, "min": 8, "max": 128, "step": 4, "tooltip": "分辨率对齐到该倍数的最近整数"}),
                "noise_seed": ("INT", {"default": 112, "min": 0, "max": 0xffffffffffffffff, "tooltip": "随机噪声种子"}),
                "采样器": (comfy.samplers.SAMPLER_NAMES, {"default": "er_sde", "tooltip": "采样器"}),
                "调度器": (comfy.samplers.SCHEDULER_NAMES, {"default": "normal", "tooltip": "调度器（仅当未接入 sigmas 时生效）"}),
                "步数": ("INT", {"default": 20, "min": 1, "max": 10000, "tooltip": "采样步数（仅当未接入 sigmas 时生效）"}),
                # 用自由字符串代替枚举 combo，避免前端拖放把文件名误写进该下拉框后
                # 触发框架层「Value not in list」校验（该校验发生在 run() 之前，无法在
                # 运行期兜底）。改成 STRING 后不再做枚举校验，脏值在 _run_impl 入口统一
                # 归一化（非 match/max 一律回退 match）。
                "ref_image_size": ("STRING", {"default": "match", "tooltip": "参考图尺寸策略（match / max；非法值自动回退 match）"}),
                "segments_json": ("STRING", {"default": "[]", "multiline": False, "tooltip": "多段数据桥（前端卡片 UI 写入，后端解析）"}),
            },
            "optional": {
                "audio_vae": ("VAE", {"tooltip": "H3 音频 VAE；不接则仅画面"}),
                "sigmas": ("SIGMAS", {"tooltip": "外接噪声表；接入后调度器与步数失效"}),
                "selflift": ("WP_SELFLIFT", {"tooltip": "可选 SelfLift 双采打包对象（来自「🐳 WP H3 SelfLift双采」节点）。接入后每段首次采样变为低清前缀 + 3D lift/像素锚 + 高清尾部；不接则保持原单阶段采样。"}),
                "optimized_prompt": ("STRING", {"default": "", "forceInput": True, "tooltip": "优化好的「总控卡+N段提示词」文本；前端「⚡一键自动分段」按钮读取此值或粘贴框内容"}),
            },
        }

    RETURN_TYPES = ("IMAGE", "AUDIO", "INT")
    RETURN_NAMES = ("images", "audio", "frame_count")
    FUNCTION = "run"
    CATEGORY = "🐳 WP_Node/📽️ 视频"

    def _load_ref_images(self, ref_image_files, ref_image_size, width, height):
        """参考图文件名列表 → {ref_image_0: tensor, ...}（MiniMaxH3 期望 [B,H,W,C]）。

        同名文件跨段只解码一次（参考图在多段间复用是常态，逐段 load_image 纯属
        重复 I/O + 解码）。
        """
        ref_images = {}
        if not ref_image_files:
            return ref_images
        loader = nodes.LoadImage()
        for i, fname in enumerate(ref_image_files):
            try:
                img_tensor = self._cached_image(fname, loader)
                if img_tensor is None:
                    continue
                ref_images[f"ref_image_{i}"] = img_tensor
            except Exception as e:
                print(f"[WP H3分段编排] 参考图 {fname} 加载失败: {e}")
        return ref_images

    @staticmethod
    def _cached_image(fname, loader):
        """带 mtime 失效的参考图加载缓存（返回 [N,H,W,C] 张量；失败返回 None）。"""
        path = folder_paths.get_annotated_filepath(fname)
        try:
            mtime = os.path.getmtime(path)
        except OSError:
            return None
        key = f"img:{fname}"
        with _REF_MEDIA_LOCK:
            hit = _REF_MEDIA_CACHE.get(key)
            if hit is not None and hit[0] == mtime:
                return hit[1]
        try:
            tensor = loader.load_image(fname)[0]
        except Exception:
            return None
        _ref_media_put(key, mtime, tensor)
        return tensor

    def _load_ref_videos(self, ref_video_files):
        """参考视频文件名列表 → (ref_videos, ref_video_audios)。

        ref_videos:  {ref_video_0: 帧张量 [N,H,W,C], ...}（24fps，至少 5 帧）
        ref_video_audios: {ref_video_audio_0: {waveform, sample_rate}, ...}（视频自带音轨，与 ref_video_N 配对）
        """
        ref_videos = {}
        ref_video_audios = {}
        if not ref_video_files:
            return ref_videos, ref_video_audios
        for i, fname in enumerate(ref_video_files):
            try:
                key = f"vid:{fname}"
                video_path = folder_paths.get_annotated_filepath(fname)
                try:
                    mtime = os.path.getmtime(video_path)
                except OSError:
                    mtime = None
                with _REF_MEDIA_LOCK:
                    hit = _REF_MEDIA_CACHE.get(key)
                    if hit is not None and hit[0] == mtime:
                        frames, soundtrack = hit[1]
                        ref_videos[f"ref_video_{i}"] = frames
                        if soundtrack is not None:
                            ref_video_audios[f"ref_video_audio_{i}"] = soundtrack
                        continue
                source = InputImpl.VideoFromFile(video_path)
                comps = source.get_components()
                frames = comps.images  # [N,H,W,C] 帧张量
                if frames is None or frames.shape[0] < 5:
                    print(f"[WP H3分段编排] 参考视频 {fname} 帧数不足 5，跳过")
                    continue
                soundtrack = None
                if comps.audio is not None:
                    soundtrack = {
                        "waveform": comps.audio["waveform"],
                        "sample_rate": comps.audio["sample_rate"],
                    }
                _ref_media_put(key, mtime, (frames, soundtrack))
                ref_videos[f"ref_video_{i}"] = frames
                if soundtrack is not None:
                    ref_video_audios[f"ref_video_audio_{i}"] = soundtrack
            except Exception as e:
                print(f"[WP H3分段编排] 参考视频 {fname} 加载失败: {e}")
        return ref_videos, ref_video_audios

    def _load_ref_audios(self, ref_audio_files):
        """独立参考音频文件名列表 → {ref_audio_0: {waveform, sample_rate}, ...}。"""
        ref_audios = {}
        if not ref_audio_files:
            return ref_audios
        for i, fname in enumerate(ref_audio_files):
            try:
                key = f"aud:{fname}"
                audio_path = folder_paths.get_annotated_filepath(fname)
                try:
                    mtime = os.path.getmtime(audio_path)
                except OSError:
                    mtime = None
                with _REF_MEDIA_LOCK:
                    hit = _REF_MEDIA_CACHE.get(key)
                    if hit is not None and hit[0] == mtime:
                        ref_audios[f"ref_audio_{i}"] = hit[1]
                        continue
                waveform, sample_rate = _load_audio_waveform(audio_path)
                entry = {
                    "waveform": waveform.unsqueeze(0),  # [C,L] → [B,C,L]
                    "sample_rate": sample_rate,
                }
                _ref_media_put(key, mtime, entry)
                ref_audios[f"ref_audio_{i}"] = entry
            except Exception as e:
                print(f"[WP H3分段编排] 参考音频 {fname} 加载失败: {e}")
        return ref_audios

    def _sample_segment(self, model, clip, video_vae, audio_vae, prompt, width, height,
                        length, ref_image_size, ref_images,
                        ref_videos=None, ref_video_audios=None, ref_audios=None):
        """对单段执行：参考生成视频 → conditioning + 空 latent（不采样）。"""
        ref_out = MiniMaxH3ReferenceToVideo.execute(
            clip=clip,
            vae=video_vae,
            audio_vae=audio_vae,
            prompt=prompt,
            width=width,
            height=height,
            length=length,
            ref_image_size=ref_image_size,
            ref_images=ref_images,
            ref_videos=ref_videos or {},
            ref_video_audios=ref_video_audios or {},
            ref_audios=ref_audios or {},
        )
        return ref_out.args[0], ref_out.args[1]  # positive, latent

    def run(self, model, clip, video_vae, 宽高比, 百万像素, 倍数,
            noise_seed, 采样器, 调度器, 步数, ref_image_size, segments_json,
            audio_vae=None, sigmas=None, selflift=None, optimized_prompt=None):
        # ── 后台任务让路：采样是多段长任务，先暂停「输出监测 + 素材库校准」等
        #    后台重 I/O，避免它们与采样抢 CPU/磁盘（对齐用户「运行工作流时不要
        #    监控」的诉求）。无论正常返回还是异常退出都在 finally 里恢复。──
        _pause_background_monitors()
        try:
            # ── 兜底显存整理：无论正常返回还是异常退出，都清一次 CUDA 缓存，
            #    避免采样中途失败时 DiT/中间张量显存残留（对齐上游 #221）。──
            try:
                return self._run_impl(
                    model, clip, video_vae, 宽高比, 百万像素, 倍数,
                    noise_seed, 采样器, 调度器, 步数, ref_image_size, segments_json,
                    audio_vae, sigmas, selflift, optimized_prompt,
                )
            finally:
                comfy.model_management.soft_empty_cache()
        finally:
            _resume_background_monitors()

    def _run_impl(self, model, clip, video_vae, 宽高比, 百万像素, 倍数,
                  noise_seed, 采样器, 调度器, 步数, ref_image_size, segments_json,
                  audio_vae, sigmas, selflift=None, optimized_prompt=None):
        # 0. 归一化 ref_image_size：仅接受 match/max，其余（如前端误写入的文件名）回退 match。
        #    这是对「资产库拖放把文件名误灌进该控件」的后端兜底，彻底规避 Value not in list。
        ref_image_size = ref_image_size if ref_image_size in ("match", "max") else "match"

        # 1. 尺寸三控件 → 分辨率
        width, height = _resolution(宽高比, 百万像素, 倍数)

        # 2. 解析所有分段（含可选的「公共参数」段 _common:true）
        import json as _json
        segs = []
        common = None
        try:
            _seg_raw = (segments_json or "").strip()
            parsed = _json.loads(_seg_raw or "[]")
            if isinstance(parsed, list):
                for s in parsed:
                    if isinstance(s, dict):
                        if s.get("_common"):
                            common = s
                        else:
                            segs.append(s)
        except Exception as e:
            raise ValueError(f"WP H3分段编排：segments_json 解析失败（{e}）")
        if not segs:
            raise ValueError("WP H3分段编排：未解析到任何分段（segments_json 为空）")

        # 公共参数（enabled 时对每段生效：媒体按分段绑定子集前置 + 提示词段前/段尾拼接）
        common_enabled = bool(common and common.get("enabled"))
        # I19 公共块（段前/段尾分组）【2026-11-27 公共信息上收配套】
        #   2026-12-04 起前端只保留 段前/段尾 两个输入框；prompt 与 append_text_extra
        #   字段仍保留兼容历史数据（隐藏但运行时继续生效，值为空则无影响）。
        common_prepend = (common.get("prepend_text") or "").strip() if common else ""
        common_append = (common.get("append_text") or "").strip() if common else ""
        common_append_extra = (common.get("append_text_extra") or "").strip() if common else ""
        # 分段绑定【2026-12-04 公共素材绑定下沉配套】：
        #   binding 形如 {"ref_images": {"图N(1-based 填充位)": [段索引(0-based), ...]}, ...}
        #   ——按素材在公共区列表中的填充位置（图N=上传顺序）记录该素材绑定到哪些分段；
        #   缺省条目 = 绑定全部分段（默认规则，兼容历史数据：无 binding 的旧数据行为不变）。
        common_binding = (common.get("binding") or {}) if common else {}

        def _bound_common_files(files, media_key, seg_idx):
            """公共素材按分段绑定子集投喂：返回绑定到第 seg_idx 段的素材子集（保持原顺序）。"""
            filled = [str(x).strip() for x in (files or []) if x and str(x).strip()]
            plan = common_binding.get(media_key) or {}
            out = []
            for pos, fname in enumerate(filled, start=1):
                segs = plan.get(str(pos), plan.get(pos))
                if segs is None:
                    out.append(fname)  # 未配置绑定 → 默认绑定全部分段
                    continue
                if not isinstance(segs, list):
                    segs = [segs]
                try:
                    if any(int(s) == seg_idx for s in segs):
                        out.append(fname)
                except (TypeError, ValueError):
                    out.append(fname)  # 绑定配置损坏 → 兜底为全绑定
            return out

        if common_enabled:
            common_prompt = (common.get("prompt") or "").strip()
            common_ref_images = [str(x).strip() for x in (common.get("ref_images") or []) if x and str(x).strip()]
            common_ref_videos = [str(x).strip() for x in (common.get("ref_videos") or []) if x and str(x).strip()]
            common_ref_audios = [str(x).strip() for x in (common.get("ref_audios") or []) if x and str(x).strip()]
            if common_prompt or common_ref_images or common_ref_videos or common_ref_audios \
                    or common_prepend or common_append or common_append_extra:
                print(f"[WP H3分段编排] 公共参数启用：提示词「{common_prompt[:30]}」，"
                      f"参考图 {len(common_ref_images)} 张，参考视频 {len(common_ref_videos)} 个，"
                      f"参考音频 {len(common_ref_audios)} 个；"
                      f"公共块 段前{len(common_prepend)}字/段尾{len(common_append)}字/非首段{len(common_append_extra)}字")
            else:
                common_enabled = False  # 公共参数为空，视为未启用

        # 3. 组装采样器高级所需对象（一次组装，逐段复用）
        sampler = KSamplerSelect.execute(sampler_name=采样器).args[0]
        # 噪声表：优先外接 sigmas；未接入则用 调度器+步数 生成
        if sigmas is not None:
            sigmas_t = sigmas
        else:
            sigmas_t = BasicScheduler.execute(
                model=model, scheduler=调度器, steps=步数, denoise=1.0,
            ).args[0]

        bridge = H3SegmentBridge()

        seg_latents = []  # 各段采样后的 latent（含 wp_h3_bridge 元数据）
        prev_latent = None

        # 进度条：每段算 1 个刻度，最后拼接再算 1 个刻度
        pbar = ProgressBar(len(segs) + 1)

        for idx, seg in enumerate(segs):
            # 逐段进度提示（采样前）：当前第几段 / 总段数
            pbar.update_absolute(
                idx, len(segs) + 1,
                preview=None,
            )
            prompt = (seg.get("prompt") or "").strip()
            duration = seg.get("duration", 5.0)
            length = _seconds_to_length(duration)
            # 分段模式：单段时长上限 15s（362 帧，官方 trained range 上界），超出截到 362 并告警；
            # 单段模式：不封顶，超出训练区间只告警不拦截（对齐「单段不再出现任何限制」）。
            if len(segs) > 1 and length > 362:
                print(f"[WP H3分段编排] 警告：第 {idx + 1}/{len(segs)} 段 {duration}s → {length} 帧，"
                      f"超过多段上限 15s（362 帧），已截到 362 帧")
                length = 362
            elif length > 362:
                print(f"[WP H3分段编排] 警告：第 {idx + 1}/{len(segs)} 段 {duration}s → {length} 帧，"
                      f"超出训练区间上界 15s（362 帧），质量无官方保障")
            context_frames = str(seg.get("context_frames", 22))
            # 多 LoRA：优先读 loras 列表；兼容旧 lora/lora_strength 单字段
            loras = seg.get("loras")
            lora_name = seg.get("lora") or ""
            lora_strength = seg.get("lora_strength", 1.0)
            # 接缝重绘幅度默认收紧到 0.0（硬锁上一段尾部）：
            # 原默认 0.10 只强锁最后 1~2 个时间片，前段引导帧几乎全自由重绘，
            # 叠加逐段递增 seed 后画面跨段漂移、接缝跳变逐段累积放大（实测
            # 4.4→17.1→22.9→43.3 单调递增）。0.0 让接缝处真正硬锁上一段尾部，
            # 阻断累积漂移。若某段需要更自由的重绘（如动作平台硬切），可在该段
            # 卡片里单独把 seam_redraw 调大。
            seam_redraw = seg.get("seam_redraw", 0.0)

            # 参考图 / 参考视频 / 参考音频
            ri = seg.get("ref_images") or []
            ref_image_files = [str(x).strip() for x in ri if x and str(x).strip()]
            rv = seg.get("ref_videos") or []
            ref_video_files = [str(x).strip() for x in rv if x and str(x).strip()]
            ra = seg.get("ref_audios") or []
            ref_audio_files = [str(x).strip() for x in ra if x and str(x).strip()]

            # 公共参数合并：媒体按分段绑定子集前置（绑定子集在前，分段自有在后）
            #   + 提示词段前/段尾拼接。I19 拼接公式不变：
            #   段N 最终投喂 = 段前公共块(基调) + [旧 common_prompt] + 段正文
            #                  + 段尾公共块(负面基线) + (段N≥2)非首段负面附加
            #   其中「非首段负面附加」只拼段2 起（idx ≥ 1），段1 不拼。
            if common_enabled:
                ref_image_files = _bound_common_files(common_ref_images, "ref_images", idx) + ref_image_files
                ref_video_files = _bound_common_files(common_ref_videos, "ref_videos", idx) + ref_video_files
                ref_audio_files = _bound_common_files(common_ref_audios, "ref_audios", idx) + ref_audio_files
                # 段前：公共块（整体基调逐字复制区 + 参考图登记）+ 旧 common_prompt（如有）
                head_parts = [p for p in (common_prepend, common_prompt) if p]
                tail_parts = [p for p in (common_append, (common_append_extra if idx >= 1 else "")) if p]
                prompt = "\n\n".join(head_parts + ([prompt] if prompt else []) + tail_parts)

            ref_images = self._load_ref_images(ref_image_files, ref_image_size, width, height)
            ref_videos, ref_video_audios = self._load_ref_videos(ref_video_files)
            ref_audios = self._load_ref_audios(ref_audio_files)

            # 汇总有效 LoRA 列表（优先新格式 loras，否则回退旧单字段）
            if isinstance(loras, list) and loras:
                eff_loras = [x for x in loras if isinstance(x, dict) and (x.get("name") or "").strip()]
                lora_desc = "+".join(f"{x.get('name')}({x.get('strength', 1.0)})" for x in eff_loras) if eff_loras else "无"
            elif lora_name:
                eff_loras = [{"name": lora_name, "strength": lora_strength}]
                lora_desc = f"{lora_name}({lora_strength})"
            else:
                eff_loras = []
                lora_desc = "无"

            print(f"[WP H3分段编排] 采样分段 {idx + 1}/{len(segs)}：时长 {duration}s（{length} 帧），"
                  f"参考图 {len(ref_images)} 张，参考视频 {len(ref_videos)} 个，参考音频 {len(ref_audios)} 个，"
                  f"LoRA={lora_desc}")

            # 本段模型：按需打 LoRA 补丁（每段独立生效，多 LoRA 顺序叠加）
            seg_model = _apply_loras(model, eff_loras) if eff_loras else model

            # ── 逐段错误处理：单段失败给出明确上下文，而非整体崩溃 ──
            try:
                # 生成 conditioning + 空 latent
                positive, latent = self._sample_segment(
                    seg_model, clip, video_vae, audio_vae, prompt, width, height,
                    length, ref_image_size, ref_images,
                    ref_videos, ref_video_audios, ref_audios,
                )

                # 段间续接：第 2 段起把 prev_latent 尾部续接进当前段
                if prev_latent is not None:
                    cond2, latent2, trim = bridge.bridge(
                        conditioning=positive,
                        latent=latent,
                        context_frames=context_frames,
                        seam_redraw=seam_redraw,
                        prev_latent=prev_latent,
                    )
                    positive, latent = cond2, latent2

                # 采样
                if selflift and isinstance(selflift, dict) and selflift.get("enabled"):
                    # ── SelfLift 双采：低清前缀 + 3D lift/像素锚 + 高清尾部 ──
                    # 复用官方 SamplerCustomAdvanced 链路，内部按 k 步拆分低清/高清。
                    # 注意：SelfLift 只支持 Euler（s_churn=0），否则 require_euler 报错。
                    from .selflift_core import sample_selflift_progressive
                    out_latent = sample_selflift_progressive(
                        model=seg_model,
                        positive=positive,
                        negative=None,
                        vae=video_vae,
                        latent=latent,
                        seed=noise_seed,
                        cfg=1.0,
                        steps=步数,
                        sampler_name=采样器,
                        scheduler=调度器,
                        sigmas=sigmas,
                        pack=selflift,
                    )
                else:
                    # 采样
                    guider = BasicGuider.execute(model=seg_model, conditioning=positive).args[0]
                    # 段间引导模式下全段共用同一 seed：原 noise_seed + idx 逐段递增，
                    # 与软引导（seam_redraw 锁尾）叠加后每段接续区被新 seed 重新生成，
                    # 画面跨段漂移并逐段累积。统一 seed 保证「续接」语义成立。
                    noise = RandomNoise.execute(noise_seed=noise_seed).args[0]
                    sample_out = SamplerCustomAdvanced.execute(
                        noise=noise,
                        guider=guider,
                        sampler=sampler,
                        sigmas=sigmas_t,
                        latent_image=latent,
                    )
                    out_latent = sample_out.args[0]
                # 把桥接元数据回写到采样输出，供下一段提取尾部时精确定位「可见区」
                # 末尾（采样输出不含采样前写在 latent 上的 wp_h3_bridge）。缺失时
                # 桥接节点会退化为用总帧数定位，对「可见+context」全长 latent 会
                # 采到本应裁掉的 context 缓冲帧，造成接缝跳变。
                if prev_latent is not None and isinstance(latent, dict) and latent.get("wp_h3_bridge"):
                    if isinstance(out_latent, dict):
                        out_latent["wp_h3_bridge"] = dict(latent["wp_h3_bridge"])
            except Exception as e:
                # 段失败：汇总该段关键信息，抛带上下文的错误
                p_snippet = (prompt[:40] + "…") if len(prompt) > 40 else (prompt or "（空）")
                raise RuntimeError(
                    f"WP H3分段编排：第 {idx + 1}/{len(segs)} 段采样失败（时长 {duration}s，"
                    f"提示词「{p_snippet}」，LoRA={lora_desc or '无'}）\n"
                    f"  原始错误：{type(e).__name__}: {e}"
                ) from e

            seg_latents.append(out_latent)
            prev_latent = out_latent
            # 该段完成，进度 +1
            pbar.update_absolute(idx + 1, len(segs) + 1)
            # ── 逐段内存释放：采样期的中间对象（conditioning/latent/guider/noise）
            #    只在本段内有用，采样完即可回收，避免多段 latent 与中间张量并驻
            #    内存导致二次 OOM（对齐上游 #197/#241 的内存水位思路）。
            #    soft_empty_cache() 只清 CUDA 缓存、不卸模型（不会触发下一段重新
            #    stage 权重），是无害的显存整理。──
            # selflift 分支不会创建 guider/noise 局部变量，del 需逐名兜底
            for _n in ("positive", "latent", "guider", "noise"):
                if _n in locals():
                    del locals()[_n]
            comfy.model_management.soft_empty_cache()
            # ── 段间补调 cleanup_prefetch_queues()（对齐上游 #207）──
            # 本节点是「一次节点执行内循环所有分段」，官方在 per-node finally 里
            # 做的 prefetch 队列清理整条片子只跑一次、不会落在段边界上。漏掉它时
            # 预取队列持有的 _v_block 页被 pin 住放不掉，vbar watermark 一路降到
            # 0 后 vbar_fault 直接判 OOM，第二段起每一层都退回 host→device 慢拷贝，
            # 表现为多段任务第二段起上下文编码急剧恶化甚至卡死。官方是每个节点后
            # 无条件调用，故放在段边界调用安全。──
            try:
                # 注意：不能用 `import comfy.model_prefetch`——它会在本函数作用域内
                # 绑定局部名 `comfy`，导致函数体更早位置的 `comfy.model_management`
                # 被解释器当成「未赋值的局部变量」而抛 UnboundLocalError。改用别名
                # 导入，避免污染 `comfy` 名字。
                import comfy.model_prefetch as _model_prefetch
                _model_prefetch.cleanup_prefetch_queues()
            except Exception as _e:
                print(f"[WP H3分段编排] cleanup_prefetch_queues 跳过：{_e}")

        # 4. 拼接成片（复用 H3VideoConcat）
        pbar.update_absolute(len(segs), len(segs) + 1)
        if len(seg_latents) > 16:
            print(f"[WP H3分段编排] 警告：分段数 {len(seg_latents)} 超过拼接上限 16，仅前 16 段参与拼接")
            seg_latents = seg_latents[:16]
        # ── 解码前显存交接：采样阶段已全部结束，DiT（model/guider/sampler/sigmas）
        #    不再需要；主动释放这些引用并清 CUDA 缓存，把显存让给 VAE 解码，避免
        #    DiT 与解码张量抢空间导致反复换页、GPU 低占用（对齐上游 #287，
        #    实测 12GB 卡同参数解码 418s → 55.9s）。
        #    精确卸载：只卸 DiT（及其 SigmaShift clone），文本编码器与视频/音频
        #    VAE 通过 keep_loaded 保持驻留，下一段复用 VAE 无需重载（对齐 #287
        #    的 cleanup_before_decode 思路）。失败时降级为 soft_empty_cache，
        #    不影响主流程。──
        del sampler, sigmas_t
        try:
            _unloaded = comfy.model_management.unload_model_and_clones(model)
            if _unloaded is None:
                _unloaded = True  # 返回值不透明，仅作标记
        except Exception as e:
            print(f"[WP H3分段编排] 精确卸载 DiT 失败，降级为 soft_empty_cache：{e}")
        finally:
            comfy.model_management.soft_empty_cache()
        print("[WP H3分段编排] 采样阶段结束，已执行解码前显存交接（卸 DiT + 清 CUDA 缓存）")
        if model is not None:
            del model

        concat = H3VideoConcat()
        images, audio, frame_count = concat.concat(
            crop_frames=22,  # 后备裁剪值；桥接段以 wp_h3_bridge 元数据为准
            video_vae=video_vae,
            audio_vae=audio_vae,
            latent_1=seg_latents[0] if len(seg_latents) > 0 else None,
            latent_2=seg_latents[1] if len(seg_latents) > 1 else None,
            latent_3=seg_latents[2] if len(seg_latents) > 2 else None,
            latent_4=seg_latents[3] if len(seg_latents) > 3 else None,
            latent_5=seg_latents[4] if len(seg_latents) > 4 else None,
            latent_6=seg_latents[5] if len(seg_latents) > 5 else None,
            latent_7=seg_latents[6] if len(seg_latents) > 6 else None,
            latent_8=seg_latents[7] if len(seg_latents) > 7 else None,
            latent_9=seg_latents[8] if len(seg_latents) > 8 else None,
            latent_10=seg_latents[9] if len(seg_latents) > 9 else None,
            latent_11=seg_latents[10] if len(seg_latents) > 10 else None,
            latent_12=seg_latents[11] if len(seg_latents) > 11 else None,
            latent_13=seg_latents[12] if len(seg_latents) > 12 else None,
            latent_14=seg_latents[13] if len(seg_latents) > 13 else None,
            latent_15=seg_latents[14] if len(seg_latents) > 14 else None,
            latent_16=seg_latents[15] if len(seg_latents) > 15 else None,
            offload_to_cpu=True,
            trim_latent_tokens=True,
        )

        # 拼接完成，进度走满
        pbar.update_absolute(len(segs) + 1, len(segs) + 1)

        print(f"[WP H3分段编排] 完成：{len(segs)} 段拼接，共 {frame_count} 帧")
        # ── 收尾清理：释放本节点持有的采样期与拼接期引用，整理 CUDA 缓存，
        #    避免多次 run 之间模型/张量常驻堆积（对齐上游 #221 的执行后清理）。──
        del seg_latents, pbar, bridge
        comfy.model_management.soft_empty_cache()
        return (images, audio, int(frame_count))


# ── 自动分段卡：解析「总控卡+N段提示词」并生成分段卡数据结构 ──
# 复用 自检_提示词包.py 的 load_text 解析（避免口径漂移），把解析出的 head + segs
# 转成前端卡片 UI 需要的分段数组 + 公共参数（参考图登记 → 公共参数 ref_images）。
# 前端「⚡一键自动分段」按钮通过 /wp_node/h3_segment/parse 调用本函数。

def _parse_optimized_prompt(text):
    """解析优化好的提示词全文，返回 (segments, common, report)。

    segments: 前端卡片数组 [{prompt, duration, context_frames, ...}, ...]
    common:   公共参数对象 {_common:True, enabled, prompt, ref_images, ...}
    report:   对账校验报告 [{level, invariant, message}, ...]（level ∈ PASS/WARN/FAIL）
    """
    import json as _json
    from pathlib import Path as _Path

    # 复用自检脚本解析层（同目录的自检_提示词包.py 在插件根目录，非 nodes 子目录）
    _selftest = _Path(__file__).resolve().parents[1] / "自检_提示词包.py"
    if _selftest.exists():
        import importlib.util as _ilu
        _spec = _ilu.spec_from_file_location("wp_h3_selftest", str(_selftest))
        _mod = _ilu.module_from_spec(_spec)
        try:
            _spec.loader.exec_module(_mod)
            load_text = _mod.load_text
            check_frame_budget = _mod.check_frame_budget
            check_cutpoint_alignment = _mod.check_cutpoint_alignment
            check_impact_frame = _mod.check_impact_frame
            check_tone = _mod.check_tone
            check_binding = _mod.check_binding
            check_image_registry = _mod.check_image_registry
            check_total_duration = _mod.check_total_duration
            check_time_coverage = _mod.check_time_coverage
            check_reentry = _mod.check_reentry
            check_verb_uniqueness = _mod.check_verb_uniqueness
            check_dialog = _mod.check_dialog
            check_seam_audio = _mod.check_seam_audio
            check_bgm = _mod.check_bgm
            check_process_anchor = _mod.check_process_anchor
            check_light_anchor = _mod.check_light_anchor
            check_content_density = _mod.check_content_density
            check_segment_density = _mod.check_segment_density
            SECS_TO_FRAMES = _mod.SECS_TO_FRAMES
            FRAME_TABLE = _mod.FRAME_TABLE
        except Exception as e:
            print(f"[WP H3分段编排] 加载自检脚本失败，退化为纯文本分段：{e}")
            load_text = None
    else:
        load_text = None

    text = (text or "").strip()
    if not text:
        raise ValueError("提示词文本为空")

    if load_text is not None:
        try:
            _, head, segs = load_text(text)
        except Exception as e:
            raise ValueError(f"提示词解析失败：{e}")
    else:
        head, segs = _fallback_split(text)

    if not segs:
        raise ValueError("未解析到任何「段N 提示词」区块，也不是单份完整提示词")

    single = bool(segs[0].get("single", False))

    # ── 运行对账校验（复用自检脚本的 check 函数，产出报告）──
    report = []
    if load_text is not None:
        try:
            if single:
                check_total_duration(segs, report)
                for seg in segs:
                    check_time_coverage(seg, report, None)
                check_binding(segs, report)
                check_verb_uniqueness(segs, report)
                check_dialog(segs, report)
                check_seam_audio(segs, report)
                check_bgm(segs, report)
                check_image_registry(head, segs, report)
                check_process_anchor(segs, report)
                check_light_anchor(segs, report)
                check_content_density(segs, report)
            else:
                budget = {}
                for bno, bfr in __import__("re").findall(r"段\s*(\d+)\s*[｜|]\s*执行填\s*(\d+)\s*帧", head):
                    budget[int(bno)] = int(bfr)
                check_frame_budget(head, segs, report)
                check_cutpoint_alignment(head, segs, report)
                check_impact_frame(head, segs, report)
                for seg in segs:
                    check_time_coverage(seg, report, budget)
                check_binding(segs, report)
                check_tone(head, segs, report)
                check_reentry(segs, report)
                check_verb_uniqueness(segs, report)
                check_dialog(segs, report)
                check_seam_audio(segs, report)
                check_bgm(segs, report)
                check_image_registry(head, segs, report)
                check_process_anchor(segs, report)
                check_light_anchor(segs, report)
                check_content_density(segs, report)
                check_segment_density(segs, report)
        except Exception as e:
            report.append(("WARN", "SYSTEM", f"对账校验执行异常：{e}"))

    # ── 解析分段预算表：段号 → {frames, secs, context} ──
    import re as _re
    budget_map = {}
    for m in _re.finditer(
        r"段\s*(\d+)\s*[｜|]\s*执行填\s*(\d+)\s*帧\s*[｜|]\s*提示词写\s*(\d+)\s*s"
        r"(?:[｜|]\s*全局\s*[\d.]+\s*[–—~\-]\s*[\d.]+\s*s)?"
        r"(?:[｜|]\s*context\s*档位\s*(\d+))?",
        head,
    ):
        no = int(m.group(1))
        budget_map[no] = {
            "frames": int(m.group(2)),
            "secs": int(m.group(3)),
            "context_frames": int(m.group(4)) if m.group(4) else 22,
        }

    # ── 组装分段卡片数组 ──
    segments = []
    for seg in segs:
        no = seg.get("no", len(segments) + 1)
        seg_text = seg.get("text", "")
        b = budget_map.get(no, {})
        frames = b.get("frames")
        secs = b.get("secs")
        ctx = b.get("context_frames", 22)
        # 时长：预算表优先（整秒）；否则从段内「执行填N帧」反查；再退化为 5.0
        frame_table = FRAME_TABLE if load_text is not None else {73: 3, 107: 4, 124: 5, 158: 6, 175: 7, 192: 8, 226: 9, 243: 10, 277: 11, 294: 12, 328: 13, 345: 14, 362: 15}
        if secs is not None:
            duration = float(secs)
        elif frames is not None and frames in frame_table:
            duration = float(frame_table[frames])
        else:
            m_f = _re.search(r"执行填\s*(\d+)\s*帧", seg_text)
            if m_f and int(m_f.group(1)) in frame_table:
                duration = float(frame_table[int(m_f.group(1))])
            else:
                duration = 5.0
        # 单份模式：时长从镜头时间轴末值反推（无预算表）
        if single:
            last = 0.0
            for m in _re.finditer(r"镜头\s*\d+\s*[｜|]\s*\d+(?:\.\d+)?s?\s*[–—~\-]\s*(\d+(?:\.\d+)?)s", seg_text):
                last = max(last, float(m.group(1)))
            if last > 0:
                duration = last
        segments.append({
            "prompt": seg_text.strip(),
            "duration": duration,
            "context_frames": ctx,
            "loras": [{"name": "", "strength": 1.0}],
            "ref_images": [""],
            "ref_videos": [],
            "ref_audios": [],
            "seam_redraw": 0.0,
            "collapsed": False,
        })

    # 公共参数对象（保持默认：开关关闭、1 个空参考图槽位，由用户手动选图）
    # 【2026-11-27 公共信息上收（I19）配套】从总控卡提取公共块自动填充：
    #   prepend_text（段前=整体基调逐字复制区；旧格式提示词另含参考图登记/公共参考图绑定区，
    #   新格式【2026-12-04 绑定下沉修订】总控卡已无参考图登记区，段前公共块只装整体基调）
    #   append_text（段尾=公共负面约束基线）
    #   append_text_extra（段尾=非首段负面附加，段1 不拼；存量数据兼容）
    #   enabled 默认开启——公共块已由总控卡承载，段内不再重复，运行时必须拼接才成立
    tone_text = _extract_tone_text(head)
    registry_text = _extract_registry_text(head)
    neg_baseline = _extract_common_neg(head)
    nonfirst_neg = _extract_nonfirst_neg(head)

    prepend_text = "\n\n".join(x for x in (
        ("整体基调：" + tone_text) if tone_text else "",
        registry_text if registry_text else "",
    ) if x)
    has_common_blocks = bool(prepend_text or neg_baseline or nonfirst_neg)

    # ── 分段绑定推导【2026-12-04 绑定下沉配套】─────────────────────────
    # 从各段「参考图绑定（本段绑定图N…）」块提取该段引用的公共图编号（图N=上传顺序），
    # 生成 binding.ref_images（图N → 段索引列表）。运行时按此给各段投喂绑定子集；
    # 无绑定块的段（旧格式公共上收/单份）不产生条目 → 默认绑定全部（兼容旧行为）。
    binding_images = {}
    for i, seg in enumerate(segments):
        m = _re.search(r"参考图绑定（[^）]*）：(.*?)叙事顺序", seg.get("prompt") or "", _re.S)
        if not m:
            continue
        for mm in _re.finditer(r"图(\d+)", m.group(1)):
            n = str(int(mm.group(1)))
            lst = binding_images.setdefault(n, [])
            if i not in lst:
                lst.append(i)

    common = {
        "_common": True,
        "enabled": has_common_blocks,  # 有公共块才默认启用；无公共块保持关闭（旧格式/单份）
        "collapsed": False,
        "prompt": "",
        "ref_images": [""],
        "ref_videos": [],
        "ref_audios": [],
        # I19 公共块（段前/段尾分组，供运行时拼接）
        "prepend_text": prepend_text,
        "append_text": neg_baseline,
        "append_text_extra": nonfirst_neg,
        # 分段绑定（图N=公共区素材填充位，值为绑定到的段索引列表；空=默认全绑定）
        "binding": {"ref_images": binding_images, "ref_videos": {}, "ref_audios": {}},
    }

    n_fail = sum(1 for r in report if r[0] == "FAIL")
    n_warn = sum(1 for r in report if r[0] == "WARN")
    print(f"[WP H3分段编排] 自动分段解析：{len(segments)} 段，"
          f"校验 FAIL {n_fail} / WARN {n_warn}")
    return segments, common, report


def _fallback_split(text):
    """退化解析：无自检脚本时，按「【段N 提示词】」标题切分，head 取首个标题前文本。"""
    import re as _re
    head = ""
    segs = []
    matches = list(_re.finditer(r"【段(\d+)\s*提示词】", text))
    if matches:
        head = text[: matches[0].start()]
        for i, m in enumerate(matches):
            start = m.end()
            end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
            segs.append({"no": int(m.group(1)), "text": text[start:end].strip(), "title": m.group(0)})
    else:
        # 无段标题：整体作为单份
        segs = [{"no": 1, "text": text, "title": "单份完整提示词", "single": True}]
    return head, segs


# ── 总控卡公共块提取（I19 公共信息上收配套）────────────────────────────
# 从「总控卡」（head）中提取四个公共块，供公共参数输入框自动填充 + 运行时拼接：
#   段前（prepend_text）：整体基调逐字复制区 + 公共参考图绑定区（含「参考图登记」行 + 绑定行 + 标签用途映射）
#   段尾（append_text）：公共负面约束基线
#   段尾非首段（append_text_extra）：非首段负面附加（段1 不拼接）
# 提取口径与 自检_提示词包.py 的 get_tone/get_public_binding_block/get_common_neg_baseline
# 对齐，避免两份代码漂移（公共块是 I1/I5/I15/I18 各校验的唯一定源）。

def _extract_tone_text(head):
    """提取总控卡「整体基调逐字复制区」正文（兼容两种形态，口径同 check_tone）。"""
    if not head:
        return ""
    m = re.search(r"整体基调逐字复制区[：:]\s*(.+?)$", head, re.M)
    if m and m.group(1).strip():
        tone = m.group(1).strip()
    else:
        m2 = re.search(r"整体基调逐字复制区[：:][^\n]*\n\s*(?:[-*]\s*)?(?:整体基调[：:])?\s*(.+?)$", head, re.M)
        if m2 and m2.group(1).strip():
            tone = m2.group(1).strip()
        else:
            return ""
    # 剥离可能被吞进正文的「整体基调：」/「- 」前缀（对齐自检脚本 check_tone 的处理）
    tone = re.sub(r"^(?:[-*]\s*)?(?:整体基调[：:])?\s*", "", tone).strip()
    return tone


def _extract_registry_text(head):
    """提取段前「参考图登记」相关内容（I19 公共参考图绑定区整块优先，退回单行「参考图登记」）。

    优先取「公共参考图绑定区：」标记行之后、下一总控卡区段之前的整块（含登记行 + 绑定行 +
    标签用途映射）；无公共区时退回提取单行「参考图登记：@Image1=…」。
    口径对齐自检脚本 get_public_binding_block。"""
    if not head:
        return ""
    m = re.search(
        r"公共参考图绑定区[：:][^\n]*\n(.*?)"
        r"(?=\n\s*[-*]\s*(?:公共负面约束基线|非首段负面附加|切点清单|冲击帧|峰值|整体基调|参考图登记|分段预算表|总时长|全局画幅锁定)[：:]|\Z)",
        head, re.S)
    if m and m.group(1).strip():
        blk = m.group(1).strip()
        # 若公共绑定区内部已含登记行，直接返回整块；否则补登记行前缀
        return blk
    # 无公共绑定区：退回单行「参考图登记」
    m2 = re.search(r"参考图登记[：:]\s*(.+)$", head, re.M)
    if m2 and m2.group(1).strip():
        return "参考图登记：" + m2.group(1).strip()
    return ""


def _extract_common_neg(head):
    """提取段尾「公共负面约束基线」（单行）。

    【2026-11-27 台词污染公共区事故加固】负面基线是公共块，会作为 append_text 拼接
    到每一段段尾。若总控卡把具体台词写进基线（如「台词与口型自然同步（大喊"银龙铠甲！
    合体！"）」），该台词会被投喂给所有段，导致无台词段落（段2/3/4）也复读同一句台词。
    加固：剥离「台词与口型自然同步」后紧跟括号内的具体台词，只保留口径声明，具体台词
    只能留在发生该台词的段落正文里。"""
    if not head:
        return ""
    m = re.search(r"公共负面约束基线[：:]\s*(.+)$", head, re.M)
    if not m:
        return ""
    line = m.group(1).strip()
    # 「台词与口型自然同步（……）」→ 剥离括号内具体台词，只留「台词与口型自然同步」声明
    line = re.sub(r"台词与口型自然同步[（(][^（()）]*[）)]", "台词与口型自然同步", line)
    return line


def _extract_nonfirst_neg(head):
    """提取段尾「非首段负面附加」（单行，段1 不拼接）。"""
    if not head:
        return ""
    m = re.search(r"非首段负面附加[：:]\s*(.+)$", head, re.M)
    return m.group(1).strip() if m else ""


# ── API 端点：供前端「⚡一键自动分段」按钮调用 ──
def _register_h3_parse_route():
    try:
        from server import PromptServer
        from aiohttp import web

        @PromptServer.instance.routes.post("/wp_node/h3_segment/parse")
        async def _h3_parse(request):
            try:
                data = await request.json()
                text = (data or {}).get("text", "")
                segments, common, report = _parse_optimized_prompt(text)
                return web.json_response({
                    "success": True,
                    "segments": segments,
                    "common": common,
                    "report": [list(r) for r in report],
                })
            except ValueError as e:
                return web.json_response({"success": False, "error": str(e)})
            except Exception as e:
                return web.json_response({"success": False, "error": f"内部错误：{e}"})
    except Exception as e:
        print(f"[WP H3分段编排] 注册 /wp_node/h3_segment/parse 失败：{e}")


_register_h3_parse_route()


NODE_CLASS_MAPPINGS = {
    "WP_H3SegmentDirector": H3SegmentDirector,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "WP_H3SegmentDirector": "🐳 WP H3分段编排",
}
