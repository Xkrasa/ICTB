"""画布纯操作后端单元测试。"""
import pytest

from canvas_ops import CanvasOpError, apply_ops, normalize_document, validate_graph


def _doc():
    return {
        "id": "c1",
        "name": "demo",
        "nodes": [
            {"id": "img", "type": "image_input", "x": 10, "y": 20, "data": {"image_url": "/assets/a.png"}},
            {"id": "gen", "type": "gpt_image", "x": 300, "y": 20, "data": {"prompt": "cat"}},
        ],
        "connections": [{"id": "e1", "from": "img", "to": "gen"}],
    }


def test_apply_ops_add_update_move_connect():
    before = _doc()
    snapshot = repr(before)
    out = apply_ops(before, [
        {"type": "add_node", "node": {"id": "vid", "type": "seedance_video", "x": 600, "y": 20, "data": {}}},
        {"type": "update_node", "id": "gen", "data": {"prompt": "dog"}},
        {"type": "connect_nodes", "connection": {"from": "gen", "to": "vid", "toField": "first_frame"}},
        {"type": "move_nodes", "items": [{"id": "img", "dx": 5, "dy": -5}]},
    ])
    assert repr(before) == snapshot  # 输入文档不被修改
    assert len(out["nodes"]) == 3
    gen = next(n for n in out["nodes"] if n["id"] == "gen")
    assert gen["data"]["prompt"] == "dog"
    assert next(n for n in out["nodes"] if n["id"] == "img")["x"] == 15
    edge = next(c for c in out["connections"] if c["from"] == "gen")
    assert edge["toField"] == "first_frame"


def test_apply_ops_atomic_on_error():
    doc = _doc()
    with pytest.raises(CanvasOpError, match="已存在"):
        apply_ops(doc, [
            {"type": "delete_node", "ids": ["gen"]},
            {"type": "add_node", "node": {"id": "img", "type": "image_input", "data": {}}},
        ])
    with pytest.raises(CanvasOpError, match="不存在"):
        apply_ops(doc, [{"type": "connect_nodes", "connection": {"from": "img", "to": "nope"}}])
    assert len(doc["nodes"]) == 2 and len(doc["connections"]) == 1


def test_duplicate_connect_is_idempotent_and_can_update_ports():
    out = apply_ops(_doc(), [
        {"type": "connect_nodes", "connection": {"from": "img", "to": "gen", "toField": "image1"}},
    ])
    assert len(out["connections"]) == 1
    assert out["connections"][0]["toField"] == "image1"


def test_delete_node_removes_connections():
    out = apply_ops(_doc(), [{"type": "delete_node", "ids": ["gen"]}])
    assert [n["id"] for n in out["nodes"]] == ["img"]
    assert out["connections"] == []


def test_replace_graph_validates():
    out = apply_ops(_doc(), [{"type": "replace_graph", "graph": {
        "nodes": [{"id": "a", "type": "image_input", "data": {}}],
        "connections": [{"id": "bad", "from": "a", "to": "missing"}],
    }}])
    assert len(out["nodes"]) == 1
    with pytest.raises(CanvasOpError):
        apply_ops(_doc(), [{"type": "delete_connections", "ids": ["nope"]}])
    with pytest.raises(CanvasOpError, match="未知操作"):
        apply_ops(_doc(), [{"type": "hack"}])


def test_normalize_document_drops_dangling_and_duplicate_connections():
    raw = {
        "nodes": [{"id": "a", "type": "image_input"}, {"id": "b", "type": "gpt_image", "data": {}}],
        "connections": [
            {"id": "c1", "from": "a", "to": "b"},
            {"id": "c2", "from": "a", "to": "b"},
            {"id": "c3", "from": "a", "to": "ghost"},
        ],
    }
    doc = normalize_document(raw)
    assert len(doc["connections"]) == 1
    assert doc["nodes"][0]["x"] == 0 and doc["nodes"][0]["data"] == {}


def test_validate_graph_rejects_duplicate_ids():
    with pytest.raises(CanvasOpError):
        validate_graph([
            {"id": "a", "type": "image_input", "x": 0, "y": 0, "data": {}},
            {"id": "a", "type": "gpt_image", "x": 0, "y": 0, "data": {}},
        ], [])
