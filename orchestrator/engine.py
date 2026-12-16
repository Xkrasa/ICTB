"""Phase 2 DAG 画布编排引擎：execute_canvas / 级联 / 批准。"""
import asyncio
import logging
import time
import uuid
from collections import defaultdict

import config
from node_types import NodeOutput
from models_catalog import resume_channel
from port_resolver import PortResolver
from executors import NODE_EXECUTORS as _NODE_EXECUTORS
from utils import redact_text
from ._shared import SEM, _background_tasks, classify_error, _record_image_size, logger
from .registry import registry

def _restore_from_node_data(rec: dict, node: dict) -> None:
    """从画布节点的 node.data 恢复历史产物到 registry 记录。

    当 registry 中无旧记录（首次运行/重启丢失）时，用前端 autoSave
    持久化在 node.data 里的产物 URL 恢复，使级联注入能正常工作。
    """
    data = node.get("data", {})
    has_output = False
    for field in ("image_url", "video_url", "mask_url"):
        url = data.get(field)
        if url and not rec.get(field):
            rec[field] = url
            has_output = True
    if has_output:
        rec["status"] = "success"
        rec["progress"] = 100


def _decrement_downstream_remaining(
    canvas_id: str, upstream_id: str, adj: dict
) -> None:
    """非 run_set 的已成功上游：减少下游 remaining 计数。

    原 _inject_upstream_to_downstreams 的入度减少职责。产物注入由
    PortResolver 在执行时从 registry 读取，不再预注入到 node.data。
    """
    ctx = _canvas_contexts.get(canvas_id)
    if ctx is None:
        return
    for downstream in adj.get(upstream_id, []):
        ctx["remaining"][downstream] -= 1


def _new_node_record(canvas_id: str, node_id: str, node_type: str,
                     node_data: dict | None = None) -> dict:
    now = time.time()
    return {
        "task_id": None,          # 运行时才创建
        "run_token": uuid.uuid4().hex,  # 防止旧任务写回覆盖新一轮结果
        "canvas_id": canvas_id,
        "node_id": node_id,
        "node_type": node_type,
        "status": "idle",         # idle → pending → running → success / failed / blocked / cancelled
        "progress": 0,
        "image_url": None,        # 节点产出的图片 URL
        "video_url": None,        # 节点产出的视频 URL
        "mask_url": None,         # 节点产出的遮罩 URL
        "error": None,
        "external_task_id": None, # RH 等外部任务 ID（续跑用）
        # 续跑所需的渠道/模型信息（seedance=channel，gpt_image=model，remove_bg=固定值）
        "channel": resume_channel(node_type, node_data or {}),
        "created_at": now,
        "updated_at": now,
    }


def execute_canvas(
    canvas_id: str, nodes: list, connections: list,
    run_node_ids: list | None = None, approval_mode: bool = False
) -> dict:
    """解析 DAG 并启动入度为 0 的节点，返回 {node_id: status} 映射。

    级联执行：上游 success → 自动触发下游；上游 failed → 下游标记 blocked。

    run_node_ids: 本次要运行的节点 ID 列表。
    - 列表内的节点：创建新记录（重置状态），会重新执行。
    - 列表外的节点：保留 registry 旧记录（含历史产物），供级联注入。
    - 为 None 或空：运行全部节点（向后兼容）。

    approval_mode: 是否开启批准模式。开启后 AI 生成节点（gpt_image/seedance_video）
    成功后进入 awaiting_approval 状态，需用户手动批准才继续下游。
    """
    logger.info("execute_canvas %s nodes=%d run_node_ids=%s", canvas_id, len(nodes), run_node_ids)
    node_map = {n["id"]: n for n in nodes}

    # 构建 DAG
    adj: dict[str, list[str]] = defaultdict(list)   # from -> [to...]
    conn_map: dict[tuple[str, str], list[dict]] = defaultdict(list)  # (from, to) -> [conn...]
    in_degree: dict[str, int] = {nid: 0 for nid in node_map}
    for conn in connections:
        src, dst = conn["from"], conn["to"]
        adj[src].append(dst)
        conn_map[(src, dst)].append(conn)
        in_degree[dst] += 1

    # 注册节点：区分「本次运行」与「保留历史」
    run_set = set(run_node_ids) if run_node_ids else set(node_map.keys())
    for nid, node in node_map.items():
        key = f"{canvas_id}:{nid}"
        if nid in run_set:
            # 本次要运行的节点：取消旧任务并创建新记录（重置状态，清空产物）
            old_task = _node_tasks.pop(key, None)
            if old_task is not None and not old_task.done():
                old_task.cancel()
            registry.set(
                key,
                _new_node_record(canvas_id, nid, node.get("type", "unknown"), node.get("data", {})),
            )
        else:
            # 不在本次运行集合中的节点：保留旧记录（含历史产物）
            rec = registry.get(key)
            if rec is not None:
                # 旧记录存在：保留产物
                rec["task_id"] = None
                rec["error"] = None
                rec["progress"] = 0
                # 有产物的节点保持 success 状态（供 PortResolver 执行时读取上游产物）
                has_output = rec.get("image_url") or rec.get("video_url") or rec.get("mask_url")
                if has_output:
                    rec["status"] = "success"
                    rec["progress"] = 100
                else:
                    rec["status"] = "idle"
                    # 旧记录无产物：尝试从 node.data 恢复
                    _restore_from_node_data(rec, node)
                # 兼容旧记录缺少 channel
                if not rec.get("channel"):
                    rec["channel"] = resume_channel(rec.get("node_type", ""), node.get("data", {}))
            else:
                # 旧记录不存在（首次/重启丢失）：从 node.data 恢复产物
                rec = _new_node_record(canvas_id, nid, node.get("type", "unknown"), node.get("data", {}))
                _restore_from_node_data(rec, node)
                registry.set(key, rec)

    # 存储画布上下文（供级联回调使用）
    _canvas_contexts[canvas_id] = {
        "node_map": node_map,
        "adj": adj,
        "conn_map": conn_map,
        "in_degree": in_degree,
        "remaining": dict(in_degree),
        "approval_mode": approval_mode,
    }

    # 对不在 run_set 中的已成功上游：减少下游 remaining
    # （产物注入由 PortResolver 在执行时从 registry 读取，不再预注入 node.data）
    for nid in node_map:
        if nid in run_set:
            continue
        rec = registry.get(f"{canvas_id}:{nid}")
        if rec and rec.get("status") == "success":
            _decrement_downstream_remaining(canvas_id, nid, adj)

    # 启动 run_set 内 remaining 已归零的节点
    for nid in run_set:
        if _canvas_contexts[canvas_id]["remaining"][nid] == 0:
            _start_node(canvas_id, nid)

    return {nid: registry.get(f"{canvas_id}:{nid}")["status"] for nid in node_map}


_canvas_contexts: dict = {}  # canvas_id -> {node_map, adj, in_degree, remaining}
_node_tasks: dict[str, asyncio.Task] = {}  # "{canvas_id}:{node_id}" -> running asyncio.Task


async def _fake_execute(node_type: str, input_obj, on_progress) -> NodeOutput:
    """FAKE_GENERATION 模式下的本地占位产物（不访问外部 AI 服务）。"""
    if node_type == "gpt_image":
        if not (getattr(input_obj, "image1", None) or getattr(input_obj, "image2", None)):
            raise ValueError("gpt_image 节点缺少输入图片（请连线 image_input 或上游节点）")
    if node_type == "remove_bg" and not getattr(input_obj, "image", None):
        raise ValueError("remove_bg 节点缺少输入图片")
    on_progress(50)
    if node_type == "seedance_video":
        on_progress(100)
        return NodeOutput(video_url="/assets/fake_video.mp4")
    try:
        from PIL import Image
        from storage import storage
        buf = __import__("io").BytesIO()
        Image.new("RGBA", (256, 256), (40, 160, 220, 255) if node_type == "gpt_image" else (0, 0, 0, 0)).save(buf, format="PNG")
        url = await storage.save(buf.getvalue(), "png")
    except Exception:  # noqa: BLE001
        url = "/assets/fake.png"
    on_progress(90)
    return NodeOutput(image_url=url)


def _update_if_current(canvas_id: str, node_id: str, run_token: str, **fields) -> None:
    """仅当记录仍属于当前运行轮次时写回，避免被取消/重跑的旧任务覆盖新状态。"""
    key = f"{canvas_id}:{node_id}"
    rec = registry.get(key)
    if rec is None or rec.get("run_token") != run_token:
        return
    registry.update(key, **fields)


def _gather_upstream(canvas_id: str, node_id: str, ctx) -> tuple[list, list]:
    """从 canvas context 收集本节点的上游 registry 记录 + 连到本节点的连线。"""
    if not ctx or "conn_map" not in ctx:
        return [], []
    conn_map = ctx.get("conn_map", {})
    conns = []
    upstream_ids = set()
    for (frm, to), cl in conn_map.items():
        if to == node_id:
            conns.extend(cl)
            upstream_ids.add(frm)
    upstream_recs = []
    for uid in upstream_ids:
        rec = registry.get(f"{canvas_id}:{uid}")
        if rec:
            upstream_recs.append(rec)
    return upstream_recs, conns


def _spawn_node_task(canvas_id: str, node_id: str, coro) -> asyncio.Task:
    key = f"{canvas_id}:{node_id}"
    t = asyncio.create_task(coro)
    _node_tasks[key] = t
    _background_tasks.add(t)

    def _cleanup(task: asyncio.Task) -> None:
        _background_tasks.discard(task)
        if _node_tasks.get(key) is task:
            _node_tasks.pop(key, None)

    t.add_done_callback(_cleanup)
    return t


def _start_node(canvas_id: str, node_id: str) -> None:
    """创建 task 并启动节点执行。PortResolver 在 _run_node 内解析上游注入。"""
    ctx = _canvas_contexts.get(canvas_id)
    if ctx is None:
        # 重启后上下文丢失：直接执行（无级联，PortResolver 无上游可注入）
        rec = registry.get(f"{canvas_id}:{node_id}")
        if rec is None or rec["status"] in ("success", "failed", "blocked", "interrupted", "cancelled"):
            return
        node_type = rec.get("node_type", "unknown")
        upstream_url = registry.find_canvas_image_url(canvas_id, node_id)
        if not upstream_url:
            return  # 无法获取上游产出，放弃
        # 构造最小 node（重启兜底：上游产物作为 image_url）
        node = {"id": node_id, "type": node_type, "data": {"image_url": upstream_url}}
        task_id = uuid.uuid4().hex
        token = rec.get("run_token") or uuid.uuid4().hex
        rec["task_id"] = task_id
        rec["run_token"] = token
        rec["status"] = "pending"
        rec["progress"] = 0
        rec["error"] = None
        _spawn_node_task(
            canvas_id, node_id,
            _run_node(canvas_id, node_id, task_id, token, node_type, node, []),
        )
        return

    node = ctx["node_map"].get(node_id)
    if node is None:
        return
    task_id = uuid.uuid4().hex
    rec = registry.get(f"{canvas_id}:{node_id}")
    if rec is None:
        return
    token = rec.get("run_token") or uuid.uuid4().hex
    rec["task_id"] = task_id
    rec["run_token"] = token
    rec["status"] = "pending"
    rec["progress"] = 0
    rec["error"] = None
    ctx.setdefault("running_tokens", {})[node_id] = token
    _spawn_node_task(
        canvas_id, node_id,
        _run_node(canvas_id, node_id, task_id, token, node.get("type"), node, ctx),
    )


async def _run_node(canvas_id: str, node_id: str, task_id: str, run_token: str,
                    node_type: str, node: dict, ctx) -> None:
    """共享并发闸执行节点；PortResolver 解析输入 → 执行器返回产物 → 引擎写 registry。"""
    key = f"{canvas_id}:{node_id}"
    try:
        async with SEM:
            _update_if_current(canvas_id, node_id, run_token, status="running", progress=0)
            executor = _NODE_EXECUTORS.get(node_type)
            if executor is None:
                raise ValueError(f"未知节点类型: {node_type}")
            # PortResolver：从上游记录 + 连线产出类型化 input
            upstream_recs, conns = _gather_upstream(canvas_id, node_id, ctx)
            input_obj = PortResolver.resolve(node, upstream_recs, conns)

            # 进度回调 + external_task_id 回调（执行器不碰 registry）
            def on_progress(p):
                _update_if_current(canvas_id, node_id, run_token, progress=p)

            def on_submitted(tid):
                _update_if_current(canvas_id, node_id, run_token, external_task_id=tid)

            if config.FAKE_GENERATION and node_type in ("gpt_image", "remove_bg", "seedance_video"):
                out: NodeOutput = await _fake_execute(node_type, input_obj, on_progress)
            else:
                out = await executor(input_obj, on_progress, on_submitted)

        # 本轮已被取消/重跑覆盖：丢弃旧结果
        rec = registry.get(key)
        if rec is None or rec.get("run_token") != run_token:
            return

        # 引擎写产物到 registry
        asset_updates = {}
        if out.image_url: asset_updates["image_url"] = out.image_url
        if out.video_url: asset_updates["video_url"] = out.video_url
        if out.mask_url:  asset_updates["mask_url"] = out.mask_url
        if asset_updates:
            registry.update(key, **asset_updates)
        if out.image_url:
            await _record_image_size(canvas_id, node_id, out.image_url)

        rec = registry.get(key)
        if rec is None or rec.get("run_token") != run_token:
            return

        # 批准模式：AI 生成节点成功后暂停，等待用户审批
        if isinstance(ctx, dict) and ctx.get("approval_mode") and node_type in ("gpt_image", "seedance_video"):
            registry.update(key, status="awaiting_approval", progress=100, error=None)
            logger.info("node %s:%s awaiting approval", canvas_id, node_id)
            return

        registry.update(key, status="success", progress=100)
        logger.info("node %s:%s success", canvas_id, node_id)
        _schedule_cascade(canvas_id, node_id, success=True)
    except asyncio.CancelledError:
        rec = registry.get(key)
        if rec is not None and rec.get("run_token") == run_token and rec.get("status") in ("pending", "running", "awaiting_approval"):
            registry.update(key, status="cancelled", error="任务已取消")
            logger.info("node %s:%s cancelled", canvas_id, node_id)
            _schedule_cascade(canvas_id, node_id, success=False)
        return
    except Exception as e:  # noqa: BLE001
        err_msg = redact_text(str(e))
        err_info = classify_error(err_msg)
        _update_if_current(
            canvas_id, node_id, run_token,
            status="failed", error=f"[{err_info['code']}] {err_info['label']}: {err_msg}",
        )
        logger.error("node %s:%s failed: %s", canvas_id, node_id, err_msg)
        _schedule_cascade(canvas_id, node_id, success=False)


def cancel_node(canvas_id: str, node_id: str) -> dict:
    """取消运行中的节点任务（本地协程取消；外部 RH 任务仍可能继续执行）。"""
    key = f"{canvas_id}:{node_id}"
    rec = registry.get(key)
    if rec is None:
        raise ValueError("节点不存在")
    status = rec.get("status")
    if status == "cancelled":
        return {"node_id": node_id, "status": "cancelled"}
    if status not in ("pending", "running", "awaiting_approval"):
        raise ValueError(f"节点状态为 {status}，无法取消")
    registry.update(key, status="cancelled", error="任务已取消")
    task = _node_tasks.get(key)
    if task is not None and not task.done():
        task.cancel()
    _schedule_cascade(canvas_id, node_id, success=False)
    logger.info("cancelled node %s:%s", canvas_id, node_id)
    return {"node_id": node_id, "status": "cancelled"}


def cancel_canvas(canvas_id: str) -> dict:
    """取消某画布下全部运行中/排队节点。"""
    prefix = f"{canvas_id}:"
    cancelled = []
    for key, rec in list(registry._tasks.items()):
        if not key.startswith(prefix):
            continue
        if rec.get("status") in ("pending", "running", "awaiting_approval"):
            node_id = key[len(prefix):]
            try:
                cancel_node(canvas_id, node_id)
                cancelled.append(node_id)
            except ValueError:
                continue
    return {"canvas_id": canvas_id, "cancelled": cancelled, "count": len(cancelled)}


def approve_node(canvas_id: str, node_id: str) -> dict:
    """批准模式：将通过审核的节点标记为 success 并继续级联下游。"""
    key = f"{canvas_id}:{node_id}"
    rec = registry.get(key)
    if rec is None:
        raise ValueError("节点不存在")
    if rec.get("status") != "awaiting_approval":
        raise ValueError(f"节点状态为 {rec.get('status')}，不是待批准状态")
    registry.update(key, status="success", error=None)
    logger.info("node %s:%s approved", canvas_id, node_id)
    _schedule_cascade(canvas_id, node_id, success=True)
    return {"node_id": node_id, "status": "success"}


def reject_node(canvas_id: str, node_id: str) -> dict:
    """批准模式：拒绝节点产出，标记 failed 并阻断下游。"""
    key = f"{canvas_id}:{node_id}"
    rec = registry.get(key)
    if rec is None:
        raise ValueError("节点不存在")
    if rec.get("status") != "awaiting_approval":
        raise ValueError(f"节点状态为 {rec.get('status')}，不是待批准状态")
    registry.update(key, status="failed", error="用户拒绝该生成结果")
    logger.info("node %s:%s rejected", canvas_id, node_id)
    _schedule_cascade(canvas_id, node_id, success=False)
    return {"node_id": node_id, "status": "failed"}


def _schedule_cascade(canvas_id: str, node_id: str, success: bool) -> None:
    """上游完成后：成功→减少下游入度并触发入度为 0 的；失败→下游标记 blocked。

    产物注入由 PortResolver 在 _run_node 执行时从 registry 读取，这里只管
    入度计数 + 触发（原注入逻辑已删除）。
    """
    ctx = _canvas_contexts.get(canvas_id)
    if ctx is None:
        return

    for downstream in ctx["adj"].get(node_id, []):
        if not success:
            # 上游失败，下游标记 blocked
            rec = registry.get(f"{canvas_id}:{downstream}")
            if rec is not None and rec["status"] == "idle":
                rec["status"] = "blocked"
                rec["error"] = f"上游节点 {node_id} 失败，已阻断"
                # 递归阻断更下游
                _schedule_cascade(canvas_id, downstream, success=False)
            continue

        ctx["remaining"][downstream] -= 1
        if ctx["remaining"][downstream] == 0:
            _start_node(canvas_id, downstream)


# ───────────────────────── 进程重启后续跑 ──────────────────────────

_RESUMEABLE_NODE_TYPES = {"seedance_video", "gpt_image", "remove_bg"}


def _can_resume(rec: dict) -> bool:
    if not rec.get("external_task_id"):
        return False
    node_type = rec.get("node_type", "")
    if node_type == "seedance_video":
        return True
    if node_type == "remove_bg":
        return True
    if node_type == "gpt_image":
        from models_catalog import is_rh_async_image_model
        return is_rh_async_image_model(rec.get("channel", ""))
    return False


def _resume_node(canvas_id: str, node_id: str, rec: dict) -> asyncio.Task:
    """恢复单个已提交外部任务但进程重启丢失的节点执行，返回后台任务。"""
    node_type = rec.get("node_type", "unknown")
    external_task_id = rec.get("external_task_id")
    key = f"{canvas_id}:{node_id}"
    run_token = rec.get("run_token") or uuid.uuid4().hex
    rec["run_token"] = run_token
    channel = rec.get("channel", "")

    async def _run_resume() -> None:
        try:
            from executors import NODE_EXECUTORS
            executor = NODE_EXECUTORS.get(node_type)
            if executor is None:
                raise ValueError(f"未知节点类型: {node_type}")
            resume_fn = getattr(executor, "resume", None)
            if resume_fn is None:
                raise ValueError(f"节点 {node_type} 不支持续跑")

            def on_progress(p: int) -> None:
                _update_if_current(canvas_id, node_id, run_token, progress=p)

            out = await resume_fn(external_task_id, channel, on_progress)
            asset_updates = {}
            if out.image_url: asset_updates["image_url"] = out.image_url
            if out.video_url: asset_updates["video_url"] = out.video_url
            if out.mask_url:  asset_updates["mask_url"] = out.mask_url
            if asset_updates:
                _update_if_current(canvas_id, node_id, run_token, **asset_updates)
            _update_if_current(canvas_id, node_id, run_token,
                               status="success", progress=100, error=None)
            logger.info("resumed node %s:%s success", canvas_id, node_id)
        except asyncio.CancelledError:
            _update_if_current(canvas_id, node_id, run_token,
                               status="cancelled", error="任务已取消")
            return
        except Exception as e:  # noqa: BLE001
            err_msg = redact_text(str(e))
            err_info = classify_error(err_msg)
            _update_if_current(
                canvas_id, node_id, run_token,
                status="failed", error=f"[{err_info['code']}] {err_info['label']}: {err_msg}",
            )
            logger.error("resumed node %s:%s failed: %s", canvas_id, node_id, err_msg)

    registry.update(key, status="running", error=None)
    return _spawn_node_task(canvas_id, node_id, _run_resume())


async def resume_interrupted_nodes() -> list[asyncio.Task]:
    """启动时扫描 registry：可续跑的外部任务继续查询，其余未完成任务标记 interrupted。

    恢复条件：status in (running, pending) 且节点类型支持续跑且已记录 external_task_id。
    返回创建的后台任务列表，调用方（lifespan）可后台 gather。
    """
    tasks = []
    interrupted = 0
    for key, rec in list(registry._tasks.items()):
        if ":" not in key:
            continue
        canvas_id, node_id = key.split(":", 1)
        status = rec.get("status")
        if status not in ("running", "pending"):
            continue
        if _can_resume(rec):
            tasks.append(_resume_node(canvas_id, node_id, rec))
        else:
            registry.update(key, status="interrupted", error="服务重启，任务已中断，请重试")
            interrupted += 1
    if tasks:
        logger.info("resumed %d interrupted nodes", len(tasks))
    if interrupted:
        logger.warning("marked %d unfinished node(s) as interrupted after restart", interrupted)
    return tasks
