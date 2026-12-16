"""FastAPI 入口：路由 + 长轮询 + 静态文件挂载 + 同源服务前端（免 CORS）。"""
import asyncio
import hashlib
import json
import logging
import os
import sys
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

import archive_service
import canvas_ops
import config
import models_catalog
import orchestrator
import settings_service
import thumbnail
from clients.http_client import close_http_client
from idempotency import idempotency
from prompt_service import prompt_service
from utils import atomic_write_json, ensure_dir, read_json, setup_logging

setup_logging(config.LOG_LEVEL)
logger = logging.getLogger("main")

_start_time = time.time()
BASE_DIR = Path(__file__).resolve().parent  # 应用代码/静态资源目录（与数据目录解耦）

ensure_dir("assets")
CANVAS_DIR = Path("canvases")
ensure_dir(CANVAS_DIR)
STREAMER_DIR = Path("streamers")
ensure_dir(STREAMER_DIR)
TEMPLATE_DIR = Path("templates")
ensure_dir(TEMPLATE_DIR)
MATERIAL_DIR = Path("materials")
ensure_dir(MATERIAL_DIR)
from storage import storage


@asynccontextmanager
async def lifespan(app: FastAPI):
    """应用生命周期：启动时恢复/收尾未完成任务，关闭时释放共享连接。"""
    resume_tasks = await orchestrator.resume_interrupted_nodes()
    if resume_tasks:
        asyncio.create_task(_gather_resume_tasks(resume_tasks))
    # 后台预热提示词来源缓存（不阻塞启动；失败仅记日志）
    if config.PROMPT_PREFETCH:
        asyncio.create_task(prompt_service.prefetch_stale())
    yield
    await close_http_client()
    orchestrator.registry.close()
    idempotency.close()


async def _gather_resume_tasks(tasks: list) -> None:
    """后台 gather 恢复任务，忽略异常（单个任务失败不应影响其它）。"""
    await asyncio.gather(*tasks, return_exceptions=True)


app = FastAPI(title=f"{config.APP_NAME} — {config.APP_VERSION}", lifespan=lifespan)


# ───────────────────────── API Key 访问控制 ─────────────────────────

@app.middleware("http")
async def api_key_auth(request: Request, call_next):
    """非空 API_KEY 时，所有 /api/* 路由需携带 X-API-Key Header 或 api_key Query。"""
    if config.API_KEY and request.url.path.startswith("/api/"):
        key = request.headers.get("X-API-Key") or request.query_params.get("api_key", "")
        if key != config.API_KEY:
            return JSONResponse(status_code=401, content={"detail": "Invalid or missing API key"})
    return await call_next(request)


@app.middleware("http")
async def request_logging(request: Request, call_next):
    """轻量访问日志：记录方法、路径、状态码与耗时（静态资源除外）。"""
    path = request.url.path
    if path.startswith("/api/"):
        started = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            logger.exception("request failed %s %s", request.method, path)
            raise
        duration_ms = (time.perf_counter() - started) * 1000
        if duration_ms >= 50 or response.status_code >= 400:
            logger.info("%s %s -> %s (%.0fms)", request.method, path,
                        response.status_code, duration_ms)
        return response
    return await call_next(request)


class NoCacheStaticFiles(StaticFiles):
    """静态文件加 no-cache header，避免浏览器缓存旧 JS/CSS（开发期频繁更新）。"""
    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
        return response


app.mount("/static", NoCacheStaticFiles(directory=str(BASE_DIR / "static")), name="static")
app.mount("/assets", StaticFiles(directory="assets"), name="assets")


# ───────────────────────── Pydantic 模型 ─────────────────────────

class MockRunRequest(BaseModel):
    workflow_id: str


class CharacterRunRequest(BaseModel):
    workflow_id: str
    reference_image_url: str
    hair: str
    makeup: str
    clothing: str


class AssetUploadResponse(BaseModel):
    url: str


class TaskAssets(BaseModel):
    character_png: str | None = None
    poster_png: str | None = None
    video_mp4: str | None = None


class TaskStatusResponse(BaseModel):
    status: str
    stage: str
    progress: int
    assets: TaskAssets
    error: str | None = None


# Phase 2 画布模型
class NodeData(BaseModel):
    id: str
    type: str
    x: float = 0
    y: float = 0
    data: dict = {}


class ConnectionData(BaseModel):
    id: str
    from_node: str
    to: str
    from_field: str | None = None
    to_field: str | None = None

    model_config = {"populate_by_name": True}

    def __init__(self, **data):
        if "from" in data:
            data["from_node"] = data.pop("from")
        if "fromField" in data:
            data["from_field"] = data.pop("fromField")
        if "toField" in data:
            data["to_field"] = data.pop("toField")
        super().__init__(**data)


class CanvasRunRequest(BaseModel):
    canvas_id: str = ""          # 画布定义 ID（前端传入，固定不变；空则自动生成）
    nodes: list[NodeData]
    connections: list[ConnectionData]
    run_node_ids: list[str] = [] # 本次要运行的节点 ID（空=运行全部）
    approval_mode: bool = False  # 是否开启批准模式


# ───────────────────────── 幂等提交辅助 ─────────────────────────

def _idempotency_key(request: Request) -> str:
    return (request.headers.get("Idempotency-Key")
            or request.headers.get("X-Idempotency-Key") or "").strip()


def _request_fingerprint(req: BaseModel) -> str:
    try:
        raw = req.model_dump_json()
    except Exception:  # noqa: BLE001
        raw = json.dumps(req.dict(), ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _idem_get(scope: str, key: str, fp: str):
    if not key:
        return None
    cached = idempotency.get(scope, key)
    if cached is None:
        return None
    if cached.get("fp") != fp:
        raise HTTPException(status_code=409, detail="Idempotency-Key 已用于不同请求")
    return cached.get("response")


def _idem_set(scope: str, key: str, fp: str, response: dict) -> None:
    if key:
        idempotency.set(scope, key, {"fp": fp, "response": response})


# ───────────────────────── 路由 ─────────────────────────

@app.get("/")
async def index():
    """同源服务前端单文件，免 CORS"""
    return FileResponse(BASE_DIR / "index.html")


@app.get("/health")
async def health():
    return {
        "status": "ok",
        "version": config.APP_VERSION,
        "uptime": round(time.time() - _start_time, 1),
    }


@app.get("/api/system/info")
async def system_info():
    """系统信息：版本、能力计数、模型目录概览。"""
    return {
        "name": config.APP_NAME,
        "version": config.APP_VERSION,
        "product": "web+desktop",
        "models": {
            "image": len(models_catalog.IMAGE_MODELS),
            "video": len(models_catalog.VIDEO_CHANNELS),
        },
        "settings": settings_service.get_settings(),
        "uptime": round(time.time() - _start_time, 1),
    }


@app.get("/api/settings")
async def settings_get():
    """生成偏好设置。"""
    return settings_service.get_settings()


@app.put("/api/settings")
@app.post("/api/settings")
async def settings_put(req: dict):
    """更新生成偏好设置（部分字段）。"""
    try:
        return settings_service.update_settings(req)
    except settings_service.SettingsError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/thumbnail")
async def get_thumbnail_route(url: str, size: int = 320):
    """图片缩略图（本地 /assets/ 资源，WebP 缓存）。"""
    try:
        path = await asyncio.to_thread(thumbnail.get_thumbnail, url, size)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="资源不存在")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return FileResponse(path, media_type="image/webp",
                        headers={"Cache-Control": "public, max-age=86400"})


@app.get("/api/system/mcp-config")
async def system_mcp_config(request: Request):
    """生成可直接粘贴到 Claude Code / Codex 的 MCP stdio 配置。"""
    script = str(Path(__file__).resolve().with_name("mcp_server.py"))
    host_header = request.headers.get("host", "")
    port = host_header.rsplit(":", 1)[-1] if ":" in host_header else str(config.PORT)
    env = {"ICTB_API_URL": f"http://127.0.0.1:{port}"}
    if config.API_KEY:
        env["ICTB_API_KEY"] = config.API_KEY
    cfg = {
        "mcpServers": {
            "ictb-canvas": {
                "command": sys.executable,
                "args": [script],
                "env": env,
            }
        }
    }
    return {"config": cfg, "script": script}


@app.get("/api/models")
async def models_list():
    """模型目录（图片模型 + 视频渠道 + 默认生成偏好），前端参数面板唯一来源。"""
    return models_catalog.list_models()


# ---- Phase 1 兼容路由 ----

@app.post("/api/stages/mock/run")
async def mock_run(req: MockRunRequest):
    task_id = orchestrator.create_task(req.workflow_id, "mock", {})
    return {"task_id": task_id}


@app.post("/api/stages/character/run")
async def character_run(req: CharacterRunRequest):
    task_id = orchestrator.create_task(
        req.workflow_id,
        "character",
        {
            "reference_image_url": req.reference_image_url,
            "hair": req.hair,
            "makeup": req.makeup,
            "clothing": req.clothing,
        },
    )
    return {"task_id": task_id}


@app.get("/api/tasks/{task_id}")
async def get_task(task_id: str):
    rec = orchestrator.registry.get(task_id)
    if rec is None:
        raise HTTPException(status_code=404, detail="task not found")
    return TaskStatusResponse(
        status=rec["status"],
        stage=rec["stage"],
        progress=rec["progress"],
        assets=TaskAssets(**rec["assets"]),
        error=rec["error"],
    )


@app.post("/api/assets/upload")
async def upload_asset(file: UploadFile = File(...)):
    data = await file.read()
    if len(data) > 20 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="文件超过 20MB 限制")
    allowed_types = {"image/png", "image/jpeg", "image/webp", "image/gif", "video/mp4"}
    if file.content_type not in allowed_types:
        raise HTTPException(status_code=400, detail="不支持的文件类型")
    ext = (file.filename or "bin").rsplit(".", 1)[-1].lower() or "bin"
    url = await storage.save(data, ext)
    return AssetUploadResponse(url=url)


# ───────────────────────── 素材库 ─────────────────────────

VALID_CATEGORIES = {"real", "virtual", "group"}
VALID_SUBCATEGORIES = {"streamer", "hair", "clothing", "background"}


class MaterialCreateRequest(BaseModel):
    url: str
    category: str
    subcategory: str = ""
    name: str = ""


@app.get("/api/materials")
async def material_list(category: str = "", subcategory: str = ""):
    """列出素材，可按 category/subcategory 过滤"""
    items = []
    for f in sorted(MATERIAL_DIR.glob("mat_*.json"), key=lambda x: x.stat().st_mtime, reverse=True):
        try:
            m = json.loads(f.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, KeyError):
            continue
        if category and m.get("category") != category:
            continue
        if subcategory and m.get("subcategory") != subcategory:
            continue
        items.append(m)
    return {"materials": items}


@app.post("/api/materials")
async def material_create(req: MaterialCreateRequest):
    """新建素材记录（url 来自 /api/assets/upload）"""
    if req.category not in VALID_CATEGORIES:
        raise HTTPException(status_code=400, detail=f"无效分类，可选: {VALID_CATEGORIES}")
    if req.subcategory and req.subcategory not in VALID_SUBCATEGORIES:
        raise HTTPException(status_code=400, detail=f"无效子分类，可选: {VALID_SUBCATEGORIES}")
    mid = "mat_" + uuid.uuid4().hex[:10]
    data = {
        "id": mid,
        "url": req.url,
        "category": req.category,
        "subcategory": req.subcategory if req.category == "group" else "",
        "name": req.name or f"素材-{mid[-4:]}",
        "created_at": time.time(),
    }
    (MATERIAL_DIR / f"{mid}.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return data


@app.delete("/api/materials/{mid}")
async def material_delete(mid: str):
    f = MATERIAL_DIR / f"{mid}.json"
    if f.exists():
        f.unlink()
    return {"ok": True}


# ---- Phase 2 画布路由 ----

@app.post("/api/canvas/run")
async def canvas_run(req: CanvasRunRequest, request: Request):
    """执行画布：接收节点和连线，启动 DAG 级联执行。
    canvas_id 为画布定义 ID（固定不变），未传则自动生成（兼容不保存直接运行）。
    run_node_ids 指定本次只运行的节点子集，其余节点保留历史产物。
    支持 Idempotency-Key 请求头：同 key 同请求返回首次结果，防止重复提交扣费。
    """
    idem_key = _idempotency_key(request)
    fp = _request_fingerprint(req)
    cached = _idem_get("canvas_run", idem_key, fp)
    if cached is not None:
        return cached

    canvas_id = req.canvas_id or uuid.uuid4().hex[:8]
    nodes = [n.model_dump() for n in req.nodes]
    conns = [
        {
            "id": c.id,
            "from": c.from_node,
            "to": c.to,
            "fromField": c.from_field,
            "toField": c.to_field,
        }
        for c in req.connections
    ]
    run_node_ids = req.run_node_ids or None
    node_statuses = orchestrator.execute_canvas(
        canvas_id, nodes, conns,
        run_node_ids=run_node_ids,
        approval_mode=req.approval_mode,
    )
    result = {"canvas_id": canvas_id, "node_statuses": node_statuses}
    _idem_set("canvas_run", idem_key, fp, result)
    return result


@app.get("/api/canvas/{canvas_id}/nodes")
async def get_canvas_nodes(canvas_id: str):
    """批量查询画布所有节点实时状态（前端轮询聚合用，1 次请求替代 N 次）。"""
    return {"nodes": orchestrator.registry.get_canvas_nodes(canvas_id)}


@app.get("/api/canvas/{canvas_id}/nodes/{node_id}")
async def get_node_status(canvas_id: str, node_id: str):
    """查询单个节点的实时状态（前端轮询用）"""
    rec = orchestrator.registry.get(f"{canvas_id}:{node_id}")
    if rec is None:
        raise HTTPException(status_code=404, detail="node not found")
    return {
        "status": rec["status"],
        "progress": rec["progress"],
        "image_url": rec.get("image_url"),
        "video_url": rec.get("video_url"),
        "mask_url": rec.get("mask_url"),
        "width": rec.get("width"),
        "height": rec.get("height"),
        "error": rec.get("error"),
    }


@app.post("/api/canvas/{canvas_id}/cancel/{node_id}")
async def canvas_cancel_node(canvas_id: str, node_id: str):
    """取消单个运行中/排队中的节点任务。"""
    try:
        return orchestrator.cancel_node(canvas_id, node_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/canvas/{canvas_id}/cancel")
async def canvas_cancel_all(canvas_id: str):
    """取消该画布下全部未完成节点任务。"""
    return orchestrator.cancel_canvas(canvas_id)


@app.post("/api/canvas/{canvas_id}/approve/{node_id}")
async def canvas_approve(canvas_id: str, node_id: str):
    """批准模式：通过当前节点的生成结果，继续执行下游。"""
    try:
        return orchestrator.approve_node(canvas_id, node_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/canvas/{canvas_id}/reject/{node_id}")
async def canvas_reject(canvas_id: str, node_id: str):
    """批准模式：拒绝当前节点的生成结果，阻断下游。"""
    try:
        return orchestrator.reject_node(canvas_id, node_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


# ---- Phase 3 画布持久化 ----

class CanvasSaveRequest(BaseModel):
    id: str = ""          # 空=新建；非空=更新已有画布
    name: str = ""
    nodes: list
    connections: list


@app.post("/api/canvas/save")
async def canvas_save(req: CanvasSaveRequest):
    """保存画布 JSON 到 canvases/ 目录（校验后原子写入）。id 为空则新建，否则更新。"""
    canvas_id = req.id if req.id else uuid.uuid4().hex[:8]
    if not (canvas_id.replace("_", "").replace("-", "").isalnum() and len(canvas_id) <= 64):
        raise HTTPException(status_code=400, detail="非法画布 ID")
    name = (req.name or "").strip() or f"画布_{canvas_id}"
    try:
        doc = canvas_ops.normalize_document({
            "id": canvas_id,
            "name": name,
            "nodes": req.nodes,
            "connections": req.connections,
        })
        canvas_ops.validate_graph(doc["nodes"], doc["connections"])
    except canvas_ops.CanvasOpError as e:
        raise HTTPException(status_code=400, detail=f"画布校验失败: {e}")
    existing = read_json(CANVAS_DIR / f"{canvas_id}.json", default=None)
    now = time.time()
    data = {
        **doc,
        "id": canvas_id,
        "name": name,
        "schemaVersion": 2,
        "created_at": existing.get("created_at", existing.get("saved_at", now)) if isinstance(existing, dict) else now,
        "updated_at": now,
        "saved_at": now,
    }
    atomic_write_json(CANVAS_DIR / f"{canvas_id}.json", data)
    return {"id": canvas_id, "name": name}


@app.post("/api/canvas/{canvas_id}/clone")
async def canvas_clone(canvas_id: str):
    """复制指定画布为新项目。"""
    f = CANVAS_DIR / f"{canvas_id}.json"
    if not f.exists():
        raise HTTPException(status_code=404, detail="canvas not found")
    data = json.loads(f.read_text(encoding="utf-8"))
    new_id = uuid.uuid4().hex[:8]
    data["id"] = new_id
    data["name"] = (data.get("name") or f"画布_{canvas_id}") + " 副本"
    data["schemaVersion"] = 2
    data["created_at"] = time.time()
    data["updated_at"] = data["created_at"]
    data["saved_at"] = data["created_at"]
    # 清除旧运行产物与运行态元信息，避免把历史产物带进新项目
    for n in data.get("nodes", []):
        nd = n.get("data", {})
        for key in ("image_url", "video_url", "mask_url", "_error", "_width", "_height", "_versions"):
            if key in nd:
                del nd[key]
    atomic_write_json(CANVAS_DIR / f"{new_id}.json", data)
    return {"id": new_id, "name": data["name"]}


@app.get("/api/canvas/list")
async def canvas_list():
    """列出所有已保存的画布"""
    result = []
    for f in sorted(CANVAS_DIR.glob("*.json"), key=lambda x: x.stat().st_mtime, reverse=True):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
            result.append({
                "id": data["id"],
                "name": data["name"],
                "saved_at": data["saved_at"],
                "node_count": len(data.get("nodes", [])),
            })
        except (json.JSONDecodeError, KeyError):
            continue
    return {"canvases": result}


@app.get("/api/canvas/{canvas_id}")
async def canvas_load(canvas_id: str):
    """加载画布 JSON"""
    f = CANVAS_DIR / f"{canvas_id}.json"
    if not f.exists():
        raise HTTPException(status_code=404, detail="canvas not found")
    return json.loads(f.read_text(encoding="utf-8"))


@app.delete("/api/canvas/{canvas_id}")
async def canvas_delete(canvas_id: str):
    """删除已保存的画布"""
    f = CANVAS_DIR / f"{canvas_id}.json"
    if not f.exists():
        raise HTTPException(status_code=404, detail="canvas not found")
    f.unlink()
    return {"deleted": canvas_id}


# ───────────────────────── 提示词库 ─────────────────────────

class PromptRefreshRequest(BaseModel):
    source_id: str = ""
    force: bool = True


class PromptSourceRequest(BaseModel):
    id: str
    name: str = ""
    url: str
    homepage: str = ""


@app.get("/api/prompts/sources")
async def prompt_sources_list():
    """列出提示词来源及缓存状态（不含内容正文）。"""
    return {"sources": prompt_service.sources_status(), "stats": prompt_service.stats()}


@app.post("/api/prompts/refresh")
async def prompt_refresh(req: PromptRefreshRequest):
    """刷新指定来源或全部来源的提示词缓存。"""
    if req.source_id and prompt_service.get_source(req.source_id) is None:
        raise HTTPException(status_code=404, detail="提示词来源不存在")
    return await prompt_service.refresh(req.source_id or None, force=req.force)


@app.get("/api/prompts")
async def prompt_search(keyword: str = "", source_id: str = "", tag: str = "",
                        page: int = 1, page_size: int = 24):
    """搜索本地缓存的提示词库（分页）。"""
    return prompt_service.search(keyword=keyword, source_id=source_id, tag=tag,
                                 page=page, page_size=page_size)


@app.post("/api/prompt-sources")
async def prompt_source_add(req: PromptSourceRequest):
    """新增自定义标准 JSON 提示词来源。"""
    try:
        return prompt_service.add_custom_source(req.id, req.name, req.url, req.homepage)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.delete("/api/prompt-sources/{source_id}")
async def prompt_source_delete(source_id: str):
    """删除自定义提示词来源（内置来源不可删）。"""
    if prompt_service.get_source(source_id) and prompt_service.get_source(source_id).get("built_in"):
        raise HTTPException(status_code=400, detail="内置来源不可删除")
    if not prompt_service.remove_custom_source(source_id):
        raise HTTPException(status_code=404, detail="来源不存在")
    return {"deleted": source_id}


# ───────────────────────── 画布纯操作 / 导出导入 / 存储 ─────────────────────────

class CanvasOpsRequest(BaseModel):
    ops: list = []


@app.post("/api/canvas/{canvas_id}/ops")
async def canvas_apply_ops(canvas_id: str, req: CanvasOpsRequest):
    """对已保存画布应用纯文档操作（前端工具 / MCP 共用）。"""
    path = CANVAS_DIR / f"{canvas_id}.json"
    doc = read_json(path, default=None)
    if not isinstance(doc, dict):
        raise HTTPException(status_code=404, detail="canvas not found")
    try:
        updated = canvas_ops.apply_ops(doc, req.ops)
        updated = canvas_ops.normalize_document(updated)
    except canvas_ops.CanvasOpError as e:
        raise HTTPException(status_code=400, detail=str(e))
    updated["schemaVersion"] = 2
    updated["updated_at"] = time.time()
    atomic_write_json(path, updated)
    return {"canvas": updated, "node_count": len(updated["nodes"]),
            "connection_count": len(updated["connections"])}


@app.get("/api/canvas/{canvas_id}/export")
async def canvas_export(canvas_id: str):
    """导出画布及引用素材为 ZIP。"""
    try:
        data, filename = archive_service.export_canvas_zip(canvas_id)
    except (FileNotFoundError, ValueError):
        raise HTTPException(status_code=404, detail="canvas not found")
    from urllib.parse import quote
    return Response(
        content=data,
        media_type="application/zip",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"},
    )


@app.post("/api/canvas/import")
async def canvas_import(file: UploadFile = File(...), name: str = ""):
    """导入画布 ZIP 为新项目（素材自动重命名写入）。"""
    data = await file.read()
    try:
        return await archive_service.import_canvas_zip(data, name=name)
    except canvas_ops.CanvasOpError as e:
        raise HTTPException(status_code=400, detail=str(e))


class CleanupRequest(BaseModel):
    dry_run: bool = True
    min_age_hours: float = 1.0


@app.get("/api/storage/stats")
async def storage_stats():
    """工作区存储统计（素材/记录/运行时）。"""
    return archive_service.workspace_stats()


@app.post("/api/storage/cleanup")
async def storage_cleanup(req: CleanupRequest):
    """清理未被任何记录引用的孤儿素材文件（默认演练不删除）。"""
    return archive_service.cleanup_orphans(dry_run=req.dry_run, min_age_hours=req.min_age_hours)


# ───────────────────────── 主播库 ─────────────────────────

class StreamerRequest(BaseModel):
    name: str
    source_image_url: str
    tag: str = ""


@app.get("/api/streamers")
async def streamer_list():
    """列出所有主播（按创建时间倒序）"""
    items = []
    for f in sorted(STREAMER_DIR.glob("st_*.json"), key=lambda x: x.stat().st_mtime, reverse=True):
        try:
            items.append(json.loads(f.read_text(encoding="utf-8")))
        except (json.JSONDecodeError, KeyError):
            continue
    return {"streamers": items}


@app.post("/api/streamers")
async def streamer_create(req: StreamerRequest):
    """新建主播：name + 原图 URL（avatar 复用原图）"""
    sid = "st_" + uuid.uuid4().hex[:10]
    data = {
        "id": sid,
        "name": req.name,
        "avatar_url": req.source_image_url,
        "source_image_url": req.source_image_url,
        "tag": req.tag,
        "created_at": time.time(),
    }
    (STREAMER_DIR / f"{sid}.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return data


@app.delete("/api/streamers/{sid}")
async def streamer_delete(sid: str):
    f = STREAMER_DIR / f"{sid}.json"
    if f.exists():
        f.unlink()
    return {"ok": True}


# ───────────────────────── 模板库 ─────────────────────────

class TemplateRequest(BaseModel):
    name: str = ""
    category: str = ""
    nodes: list
    connections: list


@app.get("/api/templates")
async def template_list():
    """列出所有模板（列表项不含 nodes 明细，按时间倒序）"""
    items = []
    for f in sorted(TEMPLATE_DIR.glob("tpl_*.json"), key=lambda x: x.stat().st_mtime, reverse=True):
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
            items.append({
                "id": d["id"],
                "name": d["name"],
                "category": d.get("category", ""),
                "thumbnail_url": d.get("thumbnail_url"),
                "node_count": len(d.get("nodes", [])),
                "saved_at": d.get("saved_at"),
            })
        except (json.JSONDecodeError, KeyError):
            continue
    return {"templates": items}


@app.post("/api/templates")
async def template_create(req: TemplateRequest):
    """从画布存为模板（nodes/connections 即画布结构）"""
    tid = "tpl_" + uuid.uuid4().hex[:10]
    name = req.name or f"模板_{tid}"
    # 自动提取缩略图：取第一个 image_input 节点的 image_url
    thumbnail_url = None
    for n in req.nodes:
        if n.get("type") == "image_input" and n.get("data", {}).get("image_url"):
            thumbnail_url = n["data"]["image_url"]
            break
    data = {
        "id": tid,
        "name": name,
        "category": req.category,
        "thumbnail_url": thumbnail_url,
        "nodes": req.nodes,
        "connections": req.connections,
        "saved_at": time.time(),
    }
    (TEMPLATE_DIR / f"{tid}.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return {"id": tid, "name": name, "thumbnail_url": thumbnail_url}


@app.get("/api/templates/{tid}")
async def template_get(tid: str):
    """加载模板详情（含 nodes/connections，供批量克隆用）"""
    f = TEMPLATE_DIR / f"{tid}.json"
    if not f.exists():
        raise HTTPException(status_code=404, detail="template not found")
    return json.loads(f.read_text(encoding="utf-8"))


@app.delete("/api/templates/{tid}")
async def template_delete(tid: str):
    f = TEMPLATE_DIR / f"{tid}.json"
    if f.exists():
        f.unlink()
    return {"ok": True}


# ───────────────────────── 批量生产 ─────────────────────────

class BatchRunRequest(BaseModel):
    template_id: str
    streamer_ids: list
    candidates_per_streamer: int = 3


@app.post("/api/batch/run")
async def batch_run(req: BatchRunRequest, request: Request):
    """启动批量生产：加载模板 + 主播，为每个主播克隆链路并启动 canvas run"""
    idem_key = _idempotency_key(request)
    fp = _request_fingerprint(req)
    cached = _idem_get("batch_run", idem_key, fp)
    if cached is not None:
        return cached
    tpl_path = TEMPLATE_DIR / f"{req.template_id}.json"
    if not tpl_path.exists():
        raise HTTPException(status_code=404, detail="template not found")
    template = json.loads(tpl_path.read_text(encoding="utf-8"))

    streamers = []
    for sid in req.streamer_ids:
        sp = STREAMER_DIR / f"{sid}.json"
        if not sp.exists():
            raise HTTPException(status_code=404, detail=f"streamer {sid} not found")
        streamers.append(json.loads(sp.read_text(encoding="utf-8")))

    batch = await orchestrator.execute_batch(
        template, streamers, req.candidates_per_streamer
    )
    result = {"batch_id": batch["id"]}
    _idem_set("batch_run", idem_key, fp, result)
    return result


@app.get("/api/batch/list")
async def batch_list():
    """列出所有历史批次（摘要：id / 模板名 / 状态 / 创建时间 / 主播数）"""
    return orchestrator.list_batches()


class BatchCancelRequest(BaseModel):
    streamer_id: str = ""


@app.post("/api/batch/{batch_id}/cancel")
async def batch_cancel(batch_id: str, req: BatchCancelRequest | None = None):
    """取消批次中运行/排队任务（可按主播过滤）。"""
    try:
        return orchestrator.cancel_batch(batch_id, req.streamer_id if req and req.streamer_id else None)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="batch not found")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/batch/{batch_id}")
async def batch_get(batch_id: str):
    """聚合查询批量任务状态（前端 2s 轮询单接口）"""
    try:
        return orchestrator.aggregate_batch(batch_id)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="batch not found")


class AdoptRequest(BaseModel):
    streamer_id: str
    node_id: str


class VideoRequest(BaseModel):
    streamer_id: str
    prompt: str
    duration: str = "8"
    aspect_ratio: str = "9:16"


@app.post("/api/batch/{batch_id}/adopt")
async def batch_adopt(batch_id: str, req: AdoptRequest):
    """候选采用：记录 adopted_node_id/adopted_image_url，作为人工断点"""
    try:
        return orchestrator.adopt_batch(batch_id, req.streamer_id, req.node_id)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="batch not found")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


class RetryCandidateRequest(BaseModel):
    streamer_id: str
    node_id: str


@app.post("/api/batch/{batch_id}/retry-candidate")
async def batch_retry_candidate(batch_id: str, req: RetryCandidateRequest):
    """重试单个失败/中断候选"""
    try:
        return await orchestrator.retry_candidate(batch_id, req.streamer_id, req.node_id)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="batch not found")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/batch/{batch_id}/video")
async def batch_video(batch_id: str, req: VideoRequest, request: Request):
    """基于采用图启动视频生成：构造 image_input→seedance_video 单链路 canvas run"""
    idem_key = _idempotency_key(request)
    fp = _request_fingerprint(req)
    cached = _idem_get("batch_video", idem_key, fp)
    if cached is not None:
        return cached
    try:
        result = await orchestrator.start_video(
            batch_id, req.streamer_id, req.prompt,
            duration=req.duration, aspect_ratio=req.aspect_ratio,
        )
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="batch not found")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    _idem_set("batch_video", idem_key, fp, result)
    return result
