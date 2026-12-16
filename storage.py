"""存储抽象层。

LocalAdapter：本地磁盘 + FastAPI StaticFiles 对外提供 URL。
约定：文件按 assets/{yyyy}/{mm}/{uuid}.{ext} 存放，URL 始终用 /assets/... 正斜杠形式。
后续可新增 NASAdapter / TOSAdapter 实现同一接口，业务层无感替换。
"""
from __future__ import annotations

import asyncio
import os
import uuid
from datetime import datetime
from pathlib import Path
from typing import Protocol

from clients.http_client import get_client
from utils import atomic_write_bytes


class StorageBackend(Protocol):
    async def save(self, data: bytes, ext: str) -> str:
        """保存数据，返回可访问 URL"""
        ...

    def url_to_path(self, url: str) -> str:
        """将 URL（如 /assets/2026/06/abc.png）转回本地文件路径。"""
        ...

    async def download(self, url: str) -> bytes:
        """拉取远程 URL 内容本地化（用于 seedance 视频 24h 过期前下载保存）"""
        ...


class LocalAdapter:
    """本地磁盘存储，通过 /assets 静态挂载对外提供 URL"""

    def __init__(self, root: str = "assets", base_url: str = "/assets") -> None:
        self.root = root
        self.base_url = base_url

    async def save(self, data: bytes, ext: str) -> str:
        now = datetime.now()
        year = str(now.year)
        month = f"{now.month:02d}"
        filename = f"{uuid.uuid4().hex}.{ext.lstrip('.')}"
        rel_dir = os.path.join(year, month)
        abs_dir = os.path.join(self.root, rel_dir)
        file_path = os.path.join(abs_dir, filename)
        await asyncio.to_thread(atomic_write_bytes, file_path, data)
        # URL 始终用正斜杠，与平台无关
        return f"{self.base_url}/{year}/{month}/{filename}"

    async def download(self, url: str) -> bytes:
        # 本地资源（/assets/...）直接读盘，不走 HTTP
        if url.startswith(self.base_url):
            rel = url[len(self.base_url):].lstrip("/")
            local_path = safe_join(self.root, rel)
            if local_path is None:
                raise ValueError(f"非法资源路径: {url}")
            return await asyncio.to_thread(self._read, str(local_path))
        # 远程 URL（如 seedance 视频链接 24h 过期前下载）
        # 复用全局共享 client；timeout=120 防大视频误超时
        client = get_client()
        resp = await client.get(url, timeout=120)
        resp.raise_for_status()
        return resp.content

    def url_to_path(self, url: str) -> str:
        """将本地 /assets URL 转为磁盘路径；非本地 URL 原样返回。"""
        if isinstance(url, str) and url.startswith(self.base_url + "/"):
            rel = url[len(self.base_url):].lstrip("/")
            p = safe_join(self.root, rel)
            return str(p) if p is not None else url
        return url

    def is_local(self, url: str) -> bool:
        return isinstance(url, str) and url.startswith(self.base_url + "/")

    def exists(self, url: str) -> bool:
        if not self.is_local(url):
            return False
        path = Path(self.url_to_path(url))
        return path.is_file()

    def size_of(self, url: str) -> int:
        if not self.is_local(url):
            return 0
        try:
            return Path(self.url_to_path(url)).stat().st_size
        except OSError:
            return 0

    def iter_asset_files(self) -> list[tuple[str, Path, int, float]]:
        """遍历 assets 目录：返回 [(url, path, size, mtime), ...]"""
        result = []
        root = Path(self.root)
        if not root.is_dir():
            return result
        for path in root.rglob("*"):
            if not path.is_file():
                continue
            rel = path.relative_to(root).as_posix()
            # 忽略非业务临时文件
            if path.name.startswith("."):
                continue
            url = f"{self.base_url}/{rel}"
            try:
                st = path.stat()
            except OSError:
                continue
            result.append((url, path, st.st_size, st.st_mtime))
        return result

    def stats(self) -> dict:
        files = self.iter_asset_files()
        by_month: dict[str, dict] = {}
        total_bytes = 0
        for _url, _path, size, _mtime in files:
            total_bytes += size
        for url, _path, size, _mtime in files:
            parts = url[len(self.base_url) + 1:].split("/")
            key = "/".join(parts[:2]) if len(parts) >= 3 else "other"
            bucket = by_month.setdefault(key, {"files": 0, "bytes": 0})
            bucket["files"] += 1
            bucket["bytes"] += size
        return {
            "root": self.root,
            "files": len(files),
            "bytes": total_bytes,
            "by_month": dict(sorted(by_month.items())),
        }

    def delete_url(self, url: str) -> bool:
        """删除本地资源文件（仅允许 /assets 下路径）。"""
        if not self.is_local(url):
            return False
        path = Path(self.url_to_path(url))
        root = Path(self.root).resolve()
        try:
            resolved = path.resolve()
            if root not in resolved.parents:
                return False
            resolved.unlink(missing_ok=True)
            return True
        except OSError:
            return False

    @staticmethod
    def _read(local_path: str) -> bytes:
        with open(local_path, "rb") as f:
            return f.read()


def safe_join(root: str, rel: str) -> Path | None:
    """拼接待检查的相对路径，拒绝越出 root 的路径穿越。"""
    if not rel or rel.startswith("/") or "\\" in rel:
        return None
    base = Path(root).resolve()
    target = (base / rel).resolve()
    if base != target and base not in target.parents:
        return None
    return target


# 模块级单例
storage = LocalAdapter()
