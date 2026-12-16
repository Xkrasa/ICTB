"""生成偏好设置（runtime/settings.json 持久化）。"""
from __future__ import annotations

import copy
from pathlib import Path

import models_catalog
from utils import atomic_write_json, ensure_dir, read_json

SETTINGS_PATH = Path("runtime/settings.json")
ensure_dir(SETTINGS_PATH.parent)

ALLOWED_KEYS = set(models_catalog.DEFAULT_GENERATION_PREFS.keys())


class SettingsError(ValueError):
    pass


def _validate(key: str, value) -> object:
    if key == "image_model":
        if value not in models_catalog.IMAGE_MODELS:
            raise SettingsError(f"未知图片模型: {value}")
        return value
    if key == "video_channel":
        if value not in models_catalog.VIDEO_CHANNELS:
            raise SettingsError(f"未知视频渠道: {value}")
        return value
    if key == "candidates_per_streamer":
        if not isinstance(value, int) or isinstance(value, bool) or not (1 <= value <= 10):
            raise SettingsError("candidates_per_streamer 需为 1-10 的整数")
        return value
    if not isinstance(value, str) or not value.strip() or len(value) > 64:
        raise SettingsError(f"{key} 需为非空字符串")
    return value.strip()


def get_settings() -> dict:
    defaults = copy.deepcopy(models_catalog.DEFAULT_GENERATION_PREFS)
    stored = read_json(SETTINGS_PATH, default=None)
    if isinstance(stored, dict):
        for k in ALLOWED_KEYS:
            if k in stored:
                try:
                    defaults[k] = _validate(k, stored[k])
                except SettingsError:
                    pass
    return defaults


def update_settings(patch: dict) -> dict:
    if not isinstance(patch, dict):
        raise SettingsError("请求体必须是对象")
    current = get_settings()
    unknown = set(patch) - ALLOWED_KEYS
    if unknown:
        raise SettingsError(f"未知配置项: {sorted(unknown)[0]}")
    for key, value in patch.items():
        current[key] = _validate(key, value)
    atomic_write_json(SETTINGS_PATH, current)
    return current
