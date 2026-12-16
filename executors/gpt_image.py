"""gpt_image 执行器：参考图 + prompt → PNG。

按模型分派 adapter（注册表），新增模型只需注册一个 async adapter；
执行器本身不感知具体渠道细节。各 RH 异步模型均支持进程重启后续跑。
"""
import logging
from typing import Awaitable, Callable

import config
from clients import gpt_image, rh_image
from storage import storage

from node_types import GptImageInput, NodeOutput
from executors._helpers import make_rh_progress_cb

logger = logging.getLogger("executors.gpt_image")

ProgressCb = Callable[[int], None]
SubmittedCb = Callable[[str], None]
Adapter = Callable[[GptImageInput, ProgressCb, SubmittedCb], Awaitable[bytes]]


# ───────────────────────── 工具 ─────────────────────────

def _default_prompt(input: GptImageInput) -> str:
    prompt = input.prompt
    if len(prompt) >= 5:
        return prompt
    if input.model in ("rh_gpt_image_i2i", "midjourney_v7", "krea2") and not (input.image1 or input.image2):
        return "生成高质量商业海报图像，画面精致，细节丰富。"
    return "基于参考图生成高质量图像，保持人物特征。"


async def _download(url: str) -> bytes:
    return await storage.download(url)


def _require_image(input: GptImageInput) -> None:
    if not input.image1:
        raise ValueError("gpt_image 节点缺少输入图片（请连线 image_input 或上游节点）")


# ───────────────────────── 同步渠道 ─────────────────────────

async def _sync_adapter(input: GptImageInput, on_progress: ProgressCb,
                        _submitted: SubmittedCb) -> bytes:
    """gpt-image-2 同步渠道（generations / mask / hair / clothing / edit）。"""
    size = input.size or input.resolution or config.GPT_IMAGE_SIZE
    ref_url = input.image1
    on_progress(15)

    # 无参考图 → 文生图
    if not ref_url:
        on_progress(25)
        png = await gpt_image.generate_image(
            input.prompt or "生成高质量商业海报图像，画面精致，细节丰富。",
            size=size,
        )
        on_progress(90)
        return png

    ref_bytes = await _download(ref_url)

    mask_bytes = None
    if input.mask_url:
        on_progress(20)
        mask_bytes = await _download(input.mask_url)

    on_progress(25)
    if mask_bytes:
        png = await gpt_image.edit_image(
            ref_bytes,
            input.prompt or "在遮罩区域重新生成，保持自然过渡",
            mask_bytes=mask_bytes, size=size,
        )
    elif input.hair_url or input.clothing_url:
        hair_bytes = await _download(input.hair_url) if input.hair_url else None
        clothing_bytes = await _download(input.clothing_url) if input.clothing_url else None
        on_progress(35)
        png = await gpt_image.generate_character(
            ref_bytes, hair_bytes, input.makeup, clothing_bytes, size=size
        )
    else:
        png = await gpt_image.edit_image(
            ref_bytes,
            input.prompt or "基于参考图生成高质量图像，保持人物特征，画面精致。",
            size=size,
        )
    on_progress(90)
    return png


# ───────────────────────── RunningHub 异步渠道 ─────────────────────────

async def _rh_gpt_image_i2i(input: GptImageInput, on_progress: ProgressCb,
                            submitted: SubmittedCb) -> bytes:
    prompt = _default_prompt(input)
    cb = make_rh_progress_cb(on_progress)
    primary_url = input.image1 or input.image2
    if primary_url:
        ref_bytes = await _download(primary_url)
        img2_bytes = None
        if input.image1 and input.image2:
            img2_bytes = await _download(input.image2)
        return await rh_image.rh_gpt_image_i2i(
            ref_bytes, img2_bytes, prompt, input.aspect_ratio, input.resolution,
            on_progress=cb, on_submitted=submitted,
        )
    return await rh_image.rh_gpt_image_t2i(
        prompt, input.aspect_ratio, input.resolution,
        on_progress=cb, on_submitted=submitted,
    )


async def _rh_gpt_image_official(input: GptImageInput, on_progress: ProgressCb,
                                 submitted: SubmittedCb) -> bytes:
    prompt = _default_prompt(input)
    cb = make_rh_progress_cb(on_progress)
    if input.image1:
        image_bytes_list = [await _download(input.image1)]
        for u in (input.image2, input.image3_url, input.image4_url,
                  input.hair_url, input.clothing_url):
            if u:
                image_bytes_list.append(await _download(u))
        return await rh_image.rh_gpt_image_official(
            image_bytes_list, prompt, input.aspect_ratio,
            input.resolution, input.quality,
            on_progress=cb, on_submitted=submitted,
        )
    return await rh_image.rh_gpt_image_official_t2i(
        prompt, input.aspect_ratio, input.resolution, input.quality,
        on_progress=cb, on_submitted=submitted,
    )


async def _nano_banana_pro(input: GptImageInput, on_progress: ProgressCb,
                           submitted: SubmittedCb) -> bytes:
    _require_image(input)
    prompt = _default_prompt(input)
    cb = make_rh_progress_cb(on_progress)
    ref_bytes = await _download(input.image1)
    return await rh_image.nano_banana_pro(
        ref_bytes, prompt, input.aspect_ratio, input.resolution,
        on_progress=cb, on_submitted=submitted,
    )


async def _nano_banana_2(input: GptImageInput, on_progress: ProgressCb,
                         submitted: SubmittedCb) -> bytes:
    _require_image(input)
    prompt = _default_prompt(input)
    cb = make_rh_progress_cb(on_progress)
    images = [await _download(input.image1)]
    for u in (input.image2, input.image3_url, input.image4_url,
              input.hair_url, input.clothing_url)[:3]:
        if u:
            images.append(await _download(u))
    return await rh_image.nano_banana_2(
        images, prompt, input.aspect_ratio, input.resolution,
        on_progress=cb, on_submitted=submitted,
    )


async def _flux_klein_9b(input: GptImageInput, on_progress: ProgressCb,
                         submitted: SubmittedCb) -> bytes:
    _require_image(input)
    prompt = _default_prompt(input)
    cb = make_rh_progress_cb(on_progress)
    ref_bytes = await _download(input.image1)
    return await rh_image.flux_klein_9b_edit(
        ref_bytes, prompt, input.aspect_ratio,
        on_progress=cb, on_submitted=submitted,
    )


async def _seedream(model: str) -> Adapter:
    async def adapter(input: GptImageInput, on_progress: ProgressCb,
                      submitted: SubmittedCb) -> bytes:
        _require_image(input)
        prompt = _default_prompt(input)
        cb = make_rh_progress_cb(on_progress)
        image_bytes_list = [await _download(input.image1)]
        for u in (input.image2, input.image3_url, input.image4_url,
                  input.hair_url, input.clothing_url):
            if u:
                image_bytes_list.append(await _download(u))
        fn = (rh_image.seedream_v4_i2i if model == "seedream_v4"
              else rh_image.seedream_v5_lite_i2i)
        return await fn(
            image_bytes_list, prompt, input.resolution,
            on_progress=cb, on_submitted=submitted,
        )
    return adapter


async def _midjourney_v7(input: GptImageInput, on_progress: ProgressCb,
                         submitted: SubmittedCb) -> bytes:
    prompt = _default_prompt(input)
    cb = make_rh_progress_cb(on_progress)
    return await rh_image.mj_v7_t2i(
        prompt, input.aspect_ratio, input.mj_version,
        on_progress=cb, on_submitted=submitted,
    )


async def _flux2(input: GptImageInput, on_progress: ProgressCb,
                 submitted: SubmittedCb) -> bytes:
    _require_image(input)
    prompt = _default_prompt(input)
    cb = make_rh_progress_cb(on_progress)
    ref_bytes = await _download(input.image1)
    return await rh_image.flux2_i2i(
        ref_bytes, prompt, input.aspect_ratio,
        on_progress=cb, on_submitted=submitted,
    )


async def _krea2(input: GptImageInput, on_progress: ProgressCb,
                 submitted: SubmittedCb) -> bytes:
    prompt = _default_prompt(input)
    cb = make_rh_progress_cb(on_progress)
    return await rh_image.krea2_t2i(
        prompt, input.aspect_ratio,
        on_progress=cb, on_submitted=submitted,
    )


async def _build_adapters() -> dict[str, Adapter]:
    return {
        "gpt-image-2": _sync_adapter,
        "rh_gpt_image_i2i": _rh_gpt_image_i2i,
        "rh_gpt_image_official": _rh_gpt_image_official,
        "nano_banana_pro": _nano_banana_pro,
        "nano_banana_2": _nano_banana_2,
        "flux_klein_9b": _flux_klein_9b,
        "seedream_v4": await _seedream("seedream_v4"),
        "seedream_v5_lite": await _seedream("seedream_v5_lite"),
        "midjourney_v7": _midjourney_v7,
        "flux2": _flux2,
        "krea2": _krea2,
    }


_ADAPTERS: dict[str, Adapter] | None = None


async def _get_adapters() -> dict[str, Adapter]:
    global _ADAPTERS
    if _ADAPTERS is None:
        _ADAPTERS = await _build_adapters()
    return _ADAPTERS


async def execute(input: GptImageInput, on_progress: Callable[[int], None],
                  on_submitted: Callable[[str], None] | None = None) -> NodeOutput:
    logger.info("exec_gpt_image model=%s", input.model)
    adapters = await _get_adapters()
    adapter = adapters.get(input.model)
    if adapter is None:
        raise ValueError(f"gpt_image 节点未知模型: {input.model}")

    submitted = on_submitted or (lambda _tid: None)
    on_progress(10)
    png_bytes = await adapter(input, on_progress, submitted)
    url = await storage.save(png_bytes, "png")
    on_progress(95)
    return NodeOutput(image_url=url)


async def resume(external_task_id: str, channel: str,
                 on_progress: Callable[[int], None]) -> NodeOutput:
    """进程重启后续跑 RunningHub 图片任务。

    channel 记录节点使用的模型（仅用于日志），结果统一走 query_task 轮询。
    """
    if not config.RUNNINGHUB_API_KEY:
        raise ValueError("未配置 RUNNINGHUB_API_KEY，请在 .env 中设置")
    logger.info("resume gpt_image task=%s model=%s", external_task_id, channel)
    cb = make_rh_progress_cb(on_progress, queued_pct=30)
    on_progress(25)
    png_bytes = await rh_image._poll_task(
        external_task_id, cb,
        config.RH_IMAGE_POLL_TIMEOUT, config.RH_IMAGE_POLL_INTERVAL,
        rh_image._download_first_image,
    )
    url = await storage.save(png_bytes, "png")
    on_progress(95)
    return NodeOutput(image_url=url)
