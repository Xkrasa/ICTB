"""提示词库服务：7 个内置标准 JSON 来源 + 自定义来源，本地缓存与搜索。

来源格式：数组，元素含 id/title/prompt/tags/coverUrl/...（yukkcat/image-prompts 标准）。
网络失败时保留上次成功缓存并记录错误，不阻塞画布主流程。
"""
from __future__ import annotations

import asyncio
import logging
import time
from pathlib import Path
from typing import Any

import httpx

import config
from utils import atomic_write_json, ensure_dir, read_json

logger = logging.getLogger("prompt_service")

PROMPT_DIR = Path("runtime/prompts")
ensure_dir(PROMPT_DIR)
SOURCES_FILE = PROMPT_DIR / "sources.json"


def _preset(source_id: str, name: str, homepage: str) -> dict:
    return {
        "id": source_id,
        "name": name,
        "url": f"{config.PROMPT_SOURCES_BASE_URL}/{source_id}.json",
        "homepage": homepage,
        "built_in": True,
    }


DEFAULT_SOURCES: list[dict] = [
    _preset("banana-prompt-quicker", "Banana Prompt Quicker", "https://glidea.github.io/banana-prompt-quicker/"),
    _preset("davidwu-gpt-image2-prompts", "DavidWu GPT Image 2", "https://github.com/davidwuw0811-boop/awesome-gpt-image2-prompts"),
    _preset("freestylefly-gpt-image-2", "Freestylefly GPT Image 2", "https://github.com/freestylefly/awesome-gpt-image-2"),
    _preset("awesome-gpt-image", "Awesome GPT Image", "https://github.com/ZeroLu/awesome-gpt-image"),
    _preset("awesome-gpt4o-image-prompts", "Awesome GPT-4o", "https://github.com/ImgEdify/Awesome-GPT4o-Image-Prompts"),
    _preset("youmind-gpt-image-2", "YouMind GPT Image 2", "https://github.com/YouMind-OpenLab/awesome-gpt-image-2"),
    _preset("youmind-nano-banana-pro", "YouMind Nano Banana Pro", "https://github.com/YouMind-OpenLab/awesome-nano-banana-pro-prompts"),
]


def _normalize_item(item: dict, source: dict) -> dict | None:
    prompt = str(item.get("prompt") or item.get("content") or "").strip()
    title = str(item.get("title") or "").strip()
    if not prompt:
        return None
    tags = item.get("tags") or []
    if isinstance(tags, str):
        tags = [t.strip() for t in tags.split(",") if t.strip()]
    refs = item.get("referenceImageUrls") or item.get("images") or []
    return {
        "id": str(item.get("id") or f"{source['id']}:{abs(hash(title + prompt))}"),
        "source_id": source["id"],
        "source_name": source["name"],
        "title": title or prompt[:24],
        "prompt": prompt,
        "description": str(item.get("description") or ""),
        "cover_url": item.get("coverUrl") or "",
        "reference_images": [str(u) for u in refs if u][:8],
        "tags": [str(t) for t in tags][:20],
        "author": str(item.get("author") or ""),
        "source_url": str(item.get("sourceUrl") or source.get("homepage") or ""),
        "image_mode": str(item.get("imageMode") or ""),
        "image_model": str(item.get("imageModel") or ""),
    }


class PromptService:
    def __init__(self, cache_dir: Path = PROMPT_DIR,
                 base_url: str | None = None,
                 ttl: float | None = None,
                 transport: httpx.BaseTransport | None = None) -> None:
        self.cache_dir = cache_dir
        ensure_dir(self.cache_dir)
        self.base_url = (base_url or config.PROMPT_SOURCES_BASE_URL).rstrip("/")
        self.ttl = config.PROMPT_CACHE_TTL if ttl is None else ttl
        self.transport = transport
        self.sources_file = self.cache_dir / "sources.json" 
        self._locks: dict[str, asyncio.Lock] = {}
        self._errors: dict[str, str] = {}

    # ───────────── 来源管理 ─────────────

    def _custom_sources(self) -> list[dict]:
        data = read_json(self.sources_file, default=None)
        return list(data) if isinstance(data, list) else []

    def list_sources(self) -> list[dict]:
        builtin = []
        for s in DEFAULT_SOURCES:
            item = dict(s)
            item["url"] = f"{self.base_url}/{s['id']}.json"
            builtin.append(item)
        custom = []
        for s in self._custom_sources():
            if not isinstance(s, dict) or not s.get("id") or not s.get("url"):
                continue
            custom.append({
                "id": str(s["id"]),
                "name": str(s.get("name") or s["id"]),
                "url": str(s["url"]),
                "homepage": str(s.get("homepage") or ""),
                "built_in": False,
            })
        return builtin + custom

    def get_source(self, source_id: str) -> dict | None:
        return next((s for s in self.list_sources() if s["id"] == source_id), None)

    def add_custom_source(self, source_id: str, name: str, url: str, homepage: str = "") -> dict:
        sid = source_id.strip()
        if not sid or not url.strip():
            raise ValueError("source_id 和 url 不能为空")
        if not all(c.isalnum() or c in "-_" for c in sid):
            raise ValueError("source_id 仅支持字母、数字、- 和 _")
        custom = [s for s in self._custom_sources() if isinstance(s, dict) and s.get("id") != sid]
        custom.append({"id": sid, "name": name.strip() or sid, "url": url.strip(), "homepage": homepage.strip()})
        atomic_write_json(self.sources_file, custom)
        return {"id": sid, "name": name.strip() or sid, "url": url.strip(), "homepage": homepage.strip()}

    def remove_custom_source(self, source_id: str) -> bool:
        custom = self._custom_sources()
        kept = [s for s in custom if isinstance(s, dict) and s.get("id") != source_id]
        if len(kept) == len(custom):
            return False
        atomic_write_json(self.sources_file, kept)
        return True

    # ───────────── 缓存与拉取 ─────────────

    def _cache_path(self, source_id: str) -> Path:
        safe = "".join(c for c in source_id if c.isalnum() or c in "-_") or "source"
        return self.cache_dir / f"{safe}.json"

    def _read_cache(self, source_id: str) -> dict | None:
        data = read_json(self._cache_path(source_id), default=None)
        return data if isinstance(data, dict) else None

    def source_meta(self, source: dict) -> dict:
        cache = self._read_cache(source["id"])
        now = time.time()
        fetched_at = cache.get("fetched_at") if cache else None
        stale = fetched_at is None or (now - fetched_at) > self.ttl
        return {
            **{k: source.get(k) for k in ("id", "name", "url", "homepage", "built_in")},
            "item_count": len(cache.get("items", [])) if cache else 0,
            "fetched_at": fetched_at,
            "stale": stale,
            "error": self._errors.get(source["id"]) or (cache.get("error") if cache else None),
        }

    def sources_status(self) -> list[dict]:
        return [self.source_meta(s) for s in self.list_sources()]

    async def fetch_source(self, source_id: str, force: bool = False) -> dict:
        source = self.get_source(source_id)
        if source is None:
            raise KeyError(f"提示词来源不存在: {source_id}")
        lock = self._locks.setdefault(source_id, asyncio.Lock())
        async with lock:
            cache = self._read_cache(source_id)
            if cache and not force and (time.time() - cache.get("fetched_at", 0)) <= self.ttl:
                return {"source": self.source_meta(source), "refreshed": False}

            try:
                async with httpx.AsyncClient(
                    timeout=config.PROMPT_FETCH_TIMEOUT, follow_redirects=True,
                    transport=self.transport,
                ) as client:
                    resp = await client.get(source["url"])
                    resp.raise_for_status()
                    raw = resp.json()
                if not isinstance(raw, list):
                    raw = raw.get("items") or raw.get("prompts") or [] if isinstance(raw, dict) else []
                items = []
                for entry in raw:
                    if isinstance(entry, dict):
                        norm = _normalize_item(entry, source)
                        if norm:
                            items.append(norm)
                payload = {
                    "source_id": source_id,
                    "fetched_at": time.time(),
                    "items": items,
                    "error": None,
                }
                atomic_write_json(self._cache_path(source_id), payload)
                self._errors.pop(source_id, None)
                logger.info("prompt source %s refreshed: %d items", source_id, len(items))
                return {"source": self.source_meta(source), "refreshed": True}
            except Exception as e:  # noqa: BLE001
                msg = f"{type(e).__name__}: {e}"
                self._errors[source_id] = msg
                logger.warning("prompt source %s refresh failed: %s", source_id, msg)
                if cache is not None:
                    # 保留旧缓存，仅记录失败原因
                    cache["error"] = msg
                    atomic_write_json(self._cache_path(source_id), cache)
                return {"source": self.source_meta(source), "refreshed": False, "error": msg}

    async def refresh(self, source_id: str | None = None, force: bool = True) -> dict:
        targets = [source_id] if source_id else [s["id"] for s in self.list_sources()]
        results = await asyncio.gather(
            *(self.fetch_source(tid, force=force) for tid in targets),
            return_exceptions=True,
        )
        summary = []
        for tid, res in zip(targets, results):
            if isinstance(res, Exception):
                summary.append({"id": tid, "error": str(res)})
            else:
                summary.append({
                    "id": tid,
                    "refreshed": res.get("refreshed", False),
                    "error": res.get("error"),
                    "item_count": res["source"]["item_count"],
                })
        return {"sources": summary}

    async def prefetch_stale(self) -> None:
        """后台预热过期缓存（启动时调用，不阻塞主服务；各来源并行拉取）。"""
        stale = [s["id"] for s in self.list_sources() if self.source_meta(s)["stale"]]
        if stale:
            await asyncio.gather(*(self.fetch_source(sid, force=False) for sid in stale),
                                 return_exceptions=True)

    # ───────────── 搜索 ─────────────

    def search(self, keyword: str = "", source_id: str = "", tag: str = "",
               page: int = 1, page_size: int = 24) -> dict:
        page = max(1, int(page or 1))
        page_size = max(1, min(int(page_size or 24), 100))
        kw = keyword.strip().lower()
        tag_needle = tag.strip().lower()
        all_items: list[dict] = []
        for source in self.list_sources():
            if source_id and source["id"] != source_id:
                continue
            cache = self._read_cache(source["id"])
            if not cache:
                continue
            for item in cache.get("items", []):
                if kw and not any(
                    kw in str(item.get(f, "")).lower()
                    for f in ("title", "prompt", "description", "author")
                ) and not any(kw in str(t).lower() for t in item.get("tags", [])):
                    continue
                if tag_needle and not any(tag_needle == str(t).lower() for t in item.get("tags", [])):
                    continue
                all_items.append(item)
        total = len(all_items)
        start = (page - 1) * page_size
        items = all_items[start:start + page_size]
        return {
            "items": items,
            "total": total,
            "page": page,
            "page_size": page_size,
            "has_more": start + page_size < total,
            "sources": self.sources_status(),
        }

    def stats(self) -> dict:
        sources = self.sources_status()
        return {
            "sources": len(sources),
            "cached_sources": sum(1 for s in sources if s["fetched_at"]),
            "items": sum(s["item_count"] for s in sources),
        }


prompt_service = PromptService()
