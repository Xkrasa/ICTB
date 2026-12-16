"""存储 / 归档 / 缩略图 / 设置 / 提示词库 / 模型目录单元测试。"""
import io
import json
import time
import zipfile

import httpx
import pytest
from PIL import Image

import archive_service
import models_catalog
import settings_service
import thumbnail
from prompt_service import PromptService
from utils import redact_text, redact_obj, atomic_write_json, read_json


# ───────────── 通用工具 ─────────────

def test_redaction_hides_secrets():
    text = "Authorization: Bearer sk-abcdef1234567890 api_key=sk-secret123 data:image/png;base64," + "A" * 200
    out = redact_text(text)
    assert "sk-abcdef1234567890" not in out
    assert "sk-secret123" not in out
    assert "A" * 100 not in out
    obj = redact_obj({"api_key": "sk-xx", "nested": {"Authorization": "Bearer abc"}, "prompt": "ok"})
    assert obj["api_key"] == "***"
    assert obj["nested"]["Authorization"] == "***"
    assert obj["prompt"] == "ok"


def test_atomic_json_roundtrip(tmp_path):
    p = tmp_path / "sub" / "data.json"
    atomic_write_json(p, {"中文": [1, 2]})
    assert read_json(p) == {"中文": [1, 2]}
    assert read_json(tmp_path / "missing.json", default={"d": 1}) == {"d": 1}


# ───────────── 模型目录 + 设置 ─────────────

def test_models_catalog_single_source():
    data = models_catalog.list_models()
    assert "gpt-image-2" in data["image"]
    assert set(["official", "low_cost", "first_last_frame", "seedance_2.0", "seedance_2.0_fast", "seedance_2.0_mini"]) <= set(data["video"])
    assert models_catalog.is_rh_async_image_model("nano_banana_pro")
    assert not models_catalog.is_rh_async_image_model("gpt-image-2")
    assert models_catalog.resume_channel("seedance_video", {"channel": "seedance_2.0"}) == "seedance_2.0"
    assert models_catalog.resume_channel("gpt_image", {"model": "flux2"}) == "flux2"
    assert models_catalog.resume_channel("remove_bg", {}) == "remove_bg"


def test_settings_update_validation(tmp_path, monkeypatch):
    monkeypatch.setattr(settings_service, "SETTINGS_PATH", tmp_path / "settings.json")
    assert settings_service.get_settings()["candidates_per_streamer"] == 3
    updated = settings_service.update_settings({"image_model": "nano_banana_pro", "candidates_per_streamer": 5})
    assert updated["image_model"] == "nano_banana_pro"
    assert updated["candidates_per_streamer"] == 5
    with pytest.raises(settings_service.SettingsError):
        settings_service.update_settings({"image_model": "nope"})
    with pytest.raises(settings_service.SettingsError):
        settings_service.update_settings({"unknown": 1})
    with pytest.raises(settings_service.SettingsError):
        settings_service.update_settings({"candidates_per_streamer": 99})


# ───────────── 提示词库 ─────────────

def _prompt_transport():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/banana-prompt-quicker.json"):
            return httpx.Response(200, json=[{
                "id": "p1", "title": "苹果海报", "prompt": "苹果风格海报", "tags": ["海报", "官方"],
                "coverUrl": "https://example.com/a.png", "author": "Official",
            }, {"id": "p2", "title": "无效条目"}])
        if request.url.path.endswith("/empty.json"):
            return httpx.Response(500, text="boom")
        return httpx.Response(404)
    return httpx.MockTransport(handler)


@pytest.mark.asyncio
async def test_prompt_service_fetch_search_cache_and_fallback(tmp_path):
    svc = PromptService(cache_dir=tmp_path, base_url="http://prompt.test/sources",
                        ttl=3600, transport=_prompt_transport())
    res = await svc.fetch_source("banana-prompt-quicker", force=True)
    assert res["refreshed"] is True
    assert res["source"]["item_count"] == 1

    found = svc.search(keyword="苹果")
    assert found["total"] == 1
    item = found["items"][0]
    assert item["title"] == "苹果海报" and item["source_name"] == "Banana Prompt Quicker"
    assert svc.search(keyword="不存在")["total"] == 0
    assert svc.search(tag="海报")["total"] == 1

    # 缓存命中（ttl 内不再请求）
    cached = await svc.fetch_source("banana-prompt-quicker", force=False)
    assert cached["refreshed"] is False

    # 失败来源保留错误，不阻塞其他来源
    svc.add_custom_source("empty", "失败来源", "http://prompt.test/sources/empty.json")
    failed = await svc.fetch_source("empty", force=True)
    assert failed["error"]
    assert svc.search()["total"] == 1  # 仅有 banana 的缓存


def test_prompt_service_custom_sources(tmp_path):
    svc = PromptService(cache_dir=tmp_path, base_url="http://prompt.test/sources")
    svc.add_custom_source("my-src", "内部提示词", "http://intranet/prompts.json", "http://intranet")
    sources = svc.list_sources()
    ids = [s["id"] for s in sources]
    assert "my-src" in ids
    assert len(ids) == 8
    assert len([s for s in sources if not s["built_in"]]) == 1
    with pytest.raises(ValueError):
        svc.add_custom_source("bad id!", "x", "http://x")
    assert svc.remove_custom_source("my-src") is True
    assert svc.remove_custom_source("my-src") is False


# ───────────── 归档 / 清理 / 缩略图 ─────────────

@pytest.mark.asyncio
async def test_canvas_export_import_and_orphan_cleanup(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for d in ("canvases", "templates", "streamers", "materials", "batches", "assets", "runtime"):
        (tmp_path / d).mkdir(exist_ok=True)

    from storage import storage
    asset_url = await storage.save(b"hello-png", "png")
    canvas = {
        "id": "c1", "name": "测试画布", "schemaVersion": 2,
        "nodes": [
            {"id": "img", "type": "image_input", "x": 0, "y": 0, "data": {"image_url": asset_url}},
            {"id": "gen", "type": "gpt_image", "x": 300, "y": 0, "data": {"prompt": "p"}},
        ],
        "connections": [{"id": "e1", "from": "img", "to": "gen"}],
    }
    atomic_write_json(tmp_path / "canvases" / "c1.json", canvas)

    # 一个未被引用的孤儿文件（老文件）
    orphan_url = await storage.save(b"orphan", "png")
    orphan_path = tmp_path / "assets" / orphan_url[len("/assets/"):]
    old = time.time() - 7200
    __import__("os").utime(orphan_path, (old, old))

    zip_bytes, filename = archive_service.export_canvas_zip("c1")
    assert filename.endswith(".zip")
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        names = set(zf.namelist())
        assert {"manifest.json", "canvas.json"} <= names
        assert f"assets/{asset_url[len('/assets/'):]}" in names

    imported = await archive_service.import_canvas_zip(zip_bytes)
    assert imported["id"] != "c1"
    assert imported["nodes"] == 2
    assert imported["assets_imported"] == 1
    new_doc = read_json(tmp_path / "canvases" / f"{imported['id']}.json")
    new_url = new_doc["nodes"][0]["data"]["image_url"]
    assert new_url != asset_url and storage.exists(new_url)

    # 清理：仅孤儿被列入，dry-run 不删除
    res = archive_service.cleanup_orphans(dry_run=True, min_age_hours=1)
    orphan_urls = [o["url"] for o in res["orphans"]]
    assert orphan_url in orphan_urls
    assert orphan_path.exists()
    deleted = archive_service.cleanup_orphans(dry_run=False, min_age_hours=1)
    assert deleted["deleted_count"] == res["orphan_count"]
    assert not orphan_path.exists()
    assert storage.exists(asset_url) and storage.exists(new_url)

    stats = archive_service.workspace_stats()
    assert stats["records"]["canvases"]["files"] == 2
    assert stats["assets"]["files"] >= 2


def test_thumbnail_generation_and_validation(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    from storage import storage
    img = Image.new("RGB", (800, 600), (10, 120, 220))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    url = __import__("asyncio").run(storage.save(buf.getvalue(), "png"))
    path = thumbnail.get_thumbnail(url, 256)
    assert path.is_file()
    with Image.open(path) as out:
        assert max(out.size) <= 256
    # 缓存复用（mtime 不变）
    mtime = path.stat().st_mtime_ns
    assert thumbnail.get_thumbnail(url, 256) == path
    assert path.stat().st_mtime_ns == mtime
    with pytest.raises(ValueError):
        thumbnail.get_thumbnail("https://evil.example/x.png", 256)
    with pytest.raises(FileNotFoundError):
        thumbnail.get_thumbnail("/assets/2026/01/missing.png", 256)
