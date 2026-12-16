"""通用工具：目录/原子写、JSON 读写、日志脱敏。

统一文件持久化入口，避免各处直接 write_text 造成半写文件，并屏蔽日志中的密钥与内联媒体数据。
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
import uuid
from pathlib import Path
from typing import Any


# ───────────────────────── 目录与原子写 ─────────────────────────

def ensure_dir(path: str | os.PathLike) -> Path:
    """创建目录（幂等）。不依赖 Path.mkdir(exist_ok=True)，兼容受限运行环境。"""
    p = Path(path)
    if not p.is_dir():
        os.makedirs(p, exist_ok=True)
    return p


def _tmp_sibling(path: Path) -> Path:
    return path.with_name(f".{path.name}.{uuid.uuid4().hex[:8]}.tmp")


def atomic_write_bytes(path: str | os.PathLike, data: bytes) -> None:
    """先写临时文件再原子替换，避免进程中断留下半截文件。"""
    target = Path(path)
    ensure_dir(target.parent)
    tmp = _tmp_sibling(target)
    try:
        with open(tmp, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, target)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def atomic_write_text(path: str | os.PathLike, text: str, encoding: str = "utf-8") -> None:
    atomic_write_bytes(path, text.encode(encoding))


def atomic_write_json(path: str | os.PathLike, data: Any, indent: int = 2) -> None:
    atomic_write_text(path, json.dumps(data, ensure_ascii=False, indent=indent))


def read_json(path: str | os.PathLike, default: Any = None, *, retries: int = 3) -> Any:
    """读取 JSON；损坏/缺失返回 default。读取失败（并发替换瞬间）做少量重试。"""
    p = Path(path)
    last_err: Exception | None = None
    for _ in range(retries):
        try:
            with open(p, "r", encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError:
            return default
        except (json.JSONDecodeError, OSError) as e:
            last_err = e
            time.sleep(0.01)
    logging.getLogger("utils").warning("读取 JSON 失败 %s: %s", p, last_err)
    return default


# ───────────────────────── 日志脱敏 ─────────────────────────

_SECRET_KEY_RE = re.compile(
    r"(api[_-]?key|apikey|authorization|token|secret|cookie|password|set-cookie)",
    re.IGNORECASE,
)
_BEARER_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9._~+/=-]+", re.IGNORECASE)
_DATA_URL_RE = re.compile(r"data:([a-zA-Z0-9.+-]+/[a-zA-Z0-9.+-]+)?;base64,[A-Za-z0-9+/=]{40,}")
_LONG_B64_RE = re.compile(r"\b[A-Za-z0-9+/_-]{120,}={0,2}\b")
_KEY_VALUE_RE = re.compile(
    r"((?:api[_-]?key|token|secret|password|authorization)\s*[=:]\s*)([^\s&'\",;]+)",
    re.IGNORECASE,
)


def _mask_secret_value(value: Any) -> Any:
    if not isinstance(value, str) or not value:
        return value
    if len(value) <= 8:
        return "***"
    return f"{value[:4]}***{value[-2:]}"


def redact_text(text: str) -> str:
    """对字符串中的密钥、Bearer Token、data URL / 长 base64 做脱敏。"""
    if not text:
        return text
    out = _BEARER_RE.sub(lambda m: f"{m.group(1)}***", text)
    out = _DATA_URL_RE.sub(lambda m: f"[data:{m.group(1) or 'media'};base64,***]", out)
    out = _LONG_B64_RE.sub("[base64数据已脱敏]", out)
    out = _KEY_VALUE_RE.sub(lambda m: f"{m.group(1)}***", out)
    return out


def redact_obj(obj: Any, *, depth: int = 0) -> Any:
    """递归脱敏对象（用于上游请求记录/日志参数）。"""
    if depth > 6:
        return "[truncated]"
    if isinstance(obj, dict):
        result: dict = {}
        for k, v in obj.items():
            key = str(k)
            if _SECRET_KEY_RE.search(key):
                result[key] = "***"
            else:
                result[key] = redact_obj(v, depth=depth + 1)
        return result
    if isinstance(obj, (list, tuple)):
        return [redact_obj(v, depth=depth + 1) for v in obj[:200]]
    if isinstance(obj, (bytes, bytearray)):
        return f"[bytes {len(obj)}]"
    if isinstance(obj, str):
        if len(obj) > 4000:
            return redact_text(obj[:4000]) + "…[truncated]"
        return redact_text(obj)
    return obj


class RedactingFilter(logging.Filter):
    """给日志记录中的消息/异常文本套上脱敏规则。"""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            if isinstance(record.msg, str):
                record.msg = redact_text(record.msg)
            if record.args:
                if isinstance(record.args, tuple):
                    record.args = tuple(redact_obj(a) for a in record.args)
                elif isinstance(record.args, dict):
                    record.args = redact_obj(record.args)
        except Exception:  # noqa: BLE001 - 日志脱敏不能反过来影响业务
            pass
        return True


def setup_logging(level: str = "INFO") -> None:
    """配置统一日志格式并安装脱敏过滤器（幂等）。"""
    root = logging.getLogger()
    if not any(isinstance(f, RedactingFilter) for f in root.filters):
        root.addFilter(RedactingFilter())
    if not root.handlers:
        logging.basicConfig(
            level=getattr(logging, level.upper(), logging.INFO),
            format="%(asctime)s %(name)s %(levelname)s %(message)s",
        )
    else:
        root.setLevel(getattr(logging, level.upper(), logging.INFO))
