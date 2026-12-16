"""图片缩略图生成与磁盘缓存。

仅允许本地 /assets/ 图片，按 (url, size) 缓存为 WebP，避免列表/候选网格加载原图。
"""
from __future__ import annotations

import hashlib
import io
from pathlib import Path

from PIL import Image, ImageOps

from storage import storage
from utils import atomic_write_bytes, ensure_dir

THUMB_DIR = Path("runtime/thumbs")
ensure_dir(THUMB_DIR)
ALLOWED_SIZES = (128, 256, 320, 512, 1024)


def normalize_size(size: int) -> int:
    size = int(size)
    if size < 32 or size > 2048:
        raise ValueError("size 超出范围 32-2048")
    return min(ALLOWED_SIZES + (size,), key=lambda s: abs(s - size))


def _cache_path(url: str, size: int) -> Path:
    digest = hashlib.sha1(f"{url}|{size}".encode("utf-8")).hexdigest()
    return THUMB_DIR / f"{digest}.webp"


def get_thumbnail(url: str, size: int = 320) -> Path:
    """返回缩略图缓存文件路径；必要时同步生成（CPU 轻量，调用方用线程池）。"""
    if not storage.is_local(url):
        raise ValueError("仅支持本地 /assets/ 资源")
    size = normalize_size(size)
    src = Path(storage.url_to_path(url))
    if not src.is_file():
        raise FileNotFoundError(url)
    cache = _cache_path(url, size)
    if cache.is_file() and cache.stat().st_mtime >= src.stat().st_mtime:
        return cache
    try:
        with Image.open(src) as img:
            img = ImageOps.exif_transpose(img)
            if img.mode not in ("RGB", "RGBA"):
                img = img.convert("RGBA" if "A" in img.getbands() else "RGB")
            img.thumbnail((size, size), Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            img.save(buf, format="WEBP", quality=82, method=4)
            data = buf.getvalue()
    except Exception as e:  # noqa: BLE001
        raise ValueError(f"无法生成缩略图: {e}") from e
    atomic_write_bytes(cache, data)
    return cache


def clear_cache() -> int:
    count = 0
    for p in THUMB_DIR.glob("*.webp"):
        try:
            p.unlink()
            count += 1
        except OSError:
            pass
    return count
