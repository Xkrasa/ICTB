#!/usr/bin/env python3
"""ICTB 画布 MCP 服务（stdio，JSON-RPC 2.0，零第三方 MCP 依赖）。

用途：让 Claude Code / Codex 等外部 Agent 通过标准 MCP 工具读写画布、查询模型与生成状态。
运行前提：本地 Web/桌面服务已启动（默认 http://127.0.0.1:8001）。

示例 MCP 配置：
{
  "mcpServers": {
    "ictb-canvas": {
      "command": "python3",
      "args": ["/绝对路径/mcp_server.py"],
      "env": {"ICTB_API_URL": "http://127.0.0.1:8001", "ICTB_API_KEY": ""}
    }
  }
}
"""
from __future__ import annotations

import json
import os
import sys
import uuid
from pathlib import Path
from typing import Any

import httpx

try:
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).with_name(".env"))
except Exception:  # noqa: BLE001
    pass

SERVER_NAME = "ictb-canvas"
SERVER_VERSION = "1.2.0"
PROTOCOL_VERSION = "2024-11-05"
BASE_URL = os.getenv("ICTB_API_URL", f"http://127.0.0.1:{os.getenv('PORT', '8001')}").rstrip("/")
API_KEY = os.getenv("ICTB_API_KEY", os.getenv("API_KEY", ""))

NODE_TITLES = {
    "image_input": "图片输入",
    "gpt_image": "AI 生图",
    "remove_bg": "抠图",
    "mask_edit": "遮罩编辑",
    "seedance_video": "视频生成",
}


class ToolError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _headers() -> dict:
    return {"X-API-Key": API_KEY} if API_KEY else {}


def api(method: str, path: str, *, json_body: Any = None, params: dict | None = None) -> Any:
    try:
        resp = httpx.request(
            method, f"{BASE_URL}{path}", headers=_headers(),
            json=json_body, params=params, timeout=90,
        )
    except httpx.HTTPError as e:
        raise ToolError("BACKEND_UNREACHABLE", f"无法连接本地服务 {BASE_URL}: {e}") from e
    if resp.status_code >= 400:
        try:
            detail = resp.json().get("detail")
        except Exception:  # noqa: BLE001
            detail = resp.text[:300]
        code = "NOT_FOUND" if resp.status_code == 404 else "BACKEND_ERROR"
        raise ToolError(code, f"{resp.status_code}: {detail}")
    try:
        return resp.json()
    except Exception as e:  # noqa: BLE001
        raise ToolError("BACKEND_ERROR", f"响应不是 JSON: {e}") from e


def _get_canvas(canvas_id: str) -> dict:
    return api("GET", f"/api/canvas/{canvas_id}")


def _runtime_statuses(canvas_id: str) -> dict[str, dict]:
    try:
        data = api("GET", f"/api/canvas/{canvas_id}/nodes")
    except ToolError:
        return {}
    return {n["node_id"]: n for n in data.get("nodes", []) if n.get("node_id")}


def _compact_node(node: dict, runtime: dict | None) -> dict:
    data = node.get("data", {}) or {}
    rt = runtime or {}
    status = rt.get("status") or "idle"
    prompt = str(data.get("prompt") or "")
    item = {
        "id": node.get("id"),
        "type": node.get("type"),
        "title": NODE_TITLES.get(node.get("type"), node.get("type")),
        "x": node.get("x", 0),
        "y": node.get("y", 0),
        "status": status,
        "progress": rt.get("progress", 0),
        "prompt": prompt[:200] + ("…" if len(prompt) > 200 else ""),
    }
    for key in ("model", "channel", "aspect_ratio", "resolution", "duration", "size", "mask_mode", "quality"):
        if data.get(key) not in (None, ""):
            item[key] = data[key]
    for key in ("image_url", "video_url", "mask_url"):
        url = rt.get(key) or data.get(key)
        if url:
            item[key] = url
    if rt.get("error"):
        item["error"] = str(rt["error"])[:300]
    return item


def _diff_graph(before: dict, after: dict) -> dict:
    old_nodes = {n["id"]: n for n in before.get("nodes", [])}
    new_nodes = {n["id"]: n for n in after.get("nodes", [])}
    created = [nid for nid in new_nodes if nid not in old_nodes]
    deleted = [nid for nid in old_nodes if nid not in new_nodes]
    updated = [
        nid for nid in new_nodes
        if nid in old_nodes and old_nodes[nid] != new_nodes[nid]
    ]
    old_conns = {(c.get("from"), c.get("to")): c for c in before.get("connections", [])}
    new_conns = {(c.get("from"), c.get("to")): c for c in after.get("connections", [])}
    added_conns = [new_conns[k] for k in new_conns if k not in old_conns]
    deleted_conns = [old_conns[k].get("id") for k in old_conns if k not in new_conns and old_conns[k].get("id")]
    return {
        "createdNodeIds": created,
        "updatedNodeIds": updated,
        "deletedNodeIds": deleted,
        "addedConnections": added_conns,
        "deletedConnectionIds": deleted_conns,
        "nodeCount": len(new_nodes),
        "connectionCount": len(new_conns),
    }


# ───────────────────────── 工具实现 ─────────────────────────

def tool_canvas_list(_: dict) -> dict:
    return api("GET", "/api/canvas/list")


def tool_canvas_get_state(args: dict) -> dict:
    canvas_id = str(args.get("canvas_id") or "").strip()
    if not canvas_id:
        data = api("GET", "/api/canvas/list")
        raise ToolError("INVALID_ARGUMENT", f"需要 canvas_id；可用画布: {[c['id'] for c in data.get('canvases', [])]}")
    doc = _get_canvas(canvas_id)
    runtime = _runtime_statuses(canvas_id)
    ids = set(args.get("ids") or [])
    types = set(args.get("types") or [])
    keyword = str(args.get("keyword") or "").lower()
    offset = max(0, int(args.get("offset") or 0))
    limit = min(200, max(1, int(args.get("limit") or 200)))
    matched = []
    for node in doc.get("nodes", []):
        if ids and node.get("id") not in ids:
            continue
        if types and node.get("type") not in types:
            continue
        rt = runtime.get(node.get("id"))
        compact = _compact_node(node, rt)
        if keyword and keyword not in json.dumps(compact, ensure_ascii=False).lower():
            continue
        matched.append(compact)
    page = matched[offset:offset + limit]
    result = {
        "canvasId": canvas_id,
        "name": doc.get("name"),
        "nodeCount": len(doc.get("nodes", [])),
        "matchedCount": len(matched),
        "nodes": page,
        "statusSummary": {
            "success": sum(1 for n in matched if n["status"] == "success"),
            "running": sum(1 for n in matched if n["status"] in ("running", "pending")),
            "failed": sum(1 for n in matched if n["status"] in ("failed", "blocked", "interrupted", "cancelled")),
        },
    }
    if offset + limit < len(matched):
        result["truncated"] = True
        result["nextOffset"] = offset + limit
    if args.get("include_connections", True):
        page_ids = {n["id"] for n in page}
        result["connections"] = [
            c for c in doc.get("connections", [])
            if c.get("from") in page_ids or c.get("to") in page_ids
        ]
    return result


def tool_canvas_get_nodes(args: dict) -> dict:
    canvas_id = str(args.get("canvas_id") or "").strip()
    ids = [str(i) for i in (args.get("ids") or [])][:50]
    if not canvas_id or not ids:
        raise ToolError("INVALID_ARGUMENT", "需要 canvas_id 和 ids（最多 50 个）")
    doc = _get_canvas(canvas_id)
    runtime = _runtime_statuses(canvas_id)
    by_id = {n["id"]: n for n in doc.get("nodes", [])}
    nodes = []
    missing = []
    for nid in ids:
        node = by_id.get(nid)
        if not node:
            missing.append(nid)
            continue
        rt = runtime.get(nid, {})
        nodes.append({**node, "runtime": {
            k: rt.get(k) for k in ("status", "progress", "image_url", "video_url", "mask_url", "error")
        }})
    return {"canvasId": canvas_id, "nodes": nodes, "missingIds": missing}


def tool_canvas_list_models(args: dict) -> dict:
    data = api("GET", "/api/models")
    capability = args.get("capability")
    if capability == "video":
        return {"capability": "video", "models": [
            {"id": k, "label": v.get("label"), "default": k == data.get("defaults", {}).get("video_channel"),
             **{f: v.get(f) for f in ("durations", "resolutions", "aspectRatios")}}
            for k, v in data.get("video", {}).items()
        ]}
    if capability == "image":
        return {"capability": "image", "models": [
            {"id": k, "label": v.get("label"), "provider": v.get("provider"),
             "default": k == data.get("defaults", {}).get("image_model"),
             **{f: v.get(f) for f in ("resolutions", "aspectRatios", "sizes") if v.get(f)}}
            for k, v in data.get("image", {}).items()
        ]}
    return data


def tool_canvas_apply_ops(args: dict) -> dict:
    canvas_id = str(args.get("canvas_id") or "").strip()
    ops = args.get("ops")
    if not canvas_id or not isinstance(ops, list) or not ops:
        raise ToolError("INVALID_ARGUMENT", "需要 canvas_id 和 ops（最多 200 个）")
    if len(ops) > 200:
        raise ToolError("INVALID_ARGUMENT", "ops 一次最多 200 个")
    before = _get_canvas(canvas_id)
    resp = api("POST", f"/api/canvas/{canvas_id}/ops", json_body={"ops": ops})
    result = _diff_graph(before, resp["canvas"])
    result["canvasId"] = canvas_id
    return result


def _default_node_data(node_type: str, data: dict) -> dict:
    merged = dict(data or {})
    if node_type == "gpt_image":
        try:
            settings = api("GET", "/api/settings")
        except ToolError:
            settings = {}
        merged.setdefault("model", settings.get("image_model", "gpt-image-2"))
        merged.setdefault("prompt", "")
        merged.setdefault("aspect_ratio", settings.get("image_aspect_ratio", "9:16"))
        merged.setdefault("resolution", settings.get("image_resolution", "1024x1024"))
    elif node_type == "seedance_video":
        try:
            settings = api("GET", "/api/settings")
        except ToolError:
            settings = {}
        merged.setdefault("prompt", "")
        merged.setdefault("channel", settings.get("video_channel", "official"))
        merged.setdefault("duration", settings.get("video_duration", "8"))
        merged.setdefault("aspect_ratio", settings.get("video_aspect_ratio", "9:16"))
        merged.setdefault("resolution", settings.get("video_resolution", "480p"))
    elif node_type == "mask_edit":
        merged.setdefault("mask_mode", "auto_face")
    elif node_type == "image_input":
        merged.setdefault("image_url", None)
    return merged


def tool_canvas_create_generation_flow(args: dict) -> dict:
    canvas_id = str(args.get("canvas_id") or "").strip()
    node_type = str(args.get("node_type") or "").strip()
    if not canvas_id or node_type not in NODE_TITLES:
        raise ToolError("INVALID_ARGUMENT", f"需要 canvas_id 且 node_type 属于 {list(NODE_TITLES)}")
    before = _get_canvas(canvas_id)
    ref_ids = [str(i) for i in (args.get("reference_node_ids") or [])]
    existing = {n["id"] for n in before.get("nodes", [])}
    missing = [i for i in ref_ids if i not in existing]
    if missing:
        raise ToolError("NOT_FOUND", f"reference_node_ids 不存在: {missing}")
    node_id = f"{node_type}-{uuid.uuid4().hex[:8]}"
    x = args.get("x")
    y = args.get("y")
    if x is None:
        x = max((n.get("x", 0) + 260 for n in before.get("nodes", [])), default=120)
    if y is None:
        y = 240
    node = {
        "id": node_id,
        "type": node_type,
        "x": x,
        "y": y,
        "data": _default_node_data(node_type, args.get("data") or {}),
    }
    ops: list[dict] = [{"type": "add_node", "node": node}]
    for ref in ref_ids:
        ops.append({"type": "connect_nodes", "connection": {"from": ref, "to": node_id}})
    resp = api("POST", f"/api/canvas/{canvas_id}/ops", json_body={"ops": ops})
    after = resp["canvas"]
    result = _diff_graph(before, after)
    result["canvasId"] = canvas_id
    result["nodeId"] = node_id
    result["autoRun"] = bool(args.get("auto_run"))
    if args.get("auto_run"):
        run_resp = api("POST", "/api/canvas/run", json_body={
            "canvas_id": canvas_id,
            "nodes": after.get("nodes", []),
            "connections": [{
                "id": c["id"], "from": c["from"], "to": c["to"],
                "fromField": c.get("fromField"), "toField": c.get("toField"),
            } for c in after.get("connections", [])],
            "run_node_ids": [node_id],
            "approval_mode": bool(args.get("approval_mode", False)),
        })
        result["submitted"] = True
        result["nodeStatuses"] = run_resp.get("node_statuses", {})
        result["runCanvasId"] = run_resp.get("canvas_id", canvas_id)
    return result


def tool_generation_get_status(args: dict) -> dict:
    canvas_id = str(args.get("canvas_id") or "").strip()
    batch_id = str(args.get("batch_id") or "").strip()
    if batch_id:
        return api("GET", f"/api/batch/{batch_id}")
    if canvas_id:
        data = api("GET", f"/api/canvas/{canvas_id}/nodes")
        nodes = data.get("nodes", [])
        return {
            "canvasId": canvas_id,
            "summary": {
                "total": len(nodes),
                "success": sum(1 for n in nodes if n.get("status") == "success"),
                "running": sum(1 for n in nodes if n.get("status") in ("running", "pending")),
                "failed": sum(1 for n in nodes if n.get("status") in ("failed", "blocked", "interrupted", "cancelled")),
            },
            "nodes": nodes,
        }
    return {
        "batches": api("GET", "/api/batch/list"),
        "canvases": api("GET", "/api/canvas/list"),
    }


def tool_prompts_search(args: dict) -> dict:
    params = {k: args[k] for k in ("keyword", "source_id", "tag", "page", "page_size") if k in args and args[k] is not None}
    return api("GET", "/api/prompts", params=params)


def tool_assets_list(args: dict) -> dict:
    params = {}
    for key in ("category", "subcategory"):
        if args.get(key):
            params[key] = args[key]
    data = api("GET", "/api/materials", params=params)
    keyword = str(args.get("keyword") or "").lower()
    items = data.get("materials", [])
    if keyword:
        items = [m for m in items if keyword in str(m.get("name", "")).lower()]
    return {"total": len(items), "materials": items[:200]}


def tool_batch_list(_: dict) -> dict:
    return api("GET", "/api/batch/list")


def tool_batch_get(args: dict) -> dict:
    batch_id = str(args.get("batch_id") or "").strip()
    if not batch_id:
        raise ToolError("INVALID_ARGUMENT", "需要 batch_id")
    return api("GET", f"/api/batch/{batch_id}")


TOOLS: list[dict] = [
    {
        "name": "canvas_list", "description": "列出所有已保存画布项目（id、名称、节点数、保存时间）。",
        "inputSchema": {"type": "object", "properties": {}},
        "handler": tool_canvas_list, "readOnly": True,
    },
    {
        "name": "canvas_get_state",
        "description": "读取画布概览：节点标识/类型/坐标/状态/提示词摘要与连线，按 ids/types/keyword 过滤，最多 200 节点（offset 翻页）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "canvas_id": {"type": "string"},
                "ids": {"type": "array", "items": {"type": "string"}},
                "types": {"type": "array", "items": {"type": "string"}},
                "keyword": {"type": "string"},
                "include_connections": {"type": "boolean"},
                "offset": {"type": "integer", "minimum": 0},
                "limit": {"type": "integer", "minimum": 1, "maximum": 200},
            },
            "required": ["canvas_id"],
        },
        "handler": tool_canvas_get_state, "readOnly": True,
    },
    {
        "name": "canvas_get_nodes",
        "description": "按节点 ID（最多 50 个）读取完整节点数据与实时运行状态。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "canvas_id": {"type": "string"},
                "ids": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["canvas_id", "ids"],
        },
        "handler": tool_canvas_get_nodes, "readOnly": True,
    },
    {
        "name": "canvas_list_models",
        "description": "查询可用图片模型 / 视频渠道及默认设置（不返回任何密钥）。",
        "inputSchema": {"type": "object", "properties": {"capability": {"type": "string", "enum": ["image", "video"]}}},
        "handler": tool_canvas_list_models, "readOnly": True,
    },
    {
        "name": "canvas_apply_ops",
        "description": "对已保存画布批量应用文档操作（最多 200 条）：add_node / update_node / move_nodes / delete_node / delete_connections / connect_nodes / replace_graph。只返回本次变化回执。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "canvas_id": {"type": "string"},
                "ops": {"type": "array", "items": {"type": "object"}},
            },
            "required": ["canvas_id", "ops"],
        },
        "handler": tool_canvas_apply_ops, "readOnly": False,
    },
    {
        "name": "canvas_create_generation_flow",
        "description": "在画布新增生成节点并按 reference_node_ids 连线；auto_run=true 时同时提交该节点生成任务。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "canvas_id": {"type": "string"},
                "node_type": {"type": "string", "enum": list(NODE_TITLES)},
                "data": {"type": "object"},
                "x": {"type": "number"},
                "y": {"type": "number"},
                "reference_node_ids": {"type": "array", "items": {"type": "string"}},
                "auto_run": {"type": "boolean"},
                "approval_mode": {"type": "boolean"},
            },
            "required": ["canvas_id", "node_type"],
        },
        "handler": tool_canvas_create_generation_flow, "readOnly": False,
    },
    {
        "name": "generation_get_status",
        "description": "查询画布节点运行状态或批量任务（batch_id）详情；不传参数时返回批次与画布列表。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "canvas_id": {"type": "string"},
                "batch_id": {"type": "string"},
            },
        },
        "handler": tool_generation_get_status, "readOnly": True,
    },
    {
        "name": "prompts_search",
        "description": "搜索本地缓存的提示词库（支持关键词、来源、标签、分页）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "keyword": {"type": "string"},
                "source_id": {"type": "string"},
                "tag": {"type": "string"},
                "page": {"type": "integer"},
                "page_size": {"type": "integer"},
            },
        },
        "handler": tool_prompts_search, "readOnly": True,
    },
    {
        "name": "assets_list",
        "description": "列出素材库素材（可按分类/子分类/关键词过滤）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "category": {"type": "string"},
                "subcategory": {"type": "string"},
                "keyword": {"type": "string"},
            },
        },
        "handler": tool_assets_list, "readOnly": True,
    },
    {
        "name": "batch_list", "description": "列出批量生产历史批次摘要。",
        "inputSchema": {"type": "object", "properties": {}},
        "handler": tool_batch_list, "readOnly": True,
    },
    {
        "name": "batch_get", "description": "查询单个批次详情（候选/采用/视频状态）。",
        "inputSchema": {"type": "object", "properties": {"batch_id": {"type": "string"}}, "required": ["batch_id"]},
        "handler": tool_batch_get, "readOnly": True,
    },
]

TOOL_HANDLERS = {t["name"]: t for t in TOOLS}


# ───────────────────────── JSON-RPC 分发 ─────────────────────────

def handle_message(msg: dict) -> dict | None:
    method = msg.get("method")
    msg_id = msg.get("id")
    if msg_id is None:
        return None  # notification
    try:
        if method == "initialize":
            result = {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
            }
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            result = {"tools": [{
                "name": t["name"],
                "description": t["description"],
                "inputSchema": t["inputSchema"],
                "annotations": {"readOnlyHint": t["readOnly"]},
            } for t in TOOLS]}
        elif method == "tools/call":
            params = msg.get("params") or {}
            name = params.get("name")
            args = params.get("arguments") or {}
            tool = TOOL_HANDLERS.get(name)
            try:
                if tool is None:
                    raise ToolError("UNKNOWN_TOOL", f"未知工具: {name}")
                payload = tool["handler"](args if isinstance(args, dict) else {})
                result = {
                    "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
                    "isError": False,
                }
            except ToolError as e:
                result = {
                    "content": [{"type": "text", "text": json.dumps(
                        {"code": e.code, "message": e.message}, ensure_ascii=False)}],
                    "isError": True,
                }
        else:
            return {
                "jsonrpc": "2.0", "id": msg_id,
                "error": {"code": -32601, "message": f"Method not found: {method}"},
            }
        return {"jsonrpc": "2.0", "id": msg_id, "result": result}
    except Exception as e:  # noqa: BLE001
        return {
            "jsonrpc": "2.0", "id": msg_id,
            "error": {"code": -32603, "message": f"Internal error: {e}"},
        }


def main() -> None:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            sys.stdout.write(json.dumps({
                "jsonrpc": "2.0", "id": None,
                "error": {"code": -32700, "message": "Parse error"},
            }) + "\n")
            sys.stdout.flush()
            continue
        response = handle_message(msg)
        if response is not None:
            sys.stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
