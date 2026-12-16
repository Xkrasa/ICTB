"""画布文档纯操作与校验（后端）。

与前端 static/js/ops_engine.js 保持同一套 op 语义：
- 输入文档、输出新文档，不读写磁盘、不触碰 registry
- 任一 op 失败整体抛 CanvasOpError，调用方不会拿到部分结果
"""
from __future__ import annotations

import copy
import uuid
from typing import Any


class CanvasOpError(ValueError):
    """画布操作校验错误（HTTP 层映射为 400）。"""


def _require_node_map(nodes: list) -> dict[str, dict]:
    by_id: dict[str, dict] = {}
    if not isinstance(nodes, list):
        raise CanvasOpError("nodes 必须是数组")
    for node in nodes:
        if not isinstance(node, dict):
            raise CanvasOpError("节点必须是对象")
        nid = node.get("id")
        if not isinstance(nid, str) or not nid:
            raise CanvasOpError("节点缺少有效 id")
        if nid in by_id:
            raise CanvasOpError(f"节点 ID 重复: {nid}")
        if not isinstance(node.get("type"), str) or not node.get("type"):
            raise CanvasOpError(f"节点 {nid} 缺少 type")
        for coord in ("x", "y"):
            val = node.get(coord, 0)
            if not isinstance(val, (int, float)) or isinstance(val, bool):
                raise CanvasOpError(f"节点 {nid} 的 {coord} 坐标无效")
        if not isinstance(node.get("data", {}), dict):
            raise CanvasOpError(f"节点 {nid} 的 data 必须是对象")
        by_id[nid] = node
    return by_id


def _require_conn_list(conns: list, node_ids: set[str]) -> None:
    if not isinstance(conns, list):
        raise CanvasOpError("connections 必须是数组")
    seen_ids: set[str] = set()
    seen_links: set[tuple[str, str]] = set()
    for conn in conns:
        if not isinstance(conn, dict):
            raise CanvasOpError("连线必须是对象")
        cid = conn.get("id")
        if not isinstance(cid, str) or not cid:
            raise CanvasOpError("连线缺少有效 id")
        if cid in seen_ids:
            raise CanvasOpError(f"连线 ID 重复: {cid}")
        seen_ids.add(cid)
        src, dst = conn.get("from"), conn.get("to")
        if src not in node_ids or dst not in node_ids:
            raise CanvasOpError(f"连线 {cid} 引用了不存在的节点")
        link = (src, dst)
        if link in seen_links:
            raise CanvasOpError(f"重复连线: {src} -> {dst}")
        seen_links.add(link)


def validate_graph(nodes: list, connections: list) -> None:
    node_ids = set(_require_node_map(nodes).keys())
    _require_conn_list(connections, node_ids)


def normalize_document(raw: Any) -> dict:
    """校验并返回规范化后的画布文档（缺省字段补全，未知字段保留）。"""
    if not isinstance(raw, dict):
        raise CanvasOpError("画布文档必须是 JSON 对象")
    doc = copy.deepcopy(raw)
    nodes = doc.get("nodes")
    conns = doc.get("connections")
    if nodes is None:
        nodes = []
    if conns is None:
        conns = []
    if not isinstance(nodes, list) or not isinstance(conns, list):
        raise CanvasOpError("nodes/connections 必须是数组")
    cleaned_nodes = []
    for node in nodes:
        if not isinstance(node, dict):
            raise CanvasOpError("节点必须是对象")
        if not isinstance(node.get("id"), str) or not node["id"]:
            raise CanvasOpError("节点缺少有效 id")
        node.setdefault("type", "unknown")
        node.setdefault("x", 0)
        node.setdefault("y", 0)
        if not isinstance(node.get("data"), dict):
            node["data"] = {}
        cleaned_nodes.append(node)
    node_ids = set(_require_node_map(cleaned_nodes).keys())
    cleaned_conns = []
    for conn in conns:
        if not isinstance(conn, dict):
            raise CanvasOpError("连线必须是对象")
        if not conn.get("id"):
            conn["id"] = uuid.uuid4().hex[:10]
        # 兼容 fromNode/toNode 别名（导入外部画布时）
        if "from" not in conn and "fromNode" in conn:
            conn["from"] = conn.pop("fromNode")
        if "to" not in conn and "toNode" in conn:
            conn["to"] = conn.pop("toNode")
        if conn.get("from") not in node_ids or conn.get("to") not in node_ids:
            # 历史画布可能残留悬空连线：直接剔除而非拒绝整份文档
            continue
        cleaned_conns.append(conn)
    # 去重连线（保留首条）
    deduped = []
    seen = set()
    for conn in cleaned_conns:
        key = (conn["from"], conn["to"])
        if key in seen:
            continue
        seen.add(key)
        deduped.append(conn)
    _require_conn_list(deduped, node_ids)
    doc["nodes"] = cleaned_nodes
    doc["connections"] = deduped
    return doc


def apply_ops(document: dict, ops: list[dict]) -> dict:
    """纯函数：按顺序应用 ops，返回新文档；失败抛 CanvasOpError。"""
    if not isinstance(ops, list):
        raise CanvasOpError("ops 必须是数组")
    nodes = copy.deepcopy(document.get("nodes", []))
    conns = copy.deepcopy(document.get("connections", []))
    by_id = {
        n["id"]: n for n in nodes
        if isinstance(n, dict) and isinstance(n.get("id"), str)
    }

    for index, op in enumerate(ops):
        if not isinstance(op, dict) or not isinstance(op.get("type"), str):
            raise CanvasOpError(f"ops[{index}] 缺少 type")
        otype = op["type"]

        if otype in ("set_viewport", "select_nodes"):
            continue  # UI 状态，不属于持久化文档

        if otype == "add_node":
            node = op.get("node")
            if node is None:
                # 兼容扁平写法（参考项目 Agent 工具格式）
                node = {k: v for k, v in op.items() if k not in ("type",)}
                if "nodeType" in node and "type" not in node:
                    node["type"] = node.pop("nodeType")
                if "id" not in node or not node["id"]:
                    node["id"] = uuid.uuid4().hex[:10]
                node.setdefault("type", "unknown")
                node.setdefault("x", 0)
                node.setdefault("y", 0)
                node.setdefault("data", {})
            if not isinstance(node, dict) or not node.get("id"):
                raise CanvasOpError(f"ops[{index}] add_node 缺少 node.id")
            if node["id"] in by_id:
                raise CanvasOpError(f"节点 ID 已存在: {node['id']}")
            if not node.get("type"):
                raise CanvasOpError(f"ops[{index}] add_node 缺少 node.type")
            node = copy.deepcopy(node)
            node.setdefault("x", 0)
            node.setdefault("y", 0)
            if not isinstance(node.get("data", {}), dict):
                raise CanvasOpError("node.data 必须是对象")
            node.setdefault("data", {})
            nodes.append(node)
            by_id[node["id"]] = node

        elif otype == "update_node":
            nid = op.get("id")
            if nid not in by_id:
                raise CanvasOpError(f"节点不存在: {nid}")
            node = by_id[nid]
            patch = op.get("patch") if isinstance(op.get("patch"), dict) else {}
            for field in ("type", "x", "y", "data"):
                if field in op:
                    patch = {**patch, field: op[field]}
            if "type" in patch:
                if not isinstance(patch["type"], str) or not patch["type"]:
                    raise CanvasOpError("节点 type 无效")
                node["type"] = patch["type"]
            for coord in ("x", "y"):
                if coord in patch:
                    val = patch[coord]
                    if not isinstance(val, (int, float)) or isinstance(val, bool):
                        raise CanvasOpError(f"节点 {nid} 的 {coord} 坐标无效")
                    node[coord] = val
            if "data" in patch:
                if not isinstance(patch["data"], dict):
                    raise CanvasOpError("data 必须是对象")
                merged = dict(node.get("data", {}))
                merged.update(patch["data"])
                node["data"] = merged
            # 允许顶层 metadata/data 合入
            if isinstance(op.get("data"), dict):
                node_data = dict(node.get("data", {}))
                node_data.update(op["data"])
                node["data"] = node_data

        elif otype == "move_nodes":
            items = op.get("items")
            if not isinstance(items, list) or not items:
                raise CanvasOpError("move_nodes 缺少 items")
            positions: dict[str, dict] = {}
            for item in items:
                if not isinstance(item, dict) or item.get("id") not in by_id:
                    raise CanvasOpError(f"move_nodes 节点不存在: {item.get('id') if isinstance(item, dict) else item}")
                nid = item["id"]
                node = by_id[nid]
                nx = item.get("x")
                ny = item.get("y")
                if nx is None:
                    nx = node.get("x", 0) + item.get("dx", 0)
                if ny is None:
                    ny = node.get("y", 0) + item.get("dy", 0)
                if not isinstance(nx, (int, float)) or not isinstance(ny, (int, float)):
                    raise CanvasOpError("move_nodes 坐标无效")
                positions[nid] = {"x": nx, "y": ny}
            for nid, pos in positions.items():
                by_id[nid]["x"] = pos["x"]
                by_id[nid]["y"] = pos["y"]

        elif otype == "delete_node":
            ids = op.get("ids")
            if ids is None:
                ids = [op["id"]] if op.get("id") else []
            if not isinstance(ids, list) or not ids:
                raise CanvasOpError("delete_node 缺少 ids")
            for nid in ids:
                if nid not in by_id:
                    raise CanvasOpError(f"节点不存在: {nid}")
            remove = set(ids)
            nodes[:] = [n for n in nodes if n["id"] not in remove]
            conns[:] = [c for c in conns if c.get("from") not in remove and c.get("to") not in remove]
            for nid in remove:
                by_id.pop(nid, None)

        elif otype == "delete_connections":
            if op.get("all"):
                conns.clear()
            else:
                ids = op.get("ids")
                if ids is None and op.get("id"):
                    ids = [op["id"]]
                if not isinstance(ids, list):
                    raise CanvasOpError("delete_connections 缺少 ids 或 all")
                remove = set(ids)
                missing = remove - {c.get("id") for c in conns}
                if missing:
                    raise CanvasOpError(f"连线不存在: {sorted(missing)[0]}")
                conns[:] = [c for c in conns if c.get("id") not in remove]

        elif otype == "connect_nodes":
            edge = op.get("connection")
            if edge is None:
                edge = {k: op[k] for k in ("id", "from", "to", "fromField", "toField") if k in op}
            if not isinstance(edge, dict):
                raise CanvasOpError("connect_nodes 缺少 connection")
            src, dst = edge.get("from"), edge.get("to")
            if src not in by_id or dst not in by_id:
                raise CanvasOpError(f"connect_nodes 节点不存在: {src} -> {dst}")
            if src == dst:
                raise CanvasOpError("不允许节点自连")
            existing = [c for c in conns if c.get("from") == src and c.get("to") == dst]
            if existing:
                # 重复连线视为幂等；若指定了端口字段则更新
                for field in ("fromField", "toField"):
                    if edge.get(field):
                        existing[0][field] = edge[field]
                continue
            cid = edge.get("id") or uuid.uuid4().hex[:10]
            if any(c.get("id") == cid for c in conns):
                raise CanvasOpError(f"连线 ID 已存在: {cid}")
            conn = {"id": cid, "from": src, "to": dst}
            for field in ("fromField", "toField"):
                if edge.get(field):
                    conn[field] = edge[field]
            conns.append(conn)

        elif otype == "replace_graph":
            graph = op.get("graph")
            if not isinstance(graph, dict) or not isinstance(graph.get("nodes"), list):
                raise CanvasOpError("replace_graph 缺少 graph.nodes")
            new_nodes = copy.deepcopy(graph["nodes"])
            new_conns = copy.deepcopy(graph.get("connections", []))
            norm = normalize_document({
                "nodes": new_nodes, "connections": new_conns,
            })
            nodes[:] = norm["nodes"]
            conns[:] = norm["connections"]
            by_id = {n["id"]: n for n in nodes}

        else:
            raise CanvasOpError(f"未知操作类型: {otype}")

    result = copy.deepcopy(document)
    result["nodes"] = nodes
    result["connections"] = conns
    validate_graph(nodes, conns)
    return result
