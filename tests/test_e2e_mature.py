"""新功能端到端测试：模型目录 / 设置 / 提示词 / 画布 ops / 导出导入 / 存储 / 取消 / 幂等 / MCP。

前提：服务已在 127.0.0.1:8001 运行（建议 FAKE_GENERATION=true 避免真实外部调用）。
"""
import io
import json
import os
import time
import uuid
import zipfile

import httpx
import pytest

BASE = "http://127.0.0.1:8001"
API_KEY = os.getenv("API_KEY", "")


def _h(extra=None):
    h = {"X-API-Key": API_KEY} if API_KEY else {}
    if extra:
        h.update(extra)
    return h


def _png_bytes():
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (64, 48), (200, 80, 40)).save(buf, format="PNG")
    return buf.getvalue()


def _upload():
    r = httpx.post(f"{BASE}/api/assets/upload", headers=_h(),
                   files={"file": ("t.png", io.BytesIO(_png_bytes()), "image/png")})
    assert r.status_code == 200, r.text
    return r.json()["url"]


def _save_canvas(name="E2E 新功能画布"):
    url = _upload()
    body = {
        "name": name,
        "nodes": [
            {"id": "img", "type": "image_input", "x": 100, "y": 100, "data": {"image_url": url}},
            {"id": "gen", "type": "gpt_image", "x": 420, "y": 100,
             "data": {"prompt": "hello", "model": "gpt-image-2"}},
        ],
        "connections": [{"id": "c1", "from": "img", "to": "gen"}],
    }
    r = httpx.post(f"{BASE}/api/canvas/save", headers=_h(), json=body)
    assert r.status_code == 200, r.text
    return r.json()["id"], url


def test_models_catalog_and_settings_roundtrip():
    r = httpx.get(f"{BASE}/api/models", headers=_h())
    assert r.status_code == 200
    data = r.json()
    assert "gpt-image-2" in data["image"] and "official" in data["video"]
    assert "defaults" in data

    info = httpx.get(f"{BASE}/api/system/info", headers=_h()).json()
    assert info["version"] and info["models"]["image"] >= 5

    r = httpx.put(f"{BASE}/api/settings", headers=_h(), json={"candidates_per_streamer": 4})
    assert r.status_code == 200 and r.json()["candidates_per_streamer"] == 4
    r = httpx.put(f"{BASE}/api/settings", headers=_h(), json={"image_model": "nope"})
    assert r.status_code == 400
    # 恢复默认，避免影响其他测试
    httpx.put(f"{BASE}/api/settings", headers=_h(), json={"candidates_per_streamer": 3})


def test_prompts_endpoints_work_with_cache_only():
    r = httpx.get(f"{BASE}/api/prompts/sources", headers=_h())
    assert r.status_code == 200
    sources = r.json()["sources"]
    assert len(sources) >= 7
    r2 = httpx.get(f"{BASE}/api/prompts", headers=_h(), params={"keyword": "zzzznotfound"})
    assert r2.status_code == 200
    assert r2.json()["total"] == 0
    r3 = httpx.post(f"{BASE}/api/prompts/refresh", headers=_h(), json={"source_id": "not-exist"})
    assert r3.status_code == 404
    # 删除内置来源被拒绝
    r4 = httpx.delete(f"{BASE}/api/prompt-sources/banana-prompt-quicker", headers=_h())
    assert r4.status_code == 400


def test_canvas_ops_export_import_flow():
    cid, asset_url = _save_canvas("待导出画布")
    try:
        # ops 接口：新增节点并连线
        ops = [
            {"type": "add_node", "node": {"id": "bg", "type": "remove_bg", "x": 760, "y": 100, "data": {}}},
            {"type": "connect_nodes", "connection": {"from": "gen", "to": "bg"}},
        ]
        r = httpx.post(f"{BASE}/api/canvas/{cid}/ops", headers=_h(), json={"ops": ops})
        assert r.status_code == 200, r.text
        doc = r.json()["canvas"]
        assert len(doc["nodes"]) == 3 and len(doc["connections"]) == 2
        assert doc["schemaVersion"] == 2

        # 非法 op 原子失败
        bad = [{"type": "delete_node", "ids": ["bg"]}, {"type": "connect_nodes", "connection": {"from": "gen", "to": "nope"}}]
        r = httpx.post(f"{BASE}/api/canvas/{cid}/ops", headers=_h(), json={"ops": bad})
        assert r.status_code == 400

        # 导出 zip
        exp = httpx.get(f"{BASE}/api/canvas/{cid}/export", headers=_h())
        assert exp.status_code == 200
        assert exp.headers["content-type"] == "application/zip"
        with zipfile.ZipFile(io.BytesIO(exp.content)) as zf:
            names = set(zf.namelist())
            assert "canvas.json" in names and "manifest.json" in names
            assert any(n.startswith("assets/") for n in names)

        # 导入 zip → 新画布 id，素材重写为新 URL
        imp = httpx.post(f"{BASE}/api/canvas/import", headers=_h(),
                         files={"file": ("c.zip", io.BytesIO(exp.content), "application/zip")})
        assert imp.status_code == 200, imp.text
        imported = imp.json()
        assert imported["id"] != cid and imported["assets_imported"] >= 1
        new_doc = httpx.get(f"{BASE}/api/canvas/{imported['id']}", headers=_h()).json()
        new_url = new_doc["nodes"][0]["data"]["image_url"]
        assert new_url != asset_url
        assert httpx.get(f"{BASE}{new_url}").status_code == 200
        # 清理导入副本
        httpx.delete(f"{BASE}/api/canvas/{imported['id']}", headers=_h())
    finally:
        httpx.delete(f"{BASE}/api/canvas/{cid}", headers=_h())


def test_thumbnail_and_storage_endpoints():
    cid, asset_url = _save_canvas("缩略图测试画布")
    try:
        r = httpx.get(f"{BASE}/api/thumbnail", headers=_h(), params={"url": asset_url, "size": 128})
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("image/webp")
        assert len(r.content) > 0
        # 非本地 URL 被拒绝（防 SSRF）
        r2 = httpx.get(f"{BASE}/api/thumbnail", headers=_h(), params={"url": "https://example.com/a.png", "size": 128})
        assert r2.status_code == 400
        stats = httpx.get(f"{BASE}/api/storage/stats", headers=_h())
        assert stats.status_code == 200 and stats.json()["assets"]["files"] >= 1
        dry = httpx.post(f"{BASE}/api/storage/cleanup", headers=_h(), json={"dry_run": True, "min_age_hours": 1})
        assert dry.status_code == 200 and dry.json()["dry_run"] is True
        assert "orphans" in dry.json()
    finally:
        httpx.delete(f"{BASE}/api/canvas/{cid}", headers=_h())


def test_idempotent_canvas_run_returns_same_canvas():
    url = _upload()
    key = "idem-" + uuid.uuid4().hex
    body = {
        "nodes": [
            {"id": "img", "type": "image_input", "x": 0, "y": 0, "data": {"image_url": url}},
            {"id": "gen", "type": "gpt_image", "x": 300, "y": 0,
             "data": {"prompt": "test", "model": "gpt-image-2"}},
        ],
        "connections": [{"id": "c1", "from": "img", "to": "gen"}],
    }
    r1 = httpx.post(f"{BASE}/api/canvas/run", headers=_h({"Idempotency-Key": key}), json=body)
    r2 = httpx.post(f"{BASE}/api/canvas/run", headers=_h({"Idempotency-Key": key}), json=body)
    assert r1.status_code == r2.status_code == 200
    assert r1.json()["canvas_id"] == r2.json()["canvas_id"]
    # 同 key 不同请求 → 409
    body2 = dict(body, nodes=body["nodes"][:1], connections=[])
    r3 = httpx.post(f"{BASE}/api/canvas/run", headers=_h({"Idempotency-Key": key}), json=body2)
    assert r3.status_code == 409


def test_cancel_endpoint_returns_business_errors():
    # 未知画布取消返回空列表
    r = httpx.post(f"{BASE}/api/canvas/nosuchcanvas/cancel", headers=_h())
    assert r.status_code == 200 and r.json()["count"] == 0
    r2 = httpx.post(f"{BASE}/api/canvas/nosuchcanvas/cancel/node1", headers=_h())
    assert r2.status_code == 400


def test_mcp_config_and_stdio_handshake():
    r = httpx.get(f"{BASE}/api/system/mcp-config", headers=_h())
    assert r.status_code == 200
    cfg = r.json()
    assert cfg["config"]["mcpServers"]["ictb-canvas"]["command"]
    assert cfg["config"]["mcpServers"]["ictb-canvas"]["args"][0].endswith("mcp_server.py")

    # 用真实子进程验证 MCP stdio 握手 + 调用真实后端
    import subprocess, sys
    script = cfg["script"]
    cid, _ = _save_canvas("MCP 测试画布")
    try:
        env = dict(os.environ, ICTB_API_URL=BASE, ICTB_API_KEY=API_KEY)
        proc = subprocess.Popen([sys.executable, script], stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, env=env)
        def send(obj):
            proc.stdin.write(json.dumps(obj, ensure_ascii=False) + "\n")
            proc.stdin.flush()
            return json.loads(proc.stdout.readline())
        init = send({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        assert init["result"]["serverInfo"]["name"] == "ictb-canvas"
        tools = send({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        assert any(t["name"] == "canvas_get_state" for t in tools["result"]["tools"])
        state = send({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                      "params": {"name": "canvas_get_state", "arguments": {"canvas_id": cid}}})
        assert state["result"]["isError"] is False
        payload = json.loads(state["result"]["content"][0]["text"])
        assert payload["canvasId"] == cid and payload["nodeCount"] == 2
        proc.stdin.close()
        proc.wait(timeout=5)
    finally:
        httpx.delete(f"{BASE}/api/canvas/{cid}", headers=_h())
