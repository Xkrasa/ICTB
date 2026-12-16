"""任务治理回归：取消、幂等、续跑渠道、进程重启状态收尾。"""
import asyncio
import time

import pytest

import orchestrator
from executors import NODE_EXECUTORS
from idempotency import IdempotencyStore
from node_types import NodeOutput
from orchestrator.registry import registry


@pytest.fixture
def clean_registry():
    keys_before = set(registry._tasks.keys())
    yield
    for k in list(registry._tasks.keys()):
        if k not in keys_before:
            del registry._tasks[k]
    for key in list(orchestrator.engine._node_tasks.keys()):
        task = orchestrator.engine._node_tasks.get(key)
        if task and not task.done():
            task.cancel()


@pytest.mark.asyncio
async def test_cancel_running_node_marks_cancelled_and_blocks_downstream(clean_registry, monkeypatch):
    started = asyncio.Event()

    async def slow_executor(input_obj, on_progress, on_submitted=None):
        started.set()
        await asyncio.sleep(30)
        return NodeOutput(image_url="/assets/x.png")

    monkeypatch.setitem(NODE_EXECUTORS, "gpt_image", slow_executor)
    monkeypatch.setitem(NODE_EXECUTORS, "remove_bg", slow_executor)

    canvas_id = "cancel_test_canvas"
    nodes = [
        {"id": "gen", "type": "gpt_image", "x": 0, "y": 0, "data": {"prompt": "hello", "model": "flux2"}},
        {"id": "bg", "type": "remove_bg", "x": 300, "y": 0, "data": {}},
    ]
    conns = [{"id": "e1", "from": "gen", "to": "bg"}]
    orchestrator.execute_canvas(canvas_id, nodes, conns)
    await asyncio.wait_for(started.wait(), timeout=3)

    rec = registry.get(f"{canvas_id}:gen")
    assert rec["status"] == "running"
    assert rec["channel"] == "flux2"

    res = orchestrator.cancel_node(canvas_id, "gen")
    assert res["status"] == "cancelled"
    await asyncio.sleep(0.05)
    assert registry.get(f"{canvas_id}:gen")["status"] == "cancelled"
    assert registry.get(f"{canvas_id}:bg")["status"] == "blocked"

    # 重复取消幂等返回；成功/不存在节点给出明确业务错误
    assert orchestrator.cancel_node(canvas_id, "gen")["status"] == "cancelled"
    registry.set(f"{canvas_id}:done", {"status": "success", "canvas_id": canvas_id, "node_id": "done"})
    with pytest.raises(ValueError, match="无法取消"):
        orchestrator.cancel_node(canvas_id, "done")
    with pytest.raises(ValueError, match="不存在"):
        orchestrator.cancel_node(canvas_id, "ghost")


@pytest.mark.asyncio
async def test_cancel_canvas_cancels_all_running(clean_registry, monkeypatch):
    async def slow_executor(input_obj, on_progress, on_submitted=None):
        await asyncio.sleep(30)
        return NodeOutput(image_url="/assets/x.png")

    monkeypatch.setitem(NODE_EXECUTORS, "gpt_image", slow_executor)
    monkeypatch.setitem(NODE_EXECUTORS, "remove_bg", slow_executor)
    canvas_id = "cancel_all_canvas"
    nodes = [
        {"id": "a", "type": "gpt_image", "x": 0, "y": 0, "data": {"prompt": "x", "model": "flux2"}},
        {"id": "b", "type": "gpt_image", "x": 0, "y": 200, "data": {"prompt": "y", "model": "flux2"}},
    ]
    orchestrator.execute_canvas(canvas_id, nodes, [])
    await asyncio.sleep(0.05)
    res = orchestrator.cancel_canvas(canvas_id)
    assert set(res["cancelled"]) == {"a", "b"}
    assert registry.get(f"{canvas_id}:a")["status"] == "cancelled"
    assert registry.get(f"{canvas_id}:b")["status"] == "cancelled"


def test_idempotency_store_persists_and_expires(tmp_path):
    store = IdempotencyStore(db_path=str(tmp_path / "idem.db"), ttl=3600)
    assert store.get("run", "k1") is None
    store.set("run", "k1", {"fp": "abc", "response": {"id": "1"}})
    assert store.get("run", "k1")["response"]["id"] == "1"
    assert store.get("run", "other") is None
    store.close()
    reopened = IdempotencyStore(db_path=str(tmp_path / "idem.db"), ttl=3600)
    assert reopened.get("run", "k1")["fp"] == "abc"
    reopened._ttl = -1  # 过期
    assert reopened.get("run", "k1") is None
    reopened.close()


@pytest.mark.asyncio
async def test_resume_rh_gpt_image_task(clean_registry, monkeypatch):
    calls = []

    class FakeGpt:
        async def execute(self, *a, **kw):  # pragma: no cover
            return NodeOutput()

        async def resume(self, external_task_id, channel, on_progress):
            calls.append((external_task_id, channel))
            on_progress(70)
            return NodeOutput(image_url="/assets/2026/12/resumed.png")

    monkeypatch.setitem(NODE_EXECUTORS, "gpt_image", FakeGpt())
    registry.set("c_resume:img", {
        "canvas_id": "c_resume", "node_id": "img", "node_type": "gpt_image",
        "channel": "nano_banana_2", "status": "running", "progress": 40,
        "external_task_id": "rh-img-1",
    })
    tasks = await orchestrator.resume_interrupted_nodes()
    assert len(tasks) == 1
    await asyncio.gather(*tasks)
    assert calls == [("rh-img-1", "nano_banana_2")]
    rec = registry.get("c_resume:img")
    assert rec["status"] == "success"
    assert rec["image_url"] == "/assets/2026/12/resumed.png"


@pytest.mark.asyncio
async def test_resume_marks_unresumable_and_handles_sync_model(clean_registry):
    # 同步模型 gpt-image-2 没有外部任务，重启后不应卡 running
    registry.set("c_sync:img", {
        "canvas_id": "c_sync", "node_id": "img", "node_type": "gpt_image",
        "channel": "gpt-image-2", "status": "running", "progress": 30,
        "external_task_id": "should-not-exist",
    })
    tasks = await orchestrator.resume_interrupted_nodes()
    assert tasks == []
    assert registry.get("c_sync:img")["status"] == "interrupted"
    assert "中断" in registry.get("c_sync:img")["error"]
