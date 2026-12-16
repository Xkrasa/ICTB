"""画布导出导入与存储清理。

- 导出：canvas.json + 引用的本地素材打包为 ZIP
- 导入：校验、重写素材引用为新的本地 URL、生成新画布 ID
- 清理：扫描全部数据记录引用的 /assets 路径，仅删除未被引用且超过保护期的孤儿文件
"""
from __future__ import annotations

import io
import json
import re
import time
import uuid
import zipfile
from pathlib import Path

from canvas_ops import CanvasOpError, normalize_document, validate_graph
from storage import safe_join, storage
from utils import atomic_write_json, read_json

ASSET_URL_RE = re.compile(r"/assets/[A-Za-z0-9_./-]+")
MAX_IMPORT_BYTES = 500 * 1024 * 1024
MAX_IMPORT_ENTRIES = 5000

DATA_DIRS = {
    "canvases": Path("canvases"),
    "templates": Path("templates"),
    "streamers": Path("streamers"),
    "materials": Path("materials"),
    "batches": Path("batches"),
}


def collect_asset_urls(obj) -> set[str]:
    urls: set[str] = set()
    if isinstance(obj, str):
        urls.update(ASSET_URL_RE.findall(obj))
    elif isinstance(obj, dict):
        for v in obj.values():
            urls.update(collect_asset_urls(v))
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            urls.update(collect_asset_urls(v))
    return urls


def rewrite_asset_urls(obj, mapping: dict[str, str]):
    if isinstance(obj, str):
        for old, new in mapping.items():
            if old in obj:
                obj = obj.replace(old, new)
        return obj
    if isinstance(obj, dict):
        return {k: rewrite_asset_urls(v, mapping) for k, v in obj.items()}
    if isinstance(obj, list):
        return [rewrite_asset_urls(v, mapping) for v in obj]
    return obj


def _canvas_path(canvas_id: str) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", canvas_id or ""):
        raise ValueError("非法画布 ID")
    return DATA_DIRS["canvases"] / f"{canvas_id}.json"


def export_canvas_zip(canvas_id: str) -> tuple[bytes, str]:
    """导出单个画布及其引用素材为 ZIP 字节，返回 (zip_bytes, filename)。"""
    path = _canvas_path(canvas_id)
    doc = read_json(path, default=None)
    if not isinstance(doc, dict):
        raise FileNotFoundError(f"canvas {canvas_id} not found")
    doc = normalize_document(doc)
    buf = io.BytesIO()
    included: set[str] = set()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        manifest = {
            "format": "ictb-canvas-export",
            "version": 1,
            "exported_at": time.time(),
            "canvas_id": canvas_id,
            "name": doc.get("name") or f"画布_{canvas_id}",
        }
        zf.writestr("manifest.json", _json_text(manifest))
        zf.writestr("canvas.json", _json_text(doc))
        for url in sorted(collect_asset_urls(doc)):
            if url in included or not storage.is_local(url):
                continue
            p = Path(storage.url_to_path(url))
            if not p.is_file():
                continue
            rel = url[len(storage.base_url) + 1:]
            zf.write(p, f"assets/{rel}")
            included.add(url)
    filename = f"{doc.get('name') or canvas_id}.zip".replace("/", "_")
    return buf.getvalue(), filename


def _json_text(data) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2)


async def import_canvas_zip(data: bytes, name: str = "") -> dict:
    """导入画布 ZIP：重写素材引用并另存为新画布。"""
    if not data or len(data) > MAX_IMPORT_BYTES:
        raise CanvasOpError("导入包为空或超过大小限制")
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as e:
        raise CanvasOpError("不是有效的 ZIP 文件") from e
    with zf:
        infos = zf.infolist()
        if len(infos) > MAX_IMPORT_ENTRIES:
            raise CanvasOpError("ZIP 条目过多")
        if sum(i.file_size for i in infos) > MAX_IMPORT_BYTES:
            raise CanvasOpError("解压后体积超过限制")
        names = set(zf.namelist())
        if "canvas.json" not in names:
            raise CanvasOpError("导入包缺少 canvas.json")
        try:
            raw_doc = json.loads(zf.read("canvas.json").decode("utf-8"))
        except Exception as e:  # noqa: BLE001
            raise CanvasOpError(f"canvas.json 解析失败: {e}") from e
        doc = normalize_document(raw_doc)
        validate_graph(doc["nodes"], doc["connections"])

        url_map: dict[str, str] = {}
        imported_assets = 0
        for info in infos:
            fname = info.filename
            if not fname.startswith("assets/") or fname.endswith("/"):
                continue
            rel = fname[len("assets/"):]
            if safe_join(".", rel) is None:
                continue
            blob = zf.read(fname)
            leaf = rel.rsplit("/", 1)[-1]
            ext = leaf.rsplit(".", 1)[-1] if "." in leaf else "bin"
            new_url = await storage.save(blob, ext)
            url_map[f"{storage.base_url}/{rel}"] = new_url
            imported_assets += 1

    doc = rewrite_asset_urls(doc, url_map)
    new_id = uuid.uuid4().hex[:8]
    now = time.time()
    base_name = (name or doc.get("name") or "导入画布").strip() or "导入画布"
    if not name:
        base_name = f"{base_name} 导入"
    doc["id"] = new_id
    doc["name"] = base_name
    doc["schemaVersion"] = 2
    doc["created_at"] = now
    doc["updated_at"] = now
    doc["saved_at"] = now
    atomic_write_json(DATA_DIRS["canvases"] / f"{new_id}.json", doc)
    return {
        "id": new_id,
        "name": base_name,
        "nodes": len(doc["nodes"]),
        "connections": len(doc["connections"]),
        "assets_imported": imported_assets,
    }


def collect_referenced_assets() -> set[str]:
    """扫描所有业务记录（JSON 文件 + SQLite 任务记录）中引用的 /assets 路径。"""
    urls: set[str] = set()
    for directory in DATA_DIRS.values():
        if not directory.is_dir():
            continue
        for path in directory.glob("*.json"):
            try:
                text = path.read_text(encoding="utf-8")
            except OSError:
                continue
            urls.update(ASSET_URL_RE.findall(text))
    db_path = Path("runtime/tasks.db")
    if db_path.is_file():
        try:
            import sqlite3
            conn = sqlite3.connect(str(db_path))
            try:
                rows = conn.execute("SELECT data FROM task_records").fetchall()
                for (data_json,) in rows:
                    if isinstance(data_json, str):
                        urls.update(ASSET_URL_RE.findall(data_json))
            finally:
                conn.close()
        except Exception:  # noqa: BLE001 - 扫描失败时宁可少删
            pass
    return urls


def cleanup_orphans(dry_run: bool = True, min_age_hours: float = 1.0) -> dict:
    referenced = collect_referenced_assets()
    now = time.time()
    min_age = max(0.0, float(min_age_hours)) * 3600
    files = storage.iter_asset_files()
    candidates = []
    orphan_bytes = 0
    for url, path, size, mtime in files:
        if url in referenced:
            continue
        if now - mtime < min_age:
            continue
        orphan_bytes += size
        candidates.append((url, path, size, mtime))
    deleted = []
    if not dry_run:
        for url, _path, _size, _mtime in candidates:
            if storage.delete_url(url):
                deleted.append(url)
    return {
        "dry_run": dry_run,
        "scanned_files": len(files),
        "referenced": len(referenced),
        "orphan_count": len(candidates),
        "orphan_bytes": orphan_bytes,
        "deleted_count": len(deleted),
        "orphans": [
            {"url": url, "bytes": size, "mtime": mtime}
            for url, _path, size, mtime in candidates[:200]
        ],
    }


def workspace_stats() -> dict:
    records = {}
    for name, directory in DATA_DIRS.items():
        files = list(directory.glob("*.json")) if directory.is_dir() else []
        records[name] = {
            "files": len(files),
            "bytes": sum(f.stat().st_size for f in files if f.exists()),
        }
    runtime = {}
    runtime_dir = Path("runtime")
    if runtime_dir.is_dir():
        for p in runtime_dir.glob("*"):
            if p.is_file():
                runtime[p.name] = p.stat().st_size
    return {
        "assets": storage.stats(),
        "records": records,
        "runtime": runtime,
        "referenced_assets": len(collect_referenced_assets()),
    }
