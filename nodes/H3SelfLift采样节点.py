# -*- coding: utf-8 -*-
"""H3 SelfLift 双采节点：渐进分辨率采样参数打包。

把 SelfLift（渐进分辨率采样，arXiv:2609.02036）的参数打包成一个 SELFLIFT 对象，
接到「🐳 WP H3分段编排」节点的 selflift 输入口后，每段的首次采样会变成：
  低清前缀（前 k 步，lowres_scale 降采样画布）→ 3D lift / 像素锚 → 高清尾部。

两条提升(lift)路线（可组合）：
  - 外部 H3 3D latent 放大权重：rho=0 时走学习式 3D lift（推荐默认，避免 VAE 往返）；
  - SelfLift-zero 像素锚：rho>0 时解码低清 x0 → lanczos 放大 → 重编码，按 w_min/w_max 混入。

未接入 selflift 口时，分段编排节点保持原单阶段采样不变。
"""
from .selflift_core import (
    list_h3_latent_upscale_models,
    SELFLIFT_KEY,
)

SPLIT_MODES = ("transition_step", "highres_steps")
UPSAMPLE_MODES = ("bilinear", "nearest")
SAMPLER_MODES = ("euler", "follow_director")

DEFAULT_HIGHRES_STEPS = 2
DEFAULT_TRANSITION_STEP = 6
DEFAULT_LOWRES_SCALE = 0.5
DEFAULT_RHO = 0.0
DEFAULT_W_MIN = 0.5
DEFAULT_W_MAX = 1.0


def _clamp_float(raw, default, lo, hi):
    try:
        n = float(raw if raw is not None else default)
    except (TypeError, ValueError):
        n = default
    if n != n:
        n = default
    return max(lo, min(hi, n))


def _clamp_int(raw, default, lo, hi):
    try:
        n = int(raw if raw is not None else default)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def pack_selflift(
    split_mode="highres_steps",
    highres_steps=DEFAULT_HIGHRES_STEPS,
    transition_step=DEFAULT_TRANSITION_STEP,
    lowres_scale=DEFAULT_LOWRES_SCALE,
    sampler_mode="euler",
    upscale_model="",
    rho=DEFAULT_RHO,
    w_min=DEFAULT_W_MIN,
    w_max=DEFAULT_W_MAX,
    latent_upsample="bilinear",
    model_hires=None,
):
    mode = str(split_mode or "transition_step").strip().lower()
    if mode not in SPLIT_MODES:
        mode = "transition_step"
    samp = str(sampler_mode or "euler").strip().lower()
    if samp not in SAMPLER_MODES:
        samp = "euler"
    up = str(latent_upsample or "bilinear").strip().lower()
    if up not in UPSAMPLE_MODES:
        up = "bilinear"
    w_lo = _clamp_float(w_min, DEFAULT_W_MIN, 0.0, 1.0)
    w_hi = _clamp_float(w_max, DEFAULT_W_MAX, 0.0, 1.0)
    if w_hi < w_lo:
        w_lo, w_hi = w_hi, w_lo
    return {
        SELFLIFT_KEY: True,
        "enabled": True,
        "split_mode": mode,
        "highres_steps": _clamp_int(highres_steps, DEFAULT_HIGHRES_STEPS, 1, 64),
        "transition_step": _clamp_int(transition_step, DEFAULT_TRANSITION_STEP, 1, 200),
        "lowres_scale": _clamp_float(lowres_scale, DEFAULT_LOWRES_SCALE, 0.4, 1.0),
        "sampler_mode": samp,
        "rho": _clamp_float(rho, DEFAULT_RHO, 0.0, 1.0),
        "w_min": w_lo,
        "w_max": w_hi,
        "latent_upsample": up,
        "upscale_model": str(upscale_model or ""),
        "sample_model": model_hires,
    }


class H3SelfLiftSampler:
    """🐳 WP H3 SelfLift 双采 — 渐进分辨率采样参数。"""

    @classmethod
    def INPUT_TYPES(cls):
        models = list_h3_latent_upscale_models()
        default_model = models[0] if models else ""
        return {
            "required": {
                "split_mode": (
                    list(SPLIT_MODES),
                    {
                        "default": "transition_step",
                        "tooltip": (
                            "transition_step = SelfLift 论文的 k（低清前缀步数，官方默认）。"
                            "highres_steps = 高清收尾步数（低清 = 总步数 - 该值）。"
                        ),
                    },
                ),
                "highres_steps": (
                    "INT",
                    {"default": DEFAULT_HIGHRES_STEPS, "min": 1, "max": 64,
                     "tooltip": "仅 split_mode=highres_steps。高清阶段步数，建议约为总步数的 25%。"},
                ),
                "transition_step": (
                    "INT",
                    {"default": DEFAULT_TRANSITION_STEP, "min": 1, "max": 200,
                     "tooltip": "仅 split_mode=transition_step。低清前缀步数 k。8 步 turbo 用 6。"},
                ),
                "lowres_scale": (
                    "FLOAT",
                    {"default": DEFAULT_LOWRES_SCALE, "min": 0.4, "max": 1.0, "step": 0.05,
                     "tooltip": "低清画布 = 编排画布 × 该倍率，再对齐 ×32。官方推荐 0.5，过低会牺牲构图质量。1.0 = 不渐进，走原来的一采。"},
                ),
                "sampler_mode": (
                    list(SAMPLER_MODES),
                    {
                        "default": "euler",
                        "tooltip": (
                            "默认 euler：SelfLift 两阶段都用 Euler（论文路径，s_churn=0）。"
                            "不改编排节点的采样器。follow_director = 跟编排节点，但必须也是 euler，否则报错。"
                        ),
                    },
                ),
                "upscale_model": (
                    models,
                    {
                        "default": default_model,
                        "tooltip": (
                            "H3 3D latent 放大权重（rho=0 时必选），目录："
                            "ComfyUI/models/latent_upscale_models/。"
                            "无权重时兜底 bilinear 直升；或用 rho>0 走像素锚。"
                        ),
                    },
                ),
                "rho": (
                    "FLOAT",
                    {"default": DEFAULT_RHO, "min": 0.0, "max": 1.0, "step": 0.05,
                     "tooltip": (
                         "论文像素锚混合。0 = 只用 3D lift（推荐，避免 VAE 往返）。"
                         ">0 时解码低清 x0、lanczos 放大像素再编码，按 w_min/w_max 混进 3D 结果。"
                     )},
                ),
                "w_min": (
                    "FLOAT",
                    {"default": DEFAULT_W_MIN, "min": 0.0, "max": 1.0, "step": 0.05,
                     "tooltip": "仅 rho>0。低频区域的像素锚权重。"},
                ),
                "w_max": (
                    "FLOAT",
                    {"default": DEFAULT_W_MAX, "min": 0.0, "max": 1.0, "step": 0.05,
                     "tooltip": "仅 rho>0。高频残差区域的像素锚权重。"},
                ),
                "latent_upsample": (
                    list(UPSAMPLE_MODES),
                    {"default": "bilinear", "tooltip": "降格 cond / 升采样过渡态 x 的插值。"},
                ),
            },
            "optional": {
                "model_hires": (
                    "MODEL",
                    {
                        "tooltip": (
                            "可选高清阶段 UNET。不接则低清/高清都用编排节点主模型。"
                            "适合低清挂 Turbo、高清换一套。"
                        ),
                    },
                ),
            },
        }

    RETURN_TYPES = ("WP_SELFLIFT",)
    RETURN_NAMES = ("selflift",)
    FUNCTION = "pack"
    CATEGORY = "🐳 WP_Node/📽️ 视频"

    def pack(
        self,
        split_mode="highres_steps",
        highres_steps=DEFAULT_HIGHRES_STEPS,
        transition_step=DEFAULT_TRANSITION_STEP,
        lowres_scale=DEFAULT_LOWRES_SCALE,
        sampler_mode="euler",
        upscale_model="",
        rho=DEFAULT_RHO,
        w_min=DEFAULT_W_MIN,
        w_max=DEFAULT_W_MAX,
        latent_upsample="bilinear",
        model_hires=None,
    ):
        return (
            pack_selflift(
                split_mode=split_mode,
                highres_steps=highres_steps,
                transition_step=transition_step,
                lowres_scale=lowres_scale,
                sampler_mode=sampler_mode,
                upscale_model=upscale_model,
                rho=rho,
                w_min=w_min,
                w_max=w_max,
                latent_upsample=latent_upsample,
                model_hires=model_hires,
            ),
        )


NODE_CLASS_MAPPINGS = {"WP_H3SelfLift": H3SelfLiftSampler}
NODE_DISPLAY_NAME_MAPPINGS = {"WP_H3SelfLift": "🐳 WP H3 SelfLift双采"}
