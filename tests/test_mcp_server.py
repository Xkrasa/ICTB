"""MCP stdio 服务协议测试（monkeypatch 后端调用，不联网）。"""
import json

import mcp_server


def _call(method, params=None, msg_id=1):
    msg = {"jsonrpc": "2.0", "id": msg_id, "method": method}
    if params is not None:
        msg["params"] = params
    return mcp_server.handle_message(msg)


def test_initialize_and_tools_list():
    init = _call("initialize")
    assert init["result"]["protocolVersion"] == mcp_server.PROTOCOL_VERSION
    assert init["result"]["serverInfo"]["name"] == mcp_server.SERVER_NAME

    tools = _call("tools/list")["result"]["tools"]
    names = {t["name"] for t in tools}
    assert {"canvas_get_state", "canvas_get_nodes", "canvas_list_models",
            "canvas_apply_ops", "canvas_create_generation_flow",
            "generation_get_status", "prompts_search", "assets_list"} <= names
    # 每个工具都有 JSON Schema 且只读标记正确
    for t in tools:
        assert t["inputSchema"]["type"] == "object"
        assert isinstance(t["annotations"]["readOnlyHint"], bool)
    readonly = {t["name"] for t in tools if t["annotations"]["readOnlyHint"]}
    assert "canvas_apply_ops" not in readonly
    assert "canvas_get_state" in readonly


def test_notification_returns_none_and_unknown_method_errors():
    assert mcp_server.handle_message({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    resp = _call("no/such/method")
    assert resp["error"]["code"] == -32601


def test_tool_call_success_and_error(monkeypatch):
    doc = {
        "id": "c1", "name": "demo",
        "nodes": [
            {"id": "img", "type": "image_input", "x": 10, "y": 20, "data": {"image_url": "/assets/a.png"}},
            {"id": "gen", "type": "gpt_image", "x": 300, "y": 20, "data": {"prompt": "hello world", "model": "flux2"}},
        ],
        "connections": [{"id": "e1", "from": "img", "to": "gen"}],
    }
    runtime = [{"node_id": "gen", "status": "success", "progress": 100, "image_url": "/assets/out.png"}]

    def fake_api(method, path, *, json_body=None, params=None):
        if path == "/api/canvas/c1":
            return doc
        if path == "/api/canvas/c1/nodes":
            return {"nodes": runtime}
        if path == "/api/canvas/list":
            return {"canvases": [{"id": "c1", "name": "demo"}]}
        raise mcp_server.ToolError("NOT_FOUND", path)

    monkeypatch.setattr(mcp_server, "api", fake_api)
    resp = _call("tools/call", {"name": "canvas_get_state", "arguments": {"canvas_id": "c1"}})
    assert resp["result"]["isError"] is False
    payload = json.loads(resp["result"]["content"][0]["text"])
    assert payload["canvasId"] == "c1"
    assert payload["nodeCount"] == 2
    gen = next(n for n in payload["nodes"] if n["id"] == "gen")
    assert gen["status"] == "success" and gen["image_url"] == "/assets/out.png"

    # 有状态信息的节点详情
    resp = _call("tools/call", {"name": "canvas_get_nodes", "arguments": {"canvas_id": "c1", "ids": ["gen", "missing"]}})
    payload = json.loads(resp["result"]["content"][0]["text"])
    assert payload["missingIds"] == ["missing"]
    assert payload["nodes"][0]["runtime"]["status"] == "success"

    # 参数缺失 → 固定错误格式而不是抛异常
    resp = _call("tools/call", {"name": "canvas_get_state", "arguments": {}})
    assert resp["result"]["isError"] is True
    err = json.loads(resp["result"]["content"][0]["text"])
    assert err["code"] == "INVALID_ARGUMENT"

    resp = _call("tools/call", {"name": "unknown_tool", "arguments": {}})
    assert resp["result"]["isError"] is True
    assert json.loads(resp["result"]["content"][0]["text"])["code"] == "UNKNOWN_TOOL"


def test_create_generation_flow_builds_ops(monkeypatch):
    doc = {
        "id": "c1", "name": "demo",
        "nodes": [{"id": "img", "type": "image_input", "x": 0, "y": 0, "data": {"image_url": "/assets/a.png"}}],
        "connections": [],
    }
    captured = {}

    def fake_api(method, path, *, json_body=None, params=None):
        if method == "GET" and path == "/api/canvas/c1":
            return dict(doc)
        if method == "POST" and path == "/api/canvas/c1/ops":
            captured["ops"] = json_body["ops"]
            new_nodes = doc["nodes"] + [op["node"] for op in json_body["ops"] if op["type"] == "add_node"]
            new_conns = [{"id": "auto", "from": "img", "to": new_nodes[-1]["id"]}]
            return {"canvas": {**doc, "nodes": new_nodes, "connections": new_conns}}
        if method == "GET" and path == "/api/settings":
            return {"image_model": "nano_banana_pro", "image_aspect_ratio": "9:16", "image_resolution": "1k"}
        raise AssertionError((method, path))

    monkeypatch.setattr(mcp_server, "api", fake_api)
    resp = _call("tools/call", {"name": "canvas_create_generation_flow", "arguments": {
        "canvas_id": "c1", "node_type": "gpt_image",
        "data": {"prompt": "a cat"}, "reference_node_ids": ["img"], "auto_run": False,
    }})
    assert resp["result"]["isError"] is False, resp
    payload = json.loads(resp["result"]["content"][0]["text"])
    assert payload["nodeId"].startswith("gpt_image-")
    assert len(captured["ops"]) == 2
    added = captured["ops"][0]["node"]
    assert added["data"]["model"] == "nano_banana_pro"
    assert added["data"]["prompt"] == "a cat"
    assert captured["ops"][1] == {"type": "connect_nodes", "connection": {"from": "img", "to": payload["nodeId"]}}
