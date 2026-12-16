"""启动器单元测试：端口分配/命令帮助，以及 Web 模式可启动并提供健康检查。"""
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx

import launcher

ROOT = Path(__file__).resolve().parent.parent


def test_free_port_is_bindable():
    port = launcher._free_port(0)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", port))


def test_launcher_help_mentions_web_and_desktop():
    out = subprocess.run([sys.executable, str(ROOT / "launcher.py"), "--help"],
                         capture_output=True, text=True, timeout=20)
    assert out.returncode == 0
    assert "web" in out.stdout and "desktop" in out.stdout


def test_web_launcher_starts_and_serves_health(tmp_path):
    port = launcher._free_port(0)
    env = dict(os.environ, FAKE_GENERATION="true", PROMPT_PREFETCH="false")
    proc = subprocess.Popen(
        [sys.executable, str(ROOT / "launcher.py"), "web",
         "--host", "127.0.0.1", "--port", str(port),
         "--data-dir", str(tmp_path / "data"), "--log-level", "warning"],
        cwd=str(ROOT), env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.time() + 25
        ok = False
        while time.time() < deadline:
            try:
                r = httpx.get(f"http://127.0.0.1:{port}/health", timeout=1)
                if r.status_code == 200:
                    ok = True
                    break
            except Exception:  # noqa: BLE001
                pass
            time.sleep(0.25)
        assert ok, "launcher web 未能在 25s 内通过健康检查"
        assert httpx.get(f"http://127.0.0.1:{port}/").status_code == 200
        # 数据目录隔离：首次启动自动创建运行目录
        assert (tmp_path / "data" / "runtime").is_dir()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
