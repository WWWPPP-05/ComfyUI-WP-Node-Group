# -*- coding: utf-8 -*-
"""SelfLift 双采（渐进分辨率采样）核心算法模块。

把 SelfLift 论文（arXiv:2609.02036，SelfLift-zero）的训练无关渐进采样接入
MiniMax H3 音视频 latent：

  1. 低清前缀：在空间降采样（lowres_scale）的 latent 上跑前 k 步 Euler；
  2. 3D lift / 像素锚：把低清干净端点 x0 提升到目标分辨率——两条路线：
       a) 外部 H3 3D latent 放大权重（学习式 lift，rho=0 默认推荐）；
       b) SelfLift-zero：VAE 解码→lanczos 放大→重编码的像素锚（rho>0）；
       c) 无权重兜底：bilinear/nearest 直接升采样 latent；
  3. 高清尾部：在过渡 sigma 处重加噪，全分辨率跑完剩余步。

自包含实现，不依赖 ComfyUI_MiniMaxH3_Director 的任何私有模块。
3D 放大网络（LatentResizer3D）为 LBH-123-AI/Minimax_h3_latent_Upscaler 的
Apache-2.0 架构的推理移植；LATENTS_MEAN/STD 为 H3 latent 逐通道统计。

参考：
  - 论文 https://arxiv.org/abs/2609.02036
  - 实现 https://github.com/facok/comfyui-SelfLift
  - 权重 https://huggingface.co/LBH-123-AI/Minimax_h3_latent_Upscaler
"""
import glob
import logging
import math
import os
import re
import threading

import torch
import torch.nn as nn
import torch.nn.functional as F

import folder_paths
import comfy
import comfy.model_management
import comfy.sample
import comfy.samplers

log = logging.getLogger("ComfyUI-WP.SelfLift")

# ── 常量 ────────────────────────────────────────────────────────────────
LATENT_UPSCALE_FOLDER = "latent_upscale_models"
MISSING_MODEL_LABEL = "（无 3D 权重，兜底 bilinear 直升）"
# H3 系 latent 放大权重文件名提示（新版权重不一定带 "3d"）
H3_LATENT_UPSCALER_HINTS = ("3d", "h3", "minimax", "lms")
# H3 VAE 空间下采样倍率
VAE_SPATIAL = 16

# lift 头部 prefix 区 DC 偏置校准的 clamp 上限（对标参考项目 _LIFT_DC_CLAMP）
_LIFT_DC_CLAMP = 0.05

# ── 段间引导动态 remask（schedule-matched）──────────────────────────────
# 对标参考项目 director/h3_latent_continue.py 的 _PrefixRemask（Apache-2.0 思路移植）。
# 根因（交接文档第十四章，00085 实测）：H3 段内清晰度单调衰减 → 接缝「糊尾接锐头」
# 突变。静态锥形 mask 把上一段「糊尾」锁死在接缝（mask≈0 区不重绘），出片直接呈现
# 糊尾。动态权重 live = base(锥形) × next/current σ（下限 seam_min），让糊尾锚在高清
# 阶段逐步参与重绘、被模型重新去噪细化，与下一段锐头拉平。
_SEAM_TAPER_TOKENS = 4
_DEFAULT_SEAM_MIN = 0.10
# 动态 remask 的最低工作底线：即使 seam_redraw=0，高清阶段糊尾锚的重绘权重也不低于
# 此值（末期不再彻底锁死）。0.10 为 Director SEAM_MIN_MASK 默认值；用户显式设 >0 时按用户值。
_SEAM_FLOOR_MIN = 0.10

# H3 视频 latent 时间片 → 像素帧 换算（与 comfy.ldm.minimax.model 一致，周期 5）
try:
    from comfy.ldm.minimax.model import FRAME_PER_TOKEN as _FPT
except Exception:
    _FPT = (1, 4, 4, 4, 4)
FRAME_PER_TOKEN = _FPT

# LBH-123-AI H3 latent-upscaler 训练用的逐通道均值/标准差
LATENTS_MEAN = [
    0.858090341091156, -0.9606591463088989, 1.0661640167236328, -0.5090325474739075,
    -0.2727581858634949, -1.3675414323806763, -0.2553254961967468, -0.26907554268836975,
    -0.5376840829849243, -0.0464097298681736, 0.6657370328903198, 0.19690127670764923,
    -0.5460608005523682, -0.4035342037677765, -0.23683024942874908, 0.25928452610969543,
    -0.30133944749832153, 0.211341992020607, -1.1206848621368408, 0.3581933379173279,
    -0.04225143790245056, 0.2604829967021942, 0.22864092886447906, 0.7056031823158264,
]
LATENTS_STD = [
    1.2223774194717407, 1.2767263650894165, 1.6831774711608887, 1.7549455165863037,
    1.5636216402053832, 2.194143533706665, 0.9653137922286987, 1.0569885969161987,
    0.841948926448822, 0.7729952931404114, 1.8955937623977661, 0.946841835975647,
    0.7996809482574463, 0.44988900423049927, 0.7197399735450743, 0.6936293244361877,
    2.961095094680786, 2.7694199085235596, 3.0496184825897217, 2.1088054180145264,
    3.276226282119751, 3.1627357006073, 2.2816812992095947, 2.6127843856811523,
]

# ── 打包对象常量（供打包节点与采样引擎约定）─────────────────────────────
SELFLIFT_KEY = "wp_selflift"


# =========================================================================
# 画布 / 网格换算
# =========================================================================
def pixel_to_latent_hw(width: int, height: int):
    """像素画布 W×H → 视频 latent (H, W)（VAE 空间 ÷16）。"""
    return max(1, int(height) // VAE_SPATIAL), max(1, int(width) // VAE_SPATIAL)


def lowres_canvas(width: int, height: int, scale: float):
    """目标画布 × scale，snap 到 32 的倍数（MiniMax 画布步长），不超过源画布。"""
    src_w, src_h = max(int(width), 32), max(int(height), 32)
    try:
        scale = float(scale)
    except (TypeError, ValueError):
        scale = 0.5
    scale = max(0.4, min(1.0, scale))
    if scale >= 0.999:
        return src_w, src_h
    raw_w = max(32, int(round(src_w * scale)))
    raw_h = max(32, int(round(src_h * scale)))
    low_w = (raw_w // 32) * 32 or 32
    low_h = (raw_h // 32) * 32 or 32
    low_w = min(low_w, src_w)
    low_h = min(low_h, src_h)
    if low_w >= src_w and low_h >= src_h:
        return src_w, src_h
    return max(32, low_w), max(32, low_h)


def clamp_lowres_scale(raw):
    try:
        scale = float(raw)
    except (TypeError, ValueError):
        scale = 0.5
    if scale != scale:
        scale = 0.5
    return max(0.4, min(1.0, scale))


# =========================================================================
# 视频 latent 插值 / 缩放
# =========================================================================
def interpolate_video_5d(video: torch.Tensor, dst_h: int, dst_w: int, mode: str):
    """空间缩放 BCTHW / CTHW 视频 latent，时间轴不变。"""
    squeezed = False
    work = video
    if work.ndim == 4:
        work = work.unsqueeze(0)
        squeezed = True
    if work.ndim != 5:
        return video
    b, c, t, h, w = work.shape
    if int(h) == int(dst_h) and int(w) == int(dst_w):
        return video
    align = False if mode == "bilinear" else None
    kwargs = {"mode": mode, "align_corners": align} if mode == "bilinear" else {"mode": mode}
    flat = work.permute(0, 2, 1, 3, 4).reshape(b * t, c, h, w)
    out = F.interpolate(flat.float(), size=(int(dst_h), int(dst_w)), **kwargs)
    out = out.to(dtype=work.dtype).reshape(b, t, c, int(dst_h), int(dst_w)).permute(0, 2, 1, 3, 4)
    if squeezed:
        out = out.squeeze(0)
    return out.contiguous()


# =========================================================================
# 3D latent 放大网络（LBH-123-AI 架构推理移植）
# =========================================================================
def _normalization(channels):
    return nn.GroupNorm(32, channels)


def _zero_module(module):
    for p in module.parameters():
        p.detach().zero_()
    return module


class ResBlockEmb3D(nn.Module):
    def __init__(self, channels, emb_channels, dropout=0, out_channels=None):
        super().__init__()
        self.out_channels = out_channels or channels
        self.in_layers = nn.Sequential(
            _normalization(channels),
            nn.SiLU(),
            nn.Conv3d(channels, self.out_channels, 3, padding=1),
        )
        self.emb_layers = nn.Sequential(
            nn.SiLU(),
            nn.Linear(emb_channels, 2 * self.out_channels),
        )
        self.out_norm = _normalization(self.out_channels)
        self.out_layers = nn.Sequential(
            nn.SiLU(),
            nn.Dropout(p=dropout),
            _zero_module(nn.Conv3d(self.out_channels, self.out_channels, 3, padding=1)),
        )
        self.skip = (
            nn.Conv3d(channels, self.out_channels, 1)
            if self.out_channels != channels
            else nn.Identity()
        )

    def forward(self, x, emb):
        h = self.in_layers(x)
        emb_out = self.emb_layers(emb).type(h.dtype)
        while emb_out.ndim < h.ndim:
            emb_out = emb_out[..., None]
        scale, shift = torch.chunk(emb_out, 2, dim=1)
        h = self.out_norm(h) * (1 + scale) + shift
        h = self.out_layers(h)
        return self.skip(x) + h


class TemporalConv(nn.Module):
    def __init__(self, channels, kernel_size=5):
        super().__init__()
        padding = kernel_size // 2
        self.norm = _normalization(channels)
        self.dwconv = nn.Conv3d(
            channels, channels, kernel_size=(kernel_size, 1, 1),
            padding=(padding, 0, 0), groups=channels,
        )
        self.pwconv = nn.Conv3d(channels, channels, kernel_size=1)
        nn.init.zeros_(self.pwconv.weight)
        nn.init.zeros_(self.pwconv.bias)

    def forward(self, x):
        h = self.norm(x)
        h = F.silu(h)
        h = self.dwconv(h)
        h = self.pwconv(h)
        return x + h


class LatentResizer3D(nn.Module):
    def __init__(self, in_channels=24, in_blocks=12, out_blocks=12, channels=512,
                 dropout=0.1, temporal_every=2, temporal_kernel=5):
        super().__init__()
        self.conv_in = nn.Conv3d(in_channels, channels, 3, padding=1)
        embed_dim = 64
        self.embed = nn.Sequential(
            nn.Linear(1, embed_dim), nn.SiLU(), nn.Linear(embed_dim, embed_dim),
        )
        self.in_blocks = nn.ModuleList()
        for b in range(in_blocks):
            self.in_blocks.append(ResBlockEmb3D(channels, embed_dim, dropout))
            if temporal_every > 0 and b % temporal_every == 0:
                self.in_blocks.append(TemporalConv(channels, temporal_kernel))
        self.out_blocks = nn.ModuleList()
        for b in range(out_blocks):
            self.out_blocks.append(ResBlockEmb3D(channels, embed_dim, dropout))
            if temporal_every > 0 and b % temporal_every == 0:
                self.out_blocks.append(TemporalConv(channels, temporal_kernel))
        self.norm_out = _normalization(channels)
        self.conv_out = nn.Conv3d(channels, in_channels, 3, padding=1)

    def forward(self, x, scale, target_size):
        if tuple(target_size) == tuple(x.shape[-3:]):
            return x
        scale_emb = torch.tensor([float(scale) - 1.0], dtype=x.dtype, device=x.device).unsqueeze(0)
        emb = self.embed(scale_emb)
        x = self.conv_in(x)
        for block in self.in_blocks:
            if isinstance(block, ResBlockEmb3D):
                x = block(x, emb.expand(x.shape[0], -1))
            else:
                x = block(x)
        x = F.interpolate(x, size=tuple(target_size), mode="trilinear", align_corners=False)
        for block in self.out_blocks:
            if isinstance(block, ResBlockEmb3D):
                x = block(x, emb.expand(x.shape[0], -1))
            else:
                x = block(x)
        x = self.norm_out(x)
        x = F.silu(x)
        return self.conv_out(x)


_MODEL_CACHE = {}
_MODEL_LOCK = threading.Lock()


def _ensure_folder():
    try:
        if LATENT_UPSCALE_FOLDER not in folder_paths.folder_names_and_paths:
            folder_paths.add_model_folder_path(
                LATENT_UPSCALE_FOLDER,
                os.path.join(folder_paths.models_dir, LATENT_UPSCALE_FOLDER),
            )
        paths = folder_paths.get_folder_paths(LATENT_UPSCALE_FOLDER)
        return paths[0] if paths else None
    except Exception:
        return None


def _looks_like_h3(name: str) -> bool:
    low = name.lower()
    return any(hint in low for hint in H3_LATENT_UPSCALER_HINTS)


def _h3_rank(name: str):
    low = name.lower()
    return (0 if "3d" in low else 1, low)


def list_h3_latent_upscale_models():
    root = _ensure_folder()
    names = []
    if root:
        try:
            os.makedirs(root, exist_ok=True)
        except OSError:
            pass
        for ext in ("*.safetensors", "*.pth"):
            names.extend(os.path.basename(p) for p in glob.glob(os.path.join(root, ext)))
        try:
            names.extend(folder_paths.get_filename_list(LATENT_UPSCALE_FOLDER) or [])
        except Exception:
            pass
    out = sorted({n for n in names if n and not n.startswith("(")})
    preferred = [n for n in out if _looks_like_h3(n)]
    return sorted(preferred or out, key=_h3_rank) or [MISSING_MODEL_LABEL]


def _resolve_model_path(name: str) -> str:
    _ensure_folder()
    path = folder_paths.get_full_path(LATENT_UPSCALE_FOLDER, name)
    if path:
        return path
    root = _ensure_folder()
    if root:
        candidate = os.path.join(root, name)
        if os.path.isfile(candidate):
            return candidate
    raise FileNotFoundError(
        f"H3 latent 放大权重未找到：{name}。请把 3D safetensors 放到 "
        f"ComfyUI/models/{LATENT_UPSCALE_FOLDER}/"
    )


def _load_raw_sd(path: str) -> dict:
    if path.endswith(".safetensors"):
        from safetensors.torch import load_file
        sd = load_file(path, device="cpu")
    else:
        sd = torch.load(path, map_location="cpu", weights_only=False)
        if isinstance(sd, dict) and "model" in sd:
            sd = sd["model"]
    out = {}
    for key, value in sd.items():
        if getattr(value, "dtype", None) == torch.float8_e4m3fn:
            value = value.to(torch.float16)
        out[key] = value
    return out


def _extract_upscaler_sd(sd: dict) -> dict:
    if any(k.startswith("upscaler.") for k in sd):
        return {k[len("upscaler."):]: v for k, v in sd.items() if k.startswith("upscaler.")}
    return sd


def _detect_arch(sd: dict) -> dict:
    cfg = {
        "in_channels": 24, "in_blocks": 12, "out_blocks": 12, "channels": 512,
        "dropout": 0.1, "temporal_every": 2, "temporal_kernel": 5,
    }
    if "conv_in.weight" in sd:
        cfg["in_channels"] = int(sd["conv_in.weight"].shape[1])
        cfg["channels"] = int(sd["conv_in.weight"].shape[0])
    in_ids, out_ids = set(), set()
    for key in sd:
        m = re.match(r"in_blocks\.(\d+)\.in_layers\.", key)
        if m:
            in_ids.add(int(m.group(1)))
        m = re.match(r"out_blocks\.(\d+)\.in_layers\.", key)
        if m:
            out_ids.add(int(m.group(1)))
    if in_ids:
        cfg["in_blocks"] = len(in_ids)
    if out_ids:
        cfg["out_blocks"] = len(out_ids)
    has_temporal = any("dwconv.weight" in k for k in sd)
    if has_temporal:
        for key, value in sd.items():
            if key.endswith("dwconv.weight"):
                cfg["temporal_kernel"] = int(value.shape[2])
                break
    else:
        cfg["temporal_every"] = 0
    return cfg


def load_h3_latent_upscaler(name: str, device: torch.device, dtype: torch.dtype) -> nn.Module:
    cache_key = f"{name}::{dtype}"
    with _MODEL_LOCK:
        cached = _MODEL_CACHE.get(cache_key)
    if cached is not None:
        return cached.to(device=device, dtype=dtype)
    path = _resolve_model_path(name)
    raw = _load_raw_sd(path)
    sd = _extract_upscaler_sd(raw)
    if "resizer.conv_in.weight" in sd and "conv_in.weight" not in sd:
        raise ValueError(
            f"{name} 看起来是 2D 权重。SelfLift 需要 3D 权重 "
            "（minimax_h3_latent_upscaler_3d_*.safetensors）。"
        )
    cfg = _detect_arch(sd)
    model = LatentResizer3D(**cfg)
    model.load_state_dict(sd, strict=True)
    model = model.to(device="cpu", dtype=dtype).eval()
    with _MODEL_LOCK:
        _MODEL_CACHE[cache_key] = model
    log.info("H3 latent upscaler 已加载：%s（C=%d）", name, cfg["in_channels"])
    return model.to(device=device, dtype=dtype)


def _norm_tensors(device, dtype):
    mean = torch.tensor(LATENTS_MEAN, dtype=dtype, device=device).view(1, -1, 1, 1, 1)
    std = torch.tensor(LATENTS_STD, dtype=dtype, device=device).view(1, -1, 1, 1, 1)
    return mean, std


def learned_latent_lift(x0_low: torch.Tensor, target_hw, model_name: str,
                        device=None, force_unload=True):
    """用 3D 放大权重把低清干净端点升采样到目标 latent 尺寸。

    x0_low: [B, 24, T, h, w] H3 视频 latent（VAE 空间）。返回 [B, 24, T, H, W]。
    """
    H, W = target_hw
    if device is None:
        device = comfy.model_management.get_torch_device()
    h, w = x0_low.shape[-2], x0_low.shape[-1]
    if int(h) == int(H) and int(w) == int(W):
        return x0_low
    scale = (H / h + W / w) / 2.0
    # 官方 3D 节点用 fp32（bf16 的 GroupNorm 可能崩成 NaN）
    dtype = torch.float32
    model = load_h3_latent_upscaler(model_name, device, dtype)
    orig_dtype = x0_low.dtype
    mean, std = _norm_tensors(device, dtype)
    x = x0_low.to(device=device, dtype=dtype)
    x = (x - mean) / std
    try:
        with torch.no_grad():
            out = model(x, scale=scale, target_size=(x.shape[2], H, W))
        out = out * std + mean
        out = out.to(dtype=orig_dtype).contiguous()
    finally:
        model.to("cpu")
        del x
        if force_unload and device.type == "cuda":
            torch.cuda.empty_cache()
    return out


# =========================================================================
# SelfLift-zero 算法（paired_lifts + artifact_aware_consistency_lift）
# =========================================================================
def _pixel_anchor_video_single(z0_low, vae, out_hw):
    H, W = out_hw
    frames = vae.decode(z0_low)
    if isinstance(frames, dict):
        frames = frames.get("samples") or frames.get("image") or frames
    if frames.ndim == 5:
        # B C T H W 或 B T H W C
        if frames.shape[1] in (3, 4) and frames.shape[-1] not in (3, 4):
            frames = frames.permute(0, 2, 3, 4, 1)
        frames = frames.reshape(-1, frames.shape[-3], frames.shape[-2], frames.shape[-1])
    ratio = frames.shape[1] // z0_low.shape[-2]
    Hp, Wp = H * ratio, W * ratio
    from comfy.utils import common_upscale
    pix = frames.movedim(-1, 1)
    pix = common_upscale(pix, Wp, Hp, "lanczos", "disabled").movedim(1, -1).clamp(0.0, 1.0)
    encoded = vae.encode(pix)
    if isinstance(encoded, dict):
        encoded = encoded.get("samples") or encoded
    t = int(z0_low.shape[2])
    if encoded.ndim == 4:
        c, h, w = encoded.shape[-3], encoded.shape[-2], encoded.shape[-1]
        encoded = encoded.reshape(-1, t, c, h, w).permute(0, 2, 1, 3, 4)
    return encoded.to(dtype=z0_low.dtype)


def pixel_anchor_latent(z0_low, vae, target_hw):
    if vae is None:
        return None
    try:
        if z0_low.shape[0] == 1:
            return _pixel_anchor_video_single(z0_low, vae, target_hw)
        return torch.cat(
            [_pixel_anchor_video_single(s, vae, target_hw) for s in z0_low.split(1)], dim=0
        )
    except Exception as exc:
        log.warning("SelfLift 像素锚编码跳过（%s）", exc)
        return None


def artifact_aware_consistency_lift(z_lat, z_pix, rho, w_min, w_max, mask=None):
    """选择性把直接 lift 朝像素锚修正（论文 Eqs. 6-9）。

    z_lat / z_pix: [B, C, T, H, W] 目标分辨率 latent（VAE 空间）。
    """
    if float(rho) <= 0.0 or float(w_max) <= 0.0 or z_pix is None:
        return z_lat
    if mask is None and float(rho) >= 1.0 and float(w_min) >= 1.0 and float(w_max) >= 1.0:
        return z_pix
    delta = z_pix.float() - z_lat.float()
    if mask is not None:
        s = delta.abs().mean(dim=1) * mask.squeeze(1)
        region = (mask.squeeze(1) > 0).expand_as(s)
        view = (-1,) + (1,) * (s.ndim - 1)
        thr = torch.stack([
            torch.quantile(s[b][region[b]], 1.0 - float(rho)) if region[b].any()
            else torch.full((), float("inf"), device=s.device, dtype=s.dtype)
            for b in range(s.shape[0])
        ]).view(view)
        selected = (s >= thr) & region
    else:
        s = delta.abs().mean(dim=1)
        view = (-1,) + (1,) * (s.ndim - 1)
        flat = s.flatten(1)
        thr = torch.quantile(flat, 1.0 - float(rho), dim=1).view(view)
        selected = s >= thr
    if not selected.any():
        return z_lat
    s_min = s.masked_fill(~selected, float("inf")).flatten(1).amin(dim=1).view(view)
    s_max = s.masked_fill(~selected, float("-inf")).flatten(1).amax(dim=1).view(view)
    w = float(w_min) + (float(w_max) - float(w_min)) * (s - s_min) / (s_max - s_min + 1e-8)
    w = torch.where(selected, w, torch.zeros_like(w)).unsqueeze(1)
    out = z_lat.float() + w.to(z_lat.dtype) * delta
    return out.to(dtype=z_lat.dtype)


def paired_lifts(z0_low, vae, target_hw, upscale_model="", upscale_mode="bilinear",
                 need_lat=True, need_pix=True):
    """低清干净端点的成对提升（Eqs. 4-5）：直接 latent 升采样 + 像素-VAE 重编码。

    返回 (z_lat, z_pix)，跳过被权重丢弃的分支时对应项为 None。
    """
    H, W = target_hw
    z_lat = None
    if need_lat:
        if upscale_model and not str(upscale_model).startswith("("):
            try:
                z_lat = learned_latent_lift(z0_low, (H, W), upscale_model)
            except Exception as exc:
                log.warning("SelfLift 3D lift 失败（%s），退回 %s 直升", exc, upscale_mode)
                z_lat = interpolate_video_5d(z0_low, H, W, upscale_mode)
        else:
            z_lat = interpolate_video_5d(z0_low, H, W, upscale_mode)
    z_pix = None
    if need_pix:
        z_pix = pixel_anchor_latent(z0_low, vae, (H, W))
    return z_lat, z_pix


# =========================================================================
# 渐进采样引擎
# =========================================================================
def _sigma_vec(sigmas):
    if torch.is_tensor(sigmas):
        return sigmas.detach().float().reshape(-1).cpu()
    return torch.tensor([float(x) for x in sigmas], dtype=torch.float32)


def _n_steps(sigmas):
    return max(1, int(sigmas.numel()) - 1)


def _euler_step(state, denoised, sigma, sigma_next):
    sig = torch.as_tensor(sigma, device=state.device, dtype=state.dtype).reshape(-1)[0]
    sig_n = torch.as_tensor(sigma_next, device=state.device, dtype=state.dtype).reshape(-1)[0]
    if float(sig.abs()) < 1e-12:
        return state
    step = ((sig_n - sig) / sig).to(device=state.device, dtype=state.dtype)
    return state + (state - denoised.to(device=state.device, dtype=state.dtype)) * step


def resolve_transition_k(pack, n_steps):
    n = max(2, int(n_steps))
    mode = str(pack.get("split_mode") or "highres_steps")
    if mode == "transition_step":
        k = int(pack.get("transition_step") or 6)
    else:
        high = int(pack.get("highres_steps") or 2)
        k = n - high
    k = max(1, min(k, n - 1))
    return int(k)


def require_euler(sampler_name, pack):
    """SelfLift 前缀只支持 Euler（s_churn=0）。"""
    name = str(sampler_name or "").strip() or "euler"
    mode = str(pack.get("sampler_mode") or "euler")
    if mode == "euler":
        return "euler"
    if name.lower() not in ("euler",):
        raise ValueError(
            f"SelfLift 只支持 Euler（s_churn=0）。当前采样器是 {name!r}，"
            "请把采样器改成 euler，或在 SelfLift 节点把「采样器」设为 euler。"
        )
    return name


def _is_nested(samples):
    if samples is None or torch.is_tensor(samples):
        return False
    return bool(getattr(samples, "is_nested", False))


def _streams(samples):
    """拆分 AV 流（不用 Tensor.unbind，那是 batch 轴）。"""
    if _is_nested(samples):
        return list(samples.unbind()), True
    if isinstance(samples, (tuple, list)):
        return list(samples), True
    if torch.is_tensor(samples):
        return [samples], False
    raise ValueError(f"SelfLift 期望 NestedTensor AV samples，得到 {type(samples)!r}")


def _repack_av_streams(parts, template=None):
    try:
        from comfy.nested_tensor import NestedTensor
        return NestedTensor(tuple(parts))
    except Exception:
        if template is not None and _is_nested(template.get("samples") if isinstance(template, dict) else template):
            try:
                return type(template["samples"] if isinstance(template, dict) else template)(tuple(parts))
            except Exception:
                pass
        return tuple(parts)


def _pack(streams, nested, template=None):
    if nested:
        return _repack_av_streams(list(streams), template)
    return streams[0]


def _isfinite_av(samples):
    try:
        for part in _streams(samples)[0]:
            if torch.is_tensor(part) and not torch.isfinite(part).all():
                return False
        return True
    except Exception:
        return True


def _from_callback(value, template_latent):
    if value is None:
        return None
    if isinstance(value, dict) and "samples" in value:
        return value["samples"]
    if _is_nested(value) or isinstance(value, (tuple, list)):
        return value
    if torch.is_tensor(value) and isinstance(template_latent, dict):
        tpl = template_latent.get("samples")
        if _is_nested(tpl):
            try:
                shapes = [tuple(p.shape) for p in tpl.unbind()]
                parts = list(comfy.utils.unpack_latents(value, shapes))
                return _repack_av_streams(parts, template_latent)
            except Exception:
                pass
    return value


def _latent_format(model):
    if hasattr(model, "get_model_object"):
        try:
            return model.get_model_object("latent_format")
        except Exception:
            pass
    inner = getattr(model, "model", model)
    fmt = getattr(inner, "latent_format", None)
    if fmt is not None:
        return fmt
    deeper = getattr(inner, "model", None)
    return getattr(deeper, "latent_format", None) if deeper is not None else None


def _model_sampling(model):
    if hasattr(model, "get_model_object"):
        try:
            return model.get_model_object("model_sampling")
        except Exception:
            pass
    inner = getattr(model, "model", model)
    ms = getattr(inner, "model_sampling", None)
    if ms is not None:
        return ms
    deeper = getattr(inner, "model", None)
    return getattr(deeper, "model_sampling", None) if deeper is not None else None


def _process_video_format(fmt, method, video):
    fn = getattr(fmt, method, None) if fmt is not None else None
    if not callable(fn):
        return video
    out = fn(video.float())
    if not torch.is_tensor(out):
        return video
    return out.to(device=video.device, dtype=video.dtype)


def _process_latent_out(model, samples):
    inner = getattr(model, "model", model)
    fn = getattr(inner, "process_latent_out", None)
    if callable(fn):
        try:
            return fn(samples)
        except Exception:
            pass
    fmt = _latent_format(model)
    streams, nested = _streams(samples)
    out = [_process_video_format(fmt, "process_out", s) if torch.is_tensor(s) else s for s in streams]
    return _pack(out, nested, samples)


def _process_latent_in(model, samples):
    inner = getattr(model, "model", model)
    fn = getattr(inner, "process_latent_in", None)
    if callable(fn):
        try:
            return fn(samples)
        except Exception:
            pass
    fmt = _latent_format(model)
    streams, nested = _streams(samples)
    out = [_process_video_format(fmt, "process_in", s) if torch.is_tensor(s) else s for s in streams]
    return _pack(out, nested, samples)


def sample_selflift_progressive(
    model,
    positive,
    negative,
    vae,
    latent,
    seed,
    cfg,
    steps,
    sampler_name,
    scheduler,
    sigmas,
    pack,
    shift_video=12.0,
    shift_audio=3.0,
):
    """低清前缀 + 3D lift/像素锚 + 高清尾部。返回高清 AV latent dict。

    通过 guider.sample 包装，在低清阶段的最后一步 callback 里捕获 x0/x，
    完成 lift 与重加噪后进入高清阶段。整条 NFE 数不变（复用过渡步预测）。
    """
    from comfy_extras.nodes_custom_sampler import (
        BasicGuider, BasicScheduler, CFGGuider, KSamplerSelect, RandomNoise, SamplerCustomAdvanced,
    )
    from comfy_extras.nodes_minimax_h3 import MiniMaxH3SigmaShift

    sampler_use = require_euler(sampler_name, pack)
    high_model = pack.get("sample_model") if pack.get("sample_model") is not None else model

    # 高清画布（从 latent 反推像素尺寸）
    streams, _nested = _streams(latent["samples"])
    video = streams[0]
    if video.ndim == 4:
        video = video.unsqueeze(0)
    # latent [B,C,T,H,W]，像素 = latent * VAE_SPATIAL
    lat_h, lat_w = int(video.shape[-2]), int(video.shape[-1])
    high_w, high_h = lat_w * VAE_SPATIAL, lat_h * VAE_SPATIAL

    scale = float(pack.get("lowres_scale") or 0.5)
    low_w, low_h = lowres_canvas(high_w, high_h, scale)
    if low_w >= high_w and low_h >= high_h:
        # scale≈1 退化：直接单阶段采样
        log.info("SelfLift scale=%.3f 在 %dx%d 下无渐进，退回单阶段采样", scale, high_w, high_h)
        return _sample_single(
            high_model, positive, negative, latent, seed, cfg, steps,
            sampler_name, scheduler, sigmas, shift_video, shift_audio,
        )

    dst_lat_h, dst_lat_w = pixel_to_latent_hw(low_w, low_h)
    upsample = str(pack.get("latent_upsample") or "bilinear")

    # 原始 latent 是否携带段间引导（桥接写的硬拷贝头部 + noise_mask）。
    # 段间引导路径：低清阶段缩放 latent（保留上一段尾部硬拷贝头部的降采样锚），并在低清
    # 画布上构建 keep-mask 锁死头部引导区，让上一段尾部信息贯穿低清→lift→高清全程
    # （根治「低清阶段丢锁定」这一断层病灶）；接缝的精确锁定仍由高清阶段原生 noise_mask
    # 负责（重加噪后回填锁定区为干净硬拷贝，见阶段 3 之后）。
    _nm_in = latent.get("noise_mask") if isinstance(latent, dict) else None
    _has_guide = _nm_in is not None and torch.is_tensor(_nm_in)

    # 低清阶段输入 latent：缩放视频（保留硬拷贝头部）+ 段间引导时构建低清 keep-mask。
    _keep_head = _guide_head_steps(latent) if _has_guide else 0
    low_latent = _resize_av_video(latent, dst_lat_h, dst_lat_w, upsample, keep_head_steps=_keep_head)
    low_positive = _resize_positive_spatial(positive, lat_h, lat_w, dst_lat_h, dst_lat_w, upsample)

    if _has_guide:
        log.info("[SelfLift 诊断] 检测到段间引导 noise_mask（shape=%s）：低清阶段保留头部锚 + keep-mask（%d 片锁定）",
                 tuple(_nm_in.shape), _keep_head)

    # SigmaShift 后的模型 + sigmas
    shifted = MiniMaxH3SigmaShift.execute(high_model, float(shift_video), float(shift_audio)).args[0]
    if sigmas is not None:
        sigma_t = _sigma_vec(sigmas)
    else:
        sigma_t = _sigma_vec(BasicScheduler.execute(shifted, str(scheduler), int(steps), 1.0).args[0])

    n_steps = _n_steps(sigma_t)
    k = resolve_transition_k(pack, n_steps)
    if k < 1 or k >= n_steps:
        raise ValueError(
            f"SelfLift transition k={k} 对 {n_steps} 步无效（需至少 1 低清 + 1 高清步）"
        )
    low_sigmas = sigma_t[: k + 1]
    high_sigmas = sigma_t[k:]
    log.info(
        "SelfLift: %dx%d → 低清画布 %dx%d（scale=%.2f），k=%d/%d（低清 %d 步 + 高清 %d 步），rho=%.2f",
        high_w, high_h, low_w, low_h, scale, k, n_steps, k, n_steps - k, float(pack.get("rho") or 0),
    )

    # ── 阶段 1：低清前缀 ──
    captured = {}

    def _make_noise(noise_seed):
        return RandomNoise.execute(int(noise_seed)).args[0]

    sampler_obj = KSamplerSelect.execute(sampler_use).args[0]
    neg = negative if negative else []
    if neg:
        low_guider = CFGGuider.execute(shifted, low_positive, neg, float(cfg)).args[0]
    else:
        low_guider = BasicGuider.execute(shifted, low_positive).args[0]

    orig_sample = low_guider.sample
    low_evaluations = 0

    def low_sample_wrapped(noise, latent_image, sampler, sigmas_in, **kwargs):
        nonlocal low_evaluations
        inner_cb = kwargs.get("callback")

        def callback(step, x0, x, total_steps):
            nonlocal low_evaluations
            idx = low_evaluations
            low_evaluations += 1
            if idx == k - 1:
                captured["state"] = x
                captured["x0"] = x0
            if inner_cb is not None:
                inner_cb(step, x0, x, total_steps)

        kwargs["callback"] = callback
        return orig_sample(noise, latent_image, sampler, sigmas_in, **kwargs)

    low_guider.sample = low_sample_wrapped
    try:
        SamplerCustomAdvanced.execute(
            _make_noise(seed), low_guider, sampler_obj, low_sigmas, low_latent,
        )
    finally:
        low_guider.sample = orig_sample

    x_low = _from_callback(captured.get("state"), low_latent)
    x0_low = _from_callback(captured.get("x0"), low_latent)
    if x0_low is None:
        raise RuntimeError("SelfLift：低清采样器未在过渡步上报 x0")

    x0_streams, _ = _streams(x0_low)
    x_streams, _ = _streams(x_low if x_low is not None else x0_low)
    high_streams, high_nested = _streams(latent["samples"])
    target_lat_h = int(high_streams[0].shape[-2])
    target_lat_w = int(high_streams[0].shape[-1])

    # ── 阶段 2：lift ──
    fmt = _latent_format(shifted)
    video_x0 = x0_streams[0]
    try:
        z0_low_vae = _process_video_format(fmt, "process_out", video_x0)
    except Exception:
        z0_low_vae = video_x0
        fmt = None

    rho = float(pack.get("rho") or 0)
    w_min = float(pack.get("w_min") or 0.5)
    w_max = float(pack.get("w_max") or 1.0)
    upscale_model = str(pack.get("upscale_model") or "") or ""
    need_pix = rho > 0.0 and w_max > 0.0
    # rho=1 且 w=1 时纯像素锚，无需直接 lift；否则需要 direct lift
    need_lat = not (rho >= 1.0 and w_min >= 1.0 and w_max >= 1.0)

    z_lat_vae, z_pix_vae = paired_lifts(
        z0_low_vae, vae, (target_lat_h, target_lat_w),
        upscale_model=upscale_model, upscale_mode=upsample,
        need_lat=need_lat, need_pix=need_pix,
    )

    if z_lat_vae is None and z_pix_vae is None:
        raise ValueError("SelfLift：rho=0 且未选 3D 权重，双路线都被禁用")

    z_lat = _process_video_format(fmt, "process_in", z_lat_vae) if z_lat_vae is not None and fmt is not None else z_lat_vae
    z_pix = _process_video_format(fmt, "process_in", z_pix_vae) if z_pix_vae is not None and fmt is not None else z_pix_vae

    if need_lat and z_lat is None:
        raise ValueError("SelfLift：无直接 lift 结果")

    if need_pix and z_pix is not None and need_lat:
        z0_high = artifact_aware_consistency_lift(z_lat, z_pix, rho, w_min, w_max)
    elif need_pix and z_pix is not None:
        z0_high = z_pix
    else:
        z0_high = z_lat

    z0_high = z0_high.to(device=video_x0.device, dtype=video_x0.dtype)

    # ── lift 后 DC 校准（消断层）：消除 lift 在头部引导区引入的逐通道直流偏置 ──
    # 对标参考项目 director/selflift/carry.py match_lift_prefix_dc。在 VAE 空间对
    # 头部 prefix 区逐通道减去相对「真实高清前任」的中位数差（clamp 到 ±0.05），
    # 让 lift 后的头部在统计上贴合上一段尾部，硬边界自然消失。随后再 process_in 回
    # 模型空间。仅在段间引导（_has_guide）时触发，单采/无桥接路径完全不受影响。
    if _has_guide:
        _head_steps_pre = _guide_head_steps(latent)
        if _head_steps_pre > 0 and high_streams and torch.is_tensor(high_streams[0]):
            try:
                z0_vae_cal = _process_video_format(fmt, "process_out", z0_high) if fmt is not None else z0_high
                z0_vae_cal = _match_lift_prefix_dc(z0_vae_cal, high_streams[0], _head_steps_pre)
                z0_high = _process_video_format(fmt, "process_in", z0_vae_cal) if fmt is not None else z0_vae_cal
                z0_high = z0_high.to(device=video_x0.device, dtype=video_x0.dtype)
            except Exception as _dc_e:
                log.warning("SelfLift 诊断：lift 后 DC 校准失败（跳过）：%r", _dc_e)

    # ── 阶段 3：重加噪 + 高清尾部 ──
    sigma_km1 = low_sigmas[-2] if low_sigmas.numel() >= 2 else low_sigmas[0]
    sigma_k = low_sigmas[-1]
    ms = _model_sampling(shifted)
    if ms is None or not callable(getattr(ms, "noise_scaling", None)) or not callable(getattr(ms, "inverse_noise_scaling", None)):
        raise RuntimeError("SelfLift：model_sampling 需提供 noise_scaling / inverse_noise_scaling")

    batch_index = latent.get("batch_index") if isinstance(latent, dict) else None
    video_noise = comfy.sample.prepare_noise(z0_high, (int(seed) + 1) % (1 << 64), batch_index).to(
        device=z0_high.device, dtype=z0_high.dtype
    )
    sigma_km1_t = torch.as_tensor(sigma_km1, device=z0_high.device, dtype=z0_high.dtype)
    video_state = ms.noise_scaling(sigma_km1_t, video_noise, z0_high)
    next_streams = [_euler_step(video_state, z0_high, sigma_km1, sigma_k)]
    for state, denoised in zip(x_streams[1:], x0_streams[1:]):
        next_streams.append(_euler_step(state, denoised, sigma_km1, sigma_k))
    while len(next_streams) < len(high_streams):
        next_streams.append(high_streams[len(next_streams)])

    resume_streams = []
    for part in next_streams:
        sig = torch.as_tensor(sigma_k, device=part.device, dtype=part.dtype)
        resume_streams.append(ms.inverse_noise_scaling(sig, part))

    resume_packed = _pack(resume_streams, high_nested, latent.get("samples"))
    resume_samples = _process_latent_out(shifted, resume_packed)
    if high_nested and not _is_nested(resume_samples):
        if torch.is_tensor(resume_samples):
            try:
                shapes = [tuple(p.shape) for p in high_streams]
                resume_samples = _repack_av_streams(
                    list(comfy.utils.unpack_latents(resume_samples, shapes)), latent
                )
            except Exception as exc:
                raise RuntimeError("SelfLift：process_latent_out 展平了 AV NestedTensor 且 unpack 失败") from exc
        else:
            resume_samples = _repack_av_streams(_streams(resume_samples)[0], latent)

    if not _isfinite_av(resume_samples):
        raise RuntimeError("SelfLift：过渡 Euler 后出现 NaN，请检查 3D 权重 / Euler 采样器")

    # ── 段间引导：重加噪后，把「头部引导区」整体回填为干净硬拷贝 ──
    # 关键 1（消花屏）：resume_samples 在阶段 3 被重加噪，锁定区带 sigma_km1 噪声；
    # 原生 noise_mask 语义是 mask=0 区 velocity 置零、保持当前值，若带噪就锁进噪声→花屏。
    # 关键 2（保衔接）：不只回填 mask<1 的锥形锁定片，而是把**整个头部引导区**（前
    # steps 片，含 mask=1 的自由生成片）都用上一段尾部硬拷贝回填。这样 mask=1 区在高清
    # 阶段从「上一段尾部」起步去噪，运动方向自然延续，而非从 lift 构图凭空重画→断层。
    if _has_guide:
        head_steps = _guide_head_steps(latent)
        rs_streams, rs_nested = _streams(resume_samples)
        if rs_streams and torch.is_tensor(rs_streams[0]) and head_steps > 0:
            # ── 诊断日志：验证回填是否干净生效（消花屏的关键指标）──
            try:
                rs_v = rs_streams[0]
                anc_v = high_streams[0]
                log.info("[SelfLift 诊断][回填前] resume shape=%s std=%.3f | anchor shape=%s std=%.3f",
                         tuple(rs_v.shape), float(rs_v.float().std()),
                         tuple(anc_v.shape), float(anc_v.float().std()))
            except Exception as _e:
                log.info("[SelfLift 诊断][回填前] 日志失败：%r", _e)
            rs_streams[0] = _restore_guide_head(rs_streams[0], high_streams[0], head_steps)
            resume_samples = _pack(rs_streams, rs_nested, resume_samples)
            try:
                rs_v2 = _streams(resume_samples)[0][0]
                anc_v = high_streams[0]
                if rs_v2.ndim >= 5 and anc_v.ndim >= 5:
                    h = min(head_steps, int(rs_v2.shape[2]), int(anc_v.shape[2]))
                    if h > 0:
                        diff = (rs_v2[:, :, :h] - anc_v[:, :, :h].to(rs_v2.device, rs_v2.dtype)).abs().mean()
                        log.info("[SelfLift 诊断][回填后] 头部%d片与anchor平均差异=%.6f（期望≈0，表示锁定区已干净回填）", h, float(diff))
            except Exception as _e2:
                log.info("[SelfLift 诊断][回填后] 日志失败：%r", _e2)

    high_latent = dict(latent)
    high_latent["samples"] = resume_samples

    # 高清阶段（zero noise：用 resume_samples 作为起点，不再重新加噪）
    # 段间引导：high_latent 保留原始 noise_mask（dict 浅拷贝自带），锁定区已在
    # 改动 2 回填为干净硬拷贝头部，故原生 noise_mask 语义与单采一致、不被污染。
    #
    # ── 00085 修复（交接文档第十四章）：schedule-matched 动态 remask ──
    # 根因：H3 段内清晰度单调衰减 → 接缝「糊尾接锐头」突变（lap 8→48）。
    # 静态锥形 mask 把上一段糊尾锁死在接缝区（mask≈0 不重绘），出片直接呈现糊尾。
    # 对标 Director _PrefixRemask：克隆高清模型挂 denoise_mask_function，每步把
    # 头部前缀权重重画为 live = base × next/current σ（下限 seam_min）——糊尾锚
    # （已回填为干净硬拷贝）在高清阶段逐步参与重绘、被模型重新去噪细化，与锐头
    # 拉平。锚权重始终 ≥ seam_min，不回退到自由重画（防断层/花屏回归）；
    # 安装失败时退回静态 mask（= 现状行为），单采路径完全不受影响。
    high_model_use = shifted
    if _has_guide:
        head_steps_rm = _guide_head_steps(latent)
        if head_steps_rm > 0 and high_streams and torch.is_tensor(high_streams[0]):
            v_ref = high_streams[0]
            v_shape = tuple(v_ref.unsqueeze(0).shape) if v_ref.ndim == 4 else tuple(v_ref.shape)
            high_model_use = _install_prefix_remask(
                shifted, head_steps_rm, high_sigmas, v_shape, _seam_floor_from_bridge(latent),
            )
        log.info(
            "[SelfLift 诊断] 高清阶段：原生 noise_mask + 动态 remask（前缀 %d 片随 sigma 重画，糊尾重绘细化）",
            head_steps_rm,
        )
    if neg:
        high_guider = CFGGuider.execute(high_model_use, positive, neg, float(cfg)).args[0]
    else:
        high_guider = BasicGuider.execute(high_model_use, positive).args[0]

    # 用 _FixedNoise 传递 resume_samples（等价 zero_noise + latent 起点）
    class _FixedNoise:
        def __init__(self, noise, seed=0):
            self.seed = int(seed or 0)
            self._noise = noise

        def generate_noise(self, input_latent):
            return self._noise

    noise_obj = _FixedNoise(_zero_like_nested(resume_samples))
    try:
        out = SamplerCustomAdvanced.execute(
            noise_obj, high_guider, sampler_obj, high_sigmas, high_latent,
        ).args[0]
    finally:
        # 释放引用
        pass

    return out


def _zero_like_nested(samples):
    if torch.is_tensor(samples):
        return torch.zeros_like(samples)
    if _is_nested(samples):
        parts = tuple(torch.zeros_like(p) for p in samples.unbind())
        try:
            from comfy.nested_tensor import NestedTensor
            return NestedTensor(parts)
        except Exception:
            return parts
    if isinstance(samples, (tuple, list)):
        return tuple(torch.zeros_like(p) for p in samples)
    raise TypeError(f"无法为 {type(samples)!r} 构造零噪声")


def _sample_single(model, positive, negative, latent, seed, cfg, steps,
                   sampler_name, scheduler, sigmas, shift_video, shift_audio):
    """退化：单阶段采样（与官方链路一致）。"""
    from comfy_extras.nodes_custom_sampler import (
        BasicGuider, BasicScheduler, CFGGuider, KSamplerSelect, RandomNoise, SamplerCustomAdvanced,
    )
    from comfy_extras.nodes_minimax_h3 import MiniMaxH3SigmaShift
    shifted = MiniMaxH3SigmaShift.execute(model, float(shift_video), float(shift_audio)).args[0]
    if sigmas is not None:
        sigma_t = _sigma_vec(sigmas)
    else:
        sigma_t = _sigma_vec(BasicScheduler.execute(shifted, str(scheduler), int(steps), 1.0).args[0])
    sampler_obj = KSamplerSelect.execute(str(sampler_name)).args[0]
    neg = negative if negative else []
    if neg:
        guider = CFGGuider.execute(shifted, positive, neg, float(cfg)).args[0]
    else:
        guider = BasicGuider.execute(shifted, positive).args[0]
    noise = RandomNoise.execute(int(seed)).args[0]
    return SamplerCustomAdvanced.execute(noise, guider, sampler_obj, sigma_t, latent).args[0]


# =========================================================================
# AV latent / conditioning 缩放
# =========================================================================
def _resize_av_video(latent, dst_h, dst_w, mode="bilinear", keep_head_steps=0):
    """低清阶段缩放视频 latent，可选地在低清画布上对头部引导区做 keep-mask 锁定。

    keep_head_steps>0 时（段间引导路径）：
    - 视频流空间缩放到低清网格（时间轴不变，头部上一段尾部硬拷贝随之降采样保留）；
    - 构建一份**低清分辨率的 noise_mask**，头部前 keep_head_steps 片置 0（keep-mask，
      锁死），让低清前缀从「上一段尾部的降采样锚」起步、不被自由重画；
    - 这使上一段尾部信息贯穿低清→lift→高清全程，根治「低清阶段丢锁定」这一断层病灶。

    对标参考项目 director/selflift/carry.py 的 lock_prefix_keep_mask + copy_low_tail。
    音频流不参与 mask（音频走关键帧 cond 路径），缩放时原样保留。
    """
    streams, nested = _streams(latent["samples"])
    video = streams[0]
    streams[0] = interpolate_video_5d(video, dst_h, dst_w, mode)
    out = dict(latent)
    out["samples"] = _pack(streams, nested, latent)
    if keep_head_steps > 0 and torch.is_tensor(streams[0]):
        v = streams[0]
        if v.ndim == 4:
            v = v.unsqueeze(0)
        if v.ndim == 5:
            t = int(v.shape[2])
            h = int(v.shape[3])
            w = int(v.shape[4])
            steps = min(int(keep_head_steps), t)
            mask = torch.ones((1, 1, t, h, w), device=v.device, dtype=torch.float32)
            if steps > 0:
                mask[:, :, :steps] = 0.0  # keep-mask：头部引导区锁死
            out["noise_mask"] = mask
            log.info(
                "[SelfLift 诊断] 低清阶段保留 keep-mask：头部 %d 片锁定（mask=0），锚=上一段尾部降采样",
                steps,
            )
        else:
            out.pop("noise_mask", None)
    else:
        out.pop("noise_mask", None)  # 缩放后旧 mask 形状不匹配
    return out


def _clean_initial_latent(latent, dst_h, dst_w, mode="bilinear"):
    """低清阶段的干净初始 latent：只清零视频流（纯噪声起点），音频流原样保留，去掉桥接头部与 noise_mask。

    段间引导只在高清阶段启用。低清阶段只生成整体构图，不继承上一段尾部内容，
    也不携带 noise_mask——避免低清降采样打断原生 mask 链路导致花屏。
    视频流时间维度与原始 latent 一致（同帧数），空间缩放到低清网格；音频流不参与缩放。
    """
    streams, nested = _streams(latent["samples"])
    clean = list(streams)
    if streams and torch.is_tensor(streams[0]):
        z = torch.zeros_like(streams[0])
        z = interpolate_video_5d(z, dst_h, dst_w, mode)
        clean[0] = z
    out = dict(latent)
    out["samples"] = _pack(clean, nested, latent)
    out.pop("noise_mask", None)
    out.pop("wp_h3_bridge", None)
    return out


def _guide_head_steps(latent):
    """从桥接元数据反推「头部引导区」的时间片数。

    bridge['crop'] = 覆盖上一段尾部像素帧数（= 硬拷贝进头部的时间片数对应的像素帧），
    用 FRAME_PER_TOKEN 精确反推时间片数 steps。用于把整个头部引导区（含 mask=1 的
    自由生成片 + mask<1 的锥形锁定片）整体回填为上一段尾部，保证段间运动方向延续。
    """
    meta = latent.get("wp_h3_bridge") if isinstance(latent, dict) else None
    if not isinstance(meta, dict):
        return 0
    crop = int(meta.get("crop", 0) or 0)
    if crop <= 0:
        return 0
    k, covered = 0, 0
    while covered < crop:
        covered += FRAME_PER_TOKEN[k % 5]
        k += 1
    return k if covered == crop else k


def _match_lift_prefix_dc(lifted, previous, prefix_steps):
    """消除 lift 在「可丢弃的头部引导区」引入的逐通道 DC 偏置。

    对标参考项目 director/selflift/carry.py 的 match_lift_prefix_dc（Apache-2.0）。

    3D lift 升采样会把低清重画结果重构到高清，头部 prefix 区相对「真实高清前任」
    （上一段尾部硬拷贝 anchor）会产生通道级直流偏移。这个偏移正是「整头硬拷贝」后
    接缝仍残留硬边界/纹理突变的来源之一（lift 分布 ≠ 前任分布）。

    做法：对比 lift 后头部 prefix 区与真实前任，逐通道取中位数差（DC），clamp 到
    ±_LIFT_DC_CLAMP，只从 prefix 区减去。绝不外溢到新生成帧（外溢会在 overlap
    裁剪后反弹）。这是「去偏移」而非「硬切/blend」，锁死区仍 100% 干净回填。

    两者同处 VAE 空间 [B,C,T,H,W]。
    """
    if not torch.is_tensor(lifted) or not torch.is_tensor(previous):
        return lifted
    a = lifted.unsqueeze(0) if lifted.ndim == 4 else lifted
    b = previous.unsqueeze(0) if previous.ndim == 4 else previous
    squeezed = lifted.ndim == 4
    if a.ndim != 5 or b.ndim != 5:
        return lifted
    if a.shape[:2] != b.shape[:2] or tuple(a.shape[-2:]) != tuple(b.shape[-2:]):
        return lifted
    n = min(max(0, int(prefix_steps)), int(a.shape[2]), int(b.shape[2]))
    if n < 1:
        return lifted
    b = b.to(device=a.device)
    deltas = []
    for ch in range(int(a.shape[1])):
        diff = a[:, ch, :n].float() - b[:, ch, :n].float()
        deltas.append(diff.reshape(-1).median())
        del diff
    dc = torch.stack(deltas).clamp(-float(_LIFT_DC_CLAMP), float(_LIFT_DC_CLAMP))
    dc = dc.to(device=a.device, dtype=a.dtype).view(1, -1, 1, 1, 1)
    out = a.clone()
    out[:, :, :n] = out[:, :, :n] - dc
    if squeezed:
        out = out.squeeze(0)
    log.info(
        "SelfLift seam DC: prefix=%d clamp=%.3f max_abs=%.5f",
        n, _LIFT_DC_CLAMP, float(dc.detach().float().abs().max().item()),
    )
    return out


def _seam_floor_from_bridge(latent):
    """从桥接元数据读接缝重绘底线（seam_redraw），缺省 _DEFAULT_SEAM_MIN。"""
    meta = latent.get("wp_h3_bridge") if isinstance(latent, dict) else None
    raw = _DEFAULT_SEAM_MIN
    if isinstance(meta, dict):
        try:
            raw = float(meta.get("seam", _DEFAULT_SEAM_MIN))
        except (TypeError, ValueError):
            raw = _DEFAULT_SEAM_MIN
    if not math.isfinite(raw):
        raw = _DEFAULT_SEAM_MIN
    # 【00086 实测修正】seam_redraw=0 时动态 remask 的 floor 也变 0，末期锁死、
    # 糊尾细化不发生。对动态 remask 的 floor 设最低工作底线 _SEAM_FLOOR_MIN：
    # seam_redraw=0 的「视觉硬锁」语义由低清 keep-mask + 静态锥形共同保证；
    # 高清阶段的动态 remask 只负责把糊尾交给模型细化，0.10 恰是 Director
    # SEAM_MIN_MASK 的默认值。用户显式设 >0（如 0.3~0.5）时按用户值生效。
    return max(_SEAM_FLOOR_MIN, min(0.95, raw))


def _prefix_token_weights_local(prefix_steps, seam_min):
    """头部时间片的静态去噪权重（与 H3段间衔接节点 _prefix_token_weights 同款）。

    前 (n-taper) 片 = 1.0（自由生成），最后 SEAM_TAPER_TOKENS 片线性锥形降到
    seam_min（≈硬锁上一段尾部）。动态 remask 以此为基底再乘 sigma 比例。
    """
    n = int(prefix_steps)
    if n < 1:
        return ()
    taper = max(1, min(_SEAM_TAPER_TOKENS, n))
    head = n - taper
    floor = max(0.0, min(0.95, float(seam_min)))
    weights = [1.0] * head
    weights.extend(1.0 + (floor - 1.0) * (float(i + 1) / float(taper)) for i in range(taper))
    return tuple(weights)


class _PrefixRemask:
    """schedule-matched 动态前缀 remask（对标 Director _PrefixRemask，Apache-2.0 思路移植）。

    安装在高清阶段模型克隆的 model_options["denoise_mask_function"] 上，comfy/samplers.py
    的 KSamplerX0Inpaint.__call__ 在**每一步**用当前 sigma 调用它，重画视频 mask 的
    头部前缀权重：

        live = base(锥形权重) × next_sigma / current_sigma，下限 seam_min

    语义：采样早期（sigma 大、ratio 大）前缀 mask 更接近静态锥形；采样末期 sigma → 0
    （ratio → 0）权重压到 seam_min 底线——糊尾锚始终「部分重绘 + 部分保留」，而不是
    静态 mask 的「几乎全锁死」。重绘起点是干净硬拷贝 anchor（_restore_guide_head 已
    回填），模型在去噪中重新细化糊尾 → 接缝清晰度与锐头拉平，且锚权重始终 ≥ seam_min，
    不回退到自由重画（防断层/花屏回归）。

    mask 到达形态（与 stock samplers.py prepare/pack 链路一致）：
      - packed [B, 1, total]（AV 嵌套 latent 常态：前 C*T*H*W 个元素为视频流）；
      - 5 维 [B, C, T, H, W] 视频张量（单流兜底）；
      - NestedTensor 流列表（兜底）。
    """

    def __init__(self, prefix_steps, sigmas, video_shape, seam_min):
        self.prefix_steps = int(prefix_steps)
        self.sigmas = self._schedule_values(sigmas)
        self.video_shape = tuple(int(x) for x in video_shape) if video_shape else None
        self.seam_min = max(0.0, min(0.95, float(seam_min)))

    @staticmethod
    def _schedule_values(sigmas):
        if torch.is_tensor(sigmas):
            raw = sigmas.detach().float().reshape(-1).cpu().tolist()
        else:
            raw = list(sigmas or ())
        return sorted({float(v) for v in raw if math.isfinite(float(v)) and float(v) >= 0.0}, reverse=True)

    def _next_sigma_ratio(self, current):
        """调度中 < current 的最大 sigma 与 current 之比（下一步收敛比例）。"""
        cur = float(current)
        if not math.isfinite(cur) or cur <= 0.0:
            return 0.0
        tol = max(1e-7, abs(cur) * 1e-6)
        for cand in self.sigmas:  # 已按降序排列
            if cand < cur - tol:
                return max(0.0, min(1.0, cand / cur))
        return 0.0

    def _live_weights(self, sigma):
        current = float(torch.as_tensor(sigma).detach().float().reshape(-1)[0])
        ratio = self._next_sigma_ratio(current)
        floor = float(self.seam_min)
        live = []
        for base in _prefix_token_weights_local(self.prefix_steps, floor):
            value = float(base) * max(0.0, float(ratio))
            if floor > 0.0:
                value = max(floor, value)
            live.append(max(0.0, min(1.0, value)))
        return torch.tensor(live, dtype=torch.float32)

    @staticmethod
    def _apply_weights(video, weights):
        """把权重写到视频 mask 的时间前缀（空间均匀广播）。"""
        n = int(weights.numel())
        if n < 1 or not torch.is_tensor(video):
            return video
        w = weights.to(device=video.device, dtype=video.dtype)
        out = video.clone()
        if video.ndim == 5 and n <= int(video.shape[2]):
            view = [1] * 5
            view[2] = n
            out[:, :, :n] = w.view(*view)
            return out
        if video.ndim == 3 and n <= int(video.shape[-1]):
            out[..., :n] = w.view(1, 1, n)
            return out
        if video.ndim == 4 and n <= int(video.shape[2]):
            view = [1] * 4
            view[2] = n
            out[:, :, :n] = w.view(*view)
            return out
        return video

    @staticmethod
    def _quantize(mask):
        """ceil(x*256)/256：避免 fp16 下 mask 精度丢失（Director 同款）。"""
        return torch.ceil(mask.float() * 256.0).div(256.0).to(dtype=mask.dtype)

    def _sync_shapes(self, extra_options=None):
        """优先用采样器实时 latent_shapes 校正视频形状（对齐模型输入空间）。"""
        model = (extra_options or {}).get("model") if extra_options else None
        shapes = getattr(model, "latent_shapes", None) if model is not None else None
        if not shapes:
            return
        try:
            video = tuple(int(x) for x in shapes[0])
            if len(video) == 5:
                self.video_shape = video
        except Exception:
            return

    def denoise_mask_function(self, sigma, denoise_mask, extra_options=None):
        self._sync_shapes(extra_options)
        weights = self._live_weights(sigma)

        # 情形 1：packed [B,1,total]（AV 嵌套 latent：前 elems 个元素是视频流）
        if (
            torch.is_tensor(denoise_mask)
            and denoise_mask.ndim == 3
            and self.video_shape is not None
            and len(self.video_shape) == 5
        ):
            elems = 1
            for d in self.video_shape[1:]:
                elems *= int(d)
            last = int(denoise_mask.shape[-1])
            if last >= elems:
                try:
                    packed = denoise_mask.clone()
                    video = packed[..., :elems].reshape((int(packed.shape[0]),) + self.video_shape[1:])
                    video = self._quantize(self._apply_weights(video, weights))
                    packed[..., :elems] = video.reshape(int(packed.shape[0]), 1, elems).to(dtype=packed.dtype)
                    return packed
                except RuntimeError:
                    return denoise_mask
            return self._quantize(self._apply_weights(denoise_mask, weights))

        # 情形 2：5 维视频 mask（单流）
        if torch.is_tensor(denoise_mask) and denoise_mask.ndim == 5:
            return self._quantize(self._apply_weights(denoise_mask, weights))

        # 情形 3：NestedTensor / 列表形态（兜底：只重画视频流）
        try:
            if not torch.is_tensor(denoise_mask) and hasattr(denoise_mask, "unbind"):
                parts = list(denoise_mask.unbind())
                if parts and torch.is_tensor(parts[0]):
                    parts = list(parts)
                    parts[0] = self._quantize(self._apply_weights(parts[0], weights))
                    return _repack_av_streams(parts, denoise_mask)
        except Exception as _exc:
            log.warning("[SelfLift] 动态 remask：NestedTensor 分支失败（%s），保持原 mask", _exc)
        return denoise_mask


def _install_prefix_remask(model, prefix_steps, sigmas, video_shape, seam_min):
    """克隆模型并挂上动态前缀 remask；失败时退回原模型（静态 mask 兜底=现状行为）。"""
    if model is None or not callable(getattr(model, "clone", None)):
        return model
    n = int(prefix_steps or 0)
    if n < 1 or not video_shape:
        return model
    try:
        patched = model.clone()
        if not callable(getattr(patched, "set_model_denoise_mask_function", None)):
            log.warning("[SelfLift] 模型无 denoise-mask 钩子，动态 remask 跳过（静态 mask 兜底）")
            return model
        state = _PrefixRemask(n, sigmas, video_shape, seam_min)
        patched.set_model_denoise_mask_function(state.denoise_mask_function)
        log.info(
            "[SelfLift 段间引导] schedule-matched 动态 remask 已安装：prefix=%d 片，seam_min=%.2f，"
            "video_shape=%s（糊尾锚将在高清阶段按 sigma 比例逐步重绘细化）",
            n, float(seam_min), tuple(video_shape),
        )
        return patched
    except Exception as exc:
        log.warning("[SelfLift] 动态 remask 安装失败（静态 mask 兜底）：%s", exc)
        return model


def _restore_guide_head(z0_high, anchor, head_steps):
    """把 z0_high 头部前 head_steps 个时间片**整体**替换为 anchor（上一段尾部硬拷贝）。

    z0_high / anchor 同处 VAE 空间 [B,C,T,H,W]；head_steps 为头部引导区时间片数。

    为什么必须「整体硬拷贝」而非「锥形 blend」（2026-12-01 踩坑修正）：
    - noise_mask 语义：mask=1 自由生成，mask≈0 → velocity=0 → 保持当前值（锁死）。
    - 头部 7 片里后 4 片是「锥形锁定区」（mask 0.775→0.10），高清阶段几乎不重绘。
    - 若对这 4 片做 blend（保留部分 lift 结果），lift 的噪声/重构痕会被「锁死」成
      接缝花屏——这正是方案 B（blend_steps）实测导致 f73/f158 整幅马赛克的根因。
    - 因此锁定区必须 100% 回填干净 anchor；前 3 片（mask=1 自由区）也回填 anchor
      作为去噪起点，让高清阶段从上一段尾部自然起步，运动方向延续（消断层）。
    """
    if not torch.is_tensor(z0_high) or not torch.is_tensor(anchor):
        return z0_high
    steps = int(head_steps)
    if steps <= 0:
        return z0_high
    t = z0_high.shape[2] if z0_high.ndim >= 5 else 0
    if t <= 0:
        return z0_high
    steps = min(steps, t)
    a = anchor.to(device=z0_high.device, dtype=z0_high.dtype)
    # 空间对齐（同 VAE 空间通常一致，这里兜底插值）
    if a.shape[-2:] != z0_high.shape[-2:]:
        a = F.interpolate(a.float(), size=(z0_high.shape[-2], z0_high.shape[-1]),
                          mode="bilinear", align_corners=False).to(z0_high.dtype)
    # 时间维兜底：anchor 时间片数不足时只按 min 处理
    if a.shape[2] < steps:
        a = F.pad(a, (0, 0, 0, 0, 0, steps - a.shape[2]))
    out = z0_high
    if out.ndim == 5:
        out = out.clone()
        out[:, :, :steps] = a[:, :, :steps]
    return out


def _restore_guide_region(z0_high, mask, anchor):
    """lift 后把「接缝锁定区」（mask≈0）回填为原始硬拷贝头部 anchor。

    三者同处 VAE 空间：
    z0_high: [B,C,T,H,W] lift 结果（VAE 空间）
    mask:    [1,1,T,H,W] 或 [1,1,1,H,W] 原生 noise_mask（0=锁定，1=生成）
    anchor:  [B,C,T,H,W] 原始 latent 的 video 流（含桥接硬拷贝的上一段尾部）

    仅对视频流做回填；音频流保持 lift 结果（音频走关键帧 cond，不参与 mask）。
    支持锥形连续权重：z0*mask + anchor*(1-mask)。
    """
    if mask is None or not torch.is_tensor(mask) or anchor is None or not torch.is_tensor(anchor):
        return z0_high
    m = mask.float()
    # 空间尺寸对齐：mask 可能 [1,1,T,H,W]，z0/anchor 是 [B,C,T,H,W]
    if m.shape[-2:] != z0_high.shape[-2:]:
        m = F.interpolate(
            m.reshape(1, 1, -1, m.shape[-2], m.shape[-1]) if m.ndim == 5 else m.unsqueeze(0),
            size=(z0_high.shape[-2], z0_high.shape[-1]), mode="bilinear", align_corners=False,
        )
        if m.ndim == 5:
            m = m.reshape(1, 1, z0_high.shape[2], z0_high.shape[-2], z0_high.shape[-1])
    # 时间维度对齐
    if m.ndim == 5 and m.shape[2] == 1 and z0_high.shape[2] > 1:
        m = m.expand(-1, -1, z0_high.shape[2], -1, -1)
    elif m.ndim == 5 and m.shape[2] != z0_high.shape[2]:
        m = F.interpolate(m, size=(z0_high.shape[2], z0_high.shape[-2], z0_high.shape[-1]),
                          mode="trilinear", align_corners=False)
    # 广播到 [B,C,T,H,W]
    m = m.to(device=z0_high.device, dtype=z0_high.dtype)
    while m.ndim < z0_high.ndim:
        m = m.unsqueeze(1)
    # anchor 对齐到 z0_high（同 VAE 空间，仅做形状/设备/类型对齐）
    a = anchor.to(device=z0_high.device, dtype=z0_high.dtype)
    if a.shape != z0_high.shape:
        a = F.interpolate(a.float(), size=(z0_high.shape[-2], z0_high.shape[-1]),
                          mode="bilinear", align_corners=False).to(z0_high.dtype)
    # 回填：锁定区(mask→0)取 anchor，生成区(mask→1)取 lift 结果
    out = z0_high * m + a * (1.0 - m)
    return out.to(dtype=z0_high.dtype)


def _resize_keyframe_latent(lat, h, w, mode):
    if not torch.is_tensor(lat):
        return lat
    if lat.ndim == 5:
        b, c, t = lat.shape[:3]
        flat = lat.float().permute(0, 2, 1, 3, 4).reshape(b * t, c, lat.shape[-2], lat.shape[-1])
        align = False if mode == "bilinear" else None
        kwargs = {"mode": mode, "align_corners": align} if mode == "bilinear" else {"mode": mode}
        resized = F.interpolate(flat, size=(h, w), **kwargs)
        resized = resized.reshape(b, t, c, h, w).permute(0, 2, 1, 3, 4)
        source_mean = lat.float().mean(dim=(-2, -1), keepdim=True)
        resized_mean = resized.mean(dim=(-2, -1), keepdim=True)
        return (resized + (source_mean - resized_mean)).to(lat)
    if lat.ndim == 4:
        align = False if mode == "bilinear" else None
        kwargs = {"mode": mode, "align_corners": align} if mode == "bilinear" else {"mode": mode}
        resized = F.interpolate(lat.float(), size=(h, w), **kwargs)
        source_mean = lat.float().mean(dim=(-2, -1), keepdim=True)
        resized_mean = resized.mean(dim=(-2, -1), keepdim=True)
        return (resized + (source_mean - resized_mean)).to(lat)
    return lat


def _spatial_match(tensor, src_h, src_w):
    if not torch.is_tensor(tensor) or tensor.ndim < 4:
        return False
    return int(tensor.shape[-2]) == int(src_h) and int(tensor.shape[-1]) == int(src_w)


def _resize_maybe(tensor, src_h, src_w, dst_h, dst_w, mode):
    if not _spatial_match(tensor, src_h, src_w):
        return tensor
    return interpolate_video_5d(tensor, dst_h, dst_w, mode)


def _rebuild_layout(payload, latent_t, tile_h, tile_w, audio_t):
    """按低清尺寸重建 MiniMax PackedLayout，避免 RoPE 空间网格与 latent 失配。"""
    from comfy.ldm.minimax.model import PackedLayout
    old = payload.get("layout")
    text_len = 0
    signature = getattr(old, "signature", None) if old is not None else None
    if signature:
        text_len = int(signature[0])
    elif old is not None and getattr(old, "segments", None):
        start, stop, kind = old.segments[0]
        if kind == "text":
            text_len = int(stop - start)
    kwargs = {
        "keyframes": payload.get("keyframes"),
        "refs": payload.get("refs"),
    }
    try:
        import inspect as _inspect
        params = _inspect.signature(PackedLayout.__init__).parameters
        if "frame_count" in params or any(
            p.kind is _inspect.Parameter.VAR_KEYWORD for p in params.values()
        ):
            kwargs["frame_count"] = payload.get("frame_count")
    except (TypeError, ValueError):
        pass
    even_h = (int(tile_h) + 1) // 2 * 2
    even_w = (int(tile_w) + 1) // 2 * 2
    args = (text_len, int(latent_t), even_h, even_w, int(audio_t))
    try:
        return PackedLayout(*args, **kwargs)
    except TypeError:
        kwargs.pop("frame_count", None)
        return PackedLayout(*args, **kwargs)


def _resize_payload(payload, src_h, src_w, dst_h, dst_w, mode):
    new_payload = dict(payload)
    keyframes = []
    for item in list(payload.get("keyframes") or []):
        copied = dict(item)
        lat = item.get("latent")
        if torch.is_tensor(lat):
            copied["latent"] = _resize_maybe(lat, src_h, src_w, dst_h, dst_w, mode)
        keyframes.append(copied)
    if keyframes:
        new_payload["keyframes"] = keyframes
    cond_video = payload.get("cond_video_latents")
    if cond_video:
        new_payload["cond_video_latents"] = [
            _resize_maybe(item, src_h, src_w, dst_h, dst_w, mode) for item in cond_video
        ]
    layout = payload.get("layout")
    latent_t = int(getattr(layout, "latent_t", 0) or 0)
    audio_t = int(getattr(layout, "audio_t", 0) or 0)
    if latent_t <= 0:
        sig = getattr(layout, "signature", None)
        if sig and len(sig) >= 5:
            latent_t = int(sig[1])
            audio_t = int(sig[4]) if audio_t <= 0 else audio_t
    if latent_t <= 0:
        for kf in keyframes:
            lat = kf.get("latent")
            if torch.is_tensor(lat) and lat.ndim >= 3:
                latent_t = int(lat.shape[-3] if lat.ndim >= 5 else lat.shape[-3])
                break
    new_payload["layout"] = _rebuild_layout(new_payload, max(1, latent_t), dst_h, dst_w, audio_t)
    return new_payload


def _resize_shapes(shapes, src_h, src_w, dst_h, dst_w):
    if not shapes:
        return shapes
    out = []
    for shape in shapes:
        try:
            dims = list(shape)
        except TypeError:
            out.append(shape)
            continue
        if len(dims) >= 5 and int(dims[-2]) == int(src_h) and int(dims[-1]) == int(src_w):
            dims[-2] = int(dst_h)
            dims[-1] = int(dst_w)
            out.append(tuple(dims))
        else:
            out.append(shape)
    return type(shapes)(out) if not isinstance(shapes, list) else out


def _resize_model_cond(cond, src_h, src_w, dst_h, dst_w, mode):
    import copy as _copy
    payload = getattr(cond, "cond", None)
    if isinstance(payload, dict) and (
        payload.get("keyframes") is not None
        or payload.get("layout") is not None
        or payload.get("cond_video_latents") is not None
    ):
        cloned = _copy.copy(cond)
        cloned.cond = _resize_payload(payload, src_h, src_w, dst_h, dst_w, mode)
        return cloned
    if torch.is_tensor(payload) and _spatial_match(payload, src_h, src_w):
        cloned = _copy.copy(cond)
        cloned.cond = interpolate_video_5d(payload, dst_h, dst_w, mode)
        return cloned
    if isinstance(payload, (list, tuple)) and payload:
        first = payload[0]
        if isinstance(first, (list, tuple)) and len(first) >= 5:
            cloned = _copy.copy(cond)
            cloned.cond = _resize_shapes(payload, src_h, src_w, dst_h, dst_w)
            return cloned
    return cond


def _resize_positive_spatial(positive, src_h, src_w, dst_h, dst_w, mode="bilinear"):
    if int(src_h) == int(dst_h) and int(src_w) == int(dst_w):
        return positive
    cloned = []
    for item in positive or []:
        if not isinstance(item, (list, tuple)) or len(item) < 2:
            cloned.append(item)
            continue
        tensor, meta = item[0], item[1]
        if not isinstance(meta, dict):
            cloned.append(list(item) if isinstance(item, tuple) else item)
            continue
        new_meta = dict(meta)
        mconds = meta.get("model_conds")
        if isinstance(mconds, dict):
            new_mconds = dict(mconds)
            for key, cond in mconds.items():
                new_mconds[key] = _resize_model_cond(cond, src_h, src_w, dst_h, dst_w, mode)
            new_meta["model_conds"] = new_mconds
        kfs = meta.get("minimax_keyframes")
        if isinstance(kfs, list) and kfs:
            resized = []
            for kf in kfs:
                if not isinstance(kf, dict):
                    resized.append(kf)
                    continue
                copied = dict(kf)
                lat = kf.get("latent")
                if torch.is_tensor(lat):
                    copied["latent"] = _resize_keyframe_latent(lat, dst_h, dst_w, mode)
                resized.append(copied)
            new_meta["minimax_keyframes"] = resized
        cloned.append([tensor, new_meta])
    return cloned
