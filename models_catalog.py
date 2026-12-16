"""模型目录（单一事实来源）。

后端执行器、参数校验、前端模型下拉和参数面板统一从此读取，
避免模型选项散落在 canvas.js / executors / clients 多处。
"""
from __future__ import annotations

import copy

# ───────────────────────── 图片模型 ─────────────────────────
# 字段保持与前端参数面板对齐：label / cost / sizes / resolutions / aspectRatios / qualities / mjVersions ...
IMAGE_MODELS: dict[str, dict] = {
    "gpt-image-2": {
        "id": "gpt-image-2",
        "kind": "image",
        "provider": "openai",
        "label": "GPT-image 2.0",
        "sizes": ["auto", "1024x1024", "1536x1024", "1024x1536"],
        "defaultSize": "1024x1024",
        "cost": "≈0.03元",
        "description": "OpenAI 兼容同步渠道，支持文生图 / 图生图 / 局部重绘",
    },
    "rh_gpt_image_i2i": {
        "id": "rh_gpt_image_i2i",
        "kind": "image",
        "provider": "runninghub",
        "label": "RH gpt低价",
        "resolutions": ["1k", "2k", "4k"],
        "defaultRes": "1k",
        "aspectRatios": ["9:16", "16:9", "1:1", "4:3", "3:4", "3:2", "2:3", "5:4", "4:5", "21:9"],
        "defaultAspect": "9:16",
        "cost": "RH 低价版",
        "description": "RunningHub 工作流图生图/文生图（低价）",
    },
    "nano_banana_pro": {
        "id": "nano_banana_pro",
        "kind": "image",
        "provider": "runninghub",
        "label": "Nano Banana Pro",
        "resolutions": ["1k", "2k", "4k"],
        "defaultRes": "1k",
        "aspectRatios": ["9:16", "16:9", "1:1", "4:3", "3:4", "4:5"],
        "defaultAspect": "9:16",
        "cost": "Nano Banana Pro",
        "description": "RunningHub 工作流 Nano Banana Pro",
    },
    "nano_banana_2": {
        "id": "nano_banana_2",
        "kind": "image",
        "provider": "runninghub",
        "label": "Nano Banana 2.0",
        "resolutions": ["1k", "2k", "4k"],
        "defaultRes": "1k",
        "aspectRatios": ["9:16", "16:9", "1:1", "4:3", "3:4", "4:5"],
        "defaultAspect": "9:16",
        "cost": "Nano Banana 2.0",
        "description": "RunningHub 工作流 Nano Banana 2.0（最多 4 张参考图）",
    },
    "rh_gpt_image_official": {
        "id": "rh_gpt_image_official",
        "kind": "image",
        "provider": "runninghub",
        "label": "RH gpt稳定版",
        "resolutions": ["1k", "2k", "4k"],
        "defaultRes": "2k",
        "aspectRatios": ["1:1", "1:2", "2:1", "1:3", "3:1", "2:3", "3:2", "3:4", "4:3", "4:5", "5:4", "9:16", "21:9", "9:21", "16:9"],
        "defaultAspect": "9:16",
        "qualities": ["low", "medium", "high"],
        "defaultQuality": "medium",
        "cost": "RH 稳定版",
        "description": "RunningHub 原生 API 稳定版",
    },
    "flux_klein_9b": {
        "id": "flux_klein_9b",
        "kind": "image",
        "provider": "runninghub",
        "label": "FLUX Klein 9B",
        "aspectRatios": ["1:1", "3:4", "4:3", "9:16", "16:9", "2:3", "3:2", "auto"],
        "defaultAspect": "1:1",
        "cost": "FLUX.2 Klein 9B 编辑",
        "description": "RunningHub 原生 API 单图编辑",
    },
    "seedream_v4": {
        "id": "seedream_v4",
        "kind": "image",
        "provider": "runninghub",
        "label": "Seedream V4",
        "resolutions": ["1k", "2k", "4k"],
        "defaultRes": "2k",
        "cost": "Seedream V4 图生图",
        "description": "RunningHub Seedream V4 图生图",
    },
    "seedream_v5_lite": {
        "id": "seedream_v5_lite",
        "kind": "image",
        "provider": "runninghub",
        "label": "Seedream V5 Lite",
        "resolutions": ["2k", "3k"],
        "defaultRes": "2k",
        "cost": "Seedream V5 Lite 图生图",
        "description": "RunningHub Seedream V5 Lite 图生图",
    },
    "midjourney_v7": {
        "id": "midjourney_v7",
        "kind": "image",
        "provider": "runninghub",
        "label": "Midjourney V7",
        "aspectRatios": ["auto", "1:1", "16:9", "16:10", "4:3", "3:2", "9:16", "10:16", "3:4", "2:3"],
        "defaultAspect": "3:4",
        "mjVersions": ["Midjourney V7", "Midjourney V6.1", "Midjourney V6", "Midjourney V5.2", "Midjourney V5.1", "Niji V5", "Niji V6"],
        "defaultMjVersion": "Midjourney V7",
        "cost": "MJ V7 文生图",
        "description": "RunningHub 工作流 Midjourney 文生图",
    },
    "flux2": {
        "id": "flux2",
        "kind": "image",
        "provider": "runninghub",
        "label": "FLUX2 图生图",
        "aspectRatios": ["1:1", "9:16", "16:9", "4:3", "3:4", "3:2", "2:3"],
        "defaultAspect": "9:16",
        "cost": "FLUX2 图生图",
        "description": "RunningHub 工作流 FLUX2 图生图",
    },
    "krea2": {
        "id": "krea2",
        "kind": "image",
        "provider": "runninghub",
        "label": "Krea2 满血版",
        "aspectRatios": [
            "1:1 (Square)",
            "2:3 (Portrait Photo)",
            "3:2 (Photo)",
            "3:4 (Portrait Standard)",
            "4:3 (Standard)",
            "9:16 (Portrait Widescreen)",
            "16:9 (Widescreen)",
            "21:9 (Ultrawide)",
        ],
        "defaultAspect": "9:16 (Portrait Widescreen)",
        "cost": "Krea2 文生图",
        "description": "RunningHub 工作流 Krea2 文生图",
    },
}

# 仅能走 RunningHub 异步任务、可在重启后续跑的图片模型
RH_ASYNC_IMAGE_MODELS = {
    "rh_gpt_image_i2i",
    "nano_banana_pro",
    "nano_banana_2",
    "rh_gpt_image_official",
    "flux_klein_9b",
    "seedream_v4",
    "seedream_v5_lite",
    "midjourney_v7",
    "flux2",
    "krea2",
}

# ───────────────────────── 视频渠道 ─────────────────────────

VIDEO_CHANNELS: dict[str, dict] = {
    "official": {
        "id": "official",
        "label": "官方稳定版",
        "provider": "runninghub",
        "durations": ["4", "8", "12"],
        "defaultDuration": "8",
        "resolutions": ["480p", "720p", "1080p", "2k", "4k"],
        "defaultResolution": "480p",
        "aspectRatios": ["9:16", "16:9", "1:1", "3:4", "4:3", "21:9"],
        "defaultAspectRatio": "9:16",
        "hasLastFrame": False,
        "referenceVideo": False,
    },
    "low_cost": {
        "id": "low_cost",
        "label": "低价版",
        "provider": "runninghub",
        "durations": ["10", "15"],
        "defaultDuration": "10",
        "resolutions": ["480p", "720p", "1080p", "2k", "4k"],
        "defaultResolution": "480p",
        "aspectRatios": ["9:16", "16:9", "1:1", "3:4", "4:3", "21:9"],
        "defaultAspectRatio": "9:16",
        "hasLastFrame": False,
        "referenceVideo": False,
    },
    "first_last_frame": {
        "id": "first_last_frame",
        "label": "首尾帧",
        "provider": "runninghub",
        "durations": ["4", "5", "6", "7", "8", "9", "10", "11", "12", "13", "14", "15"],
        "defaultDuration": "8",
        "resolutions": ["480p", "720p", "1080p", "2k", "4k"],
        "defaultResolution": "480p",
        "aspectRatios": ["9:16", "16:9", "1:1", "3:4", "4:3", "21:9"],
        "defaultAspectRatio": "9:16",
        "hasLastFrame": True,
        "referenceVideo": False,
    },
    "seedance_2.0": {
        "id": "seedance_2.0",
        "label": "Seedance 2.0 多模态",
        "provider": "runninghub",
        "durations": ["-1", "4", "5", "6", "7", "8", "9", "10", "11", "12", "13", "14", "15"],
        "defaultDuration": "8",
        "resolutions": ["480p", "720p", "native1080p", "native4k", "1080p", "2k", "4k"],
        "defaultResolution": "720p",
        "aspectRatios": ["adaptive", "16:9", "4:3", "1:1", "3:4", "9:16", "21:9"],
        "defaultAspectRatio": "adaptive",
        "hasLastFrame": False,
        "referenceVideo": True,
    },
    "seedance_2.0_fast": {
        "id": "seedance_2.0_fast",
        "label": "Seedance 2.0 多模态快速版",
        "provider": "runninghub",
        "durations": ["-1", "4", "5", "6", "7", "8", "9", "10", "11", "12", "13", "14", "15"],
        "defaultDuration": "8",
        "resolutions": ["480p", "720p", "native1080p", "native4k", "1080p", "2k", "4k"],
        "defaultResolution": "720p",
        "aspectRatios": ["adaptive", "16:9", "4:3", "1:1", "3:4", "9:16", "21:9"],
        "defaultAspectRatio": "adaptive",
        "hasLastFrame": False,
        "referenceVideo": True,
    },
    "seedance_2.0_mini": {
        "id": "seedance_2.0_mini",
        "label": "Seedance 2.0 Mini",
        "provider": "runninghub",
        "durations": ["-1", "4", "5", "6", "7", "8", "9", "10", "11", "12", "13", "14", "15"],
        "defaultDuration": "8",
        "resolutions": ["480p", "720p", "1080p", "2k", "4k"],
        "defaultResolution": "480p",
        "aspectRatios": ["adaptive", "16:9", "4:3", "1:1", "3:4", "9:16", "21:9"],
        "defaultAspectRatio": "adaptive",
        "hasLastFrame": True,
        "referenceVideo": False,
    },
}

DEFAULT_GENERATION_PREFS = {
    "image_model": "gpt-image-2",
    "image_resolution": "1024x1024",
    "image_aspect_ratio": "9:16",
    "video_channel": "official",
    "video_duration": "8",
    "video_resolution": "480p",
    "video_aspect_ratio": "9:16",
    "candidates_per_streamer": 3,
}


def list_models() -> dict:
    """返回给前端的完整模型目录（深拷贝避免调用方修改）。"""
    return {
        "image": copy.deepcopy(IMAGE_MODELS),
        "video": copy.deepcopy(VIDEO_CHANNELS),
        "defaults": dict(DEFAULT_GENERATION_PREFS),
    }


def is_rh_async_image_model(model: str) -> bool:
    return model in RH_ASYNC_IMAGE_MODELS


def resume_channel(node_type: str, data: dict) -> str:
    """节点用于重启续跑的渠道/模型标识。"""
    if node_type == "seedance_video":
        return str(data.get("channel") or "official")
    if node_type == "gpt_image":
        return str(data.get("model") or "")
    if node_type == "remove_bg":
        return "remove_bg"
    return ""
