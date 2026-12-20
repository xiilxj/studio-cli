# -*- coding: utf-8 -*-
"""
Google AI Studio 无头后台 Chrome 守护管理模块
职责：
  1. 检测 9223 调试端口在线状态与当前页面 Targets；
  2. 支持三种启动模式：
     - headless: --headless=new（完全无窗口、无任务栏图标）
     - hidden:   真实 Chrome，窗口移出屏幕 (-32000,-32000) 不抢焦点（无头兼容回退）
     - visible:  正常弹出可见窗口（用于首次登录 Google 账号或人工排查）
  3. 独立新建 / 关闭防串台标签页（每个请求可独占独立 Target，彻底避免串台）。
"""

from __future__ import annotations

import json
import os
import subprocess
import time
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional

from .config import AI_STUDIO_BASE_URL, PID_FILE, ensure_dirs


def _http_json(url: str, method: str = "GET", timeout: float = 2.0) -> Any:
    """发送轻量本地 HTTP 请求到 Chrome CDP 接口。"""
    req = urllib.request.Request(
        url,
        method=method,
        headers={"User-Agent": "studio-cli/1.0"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
        return json.loads(raw) if raw.strip() else {}


class ChromeDaemon:
    """9223 调试端口专用 Chrome 生命周期管理器。"""

    def __init__(self, cfg: Dict[str, Any]):
        self.cfg = cfg
        self.host = str(cfg.get("host", "127.0.0.1"))
        self.port = int(cfg.get("port", 9223))
        self.chrome_path = str(cfg.get("chrome_path"))
        self.user_data_dir = str(cfg.get("user_data_dir"))

    @property
    def base_url(self) -> str:
        return f"http://{self.host}:{self.port}"

    def is_ready(self) -> bool:
        """检查 9223 CDP 端口是否在线。"""
        try:
            data = _http_json(f"{self.base_url}/json/version", timeout=1.0)
            return bool(data.get("webSocketDebuggerUrl"))
        except Exception:
            return False

    def version_info(self) -> Dict[str, Any]:
        """读取 Chrome 调试版本信息。"""
        try:
            return _http_json(f"{self.base_url}/json/version", timeout=1.5)
        except Exception:
            return {}

    def list_targets(self) -> List[Dict[str, Any]]:
        """列出当前所有 CDP Targets。"""
        try:
            data = _http_json(f"{self.base_url}/json", timeout=2.0)
            return data if isinstance(data, list) else []
        except Exception:
            return []

    def get_ai_studio_pages(self) -> List[Dict[str, Any]]:
        """过滤出所有 AI Studio / Google 登录相关 page 类型标签页。"""
        pages = []
        for t in self.list_targets():
            if t.get("type") != "page":
                continue
            url = str(t.get("url", "")).lower()
            if "aistudio.google.com" in url or "accounts.google.com" in url:
                pages.append(t)
        return pages

    def create_tab(self, url: str = AI_STUDIO_BASE_URL) -> Dict[str, Any]:
        """
        在后台 Chrome 中新开一个独立标签页（防串台核心原语）。
        Chrome 115+ /json/new 需要使用 PUT 方法，兼容回退 GET。
        """
        encoded = urllib.parse.quote(url, safe="")
        endpoint = f"{self.base_url}/json/new?{encoded}"
        try:
            return _http_json(endpoint, method="PUT", timeout=5.0)
        except Exception:
            return _http_json(endpoint, method="GET", timeout=5.0)

    def close_tab(self, target_id: str) -> bool:
        """关闭指定 target_id 的临时标签页，释放内存。"""
        if not target_id:
            return False
        try:
            req = urllib.request.Request(
                f"{self.base_url}/json/close/{target_id}",
                method="GET",
                headers={"User-Agent": "studio-cli/1.0"},
            )
            with urllib.request.urlopen(req, timeout=3.0) as resp:
                return resp.status == 200
        except Exception:
            return False

    def activate_tab(self, target_id: str) -> bool:
        """激活指定标签页（仅在 visible 排查时有用）。"""
        if not target_id:
            return False
        try:
            req = urllib.request.Request(
                f"{self.base_url}/json/activate/{target_id}",
                method="GET",
            )
            with urllib.request.urlopen(req, timeout=2.0) as resp:
                return resp.status == 200
        except Exception:
            return False

    def start(
        self,
        mode: str = "headless",
        initial_url: str = AI_STUDIO_BASE_URL,
        wait_seconds: float = 15.0,
    ) -> bool:
        """
        拉起 9223 专用后台 Chrome。
        若已在线且不是强制切换 visible，则直接复用。
        """
        if self.is_ready():
            return True

        if not os.path.exists(self.chrome_path):
            raise FileNotFoundError(f"未找到 Chrome 可执行文件: {self.chrome_path}")

        ensure_dirs()
        args = [
            self.chrome_path,
            f"--remote-debugging-port={self.port}",
            "--remote-allow-origins=*",
            f"--user-data-dir={self.user_data_dir}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-background-timer-throttling",
            "--disable-renderer-backgrounding",
            "--disable-backgrounding-occluded-windows",
            "--disable-dev-shm-usage",
            "--lang=en-US",
        ]

        if mode == "headless":
            # 新版 Chrome 无头模式：完全无弹窗、无任务栏图标，支持完整渲染
            args.extend([
                "--headless=new",
                "--window-size=1440,1080",
                "--disable-gpu-sandbox",
            ])
        elif mode == "hidden":
            # 真实有头模式但移出屏幕，作为 headless 被风控检测时的兼容回退
            args.extend([
                "--window-position=-32000,-32000",
                "--window-size=1440,1080",
            ])
        else:
            # visible：正常可见窗口（登录一次 Google 账号用）
            args.extend([
                "--window-size=1360,920",
            ])

        args.append(initial_url)

        popen_kwargs = {}
        if os.name == "nt":
            # 分离进程，避免终端关闭时带走常驻后台浏览器
            DETACHED_PROCESS = 0x00000008
            CREATE_NEW_PROCESS_GROUP = 0x00000200
            popen_kwargs["creationflags"] = DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
        else:
            popen_kwargs["start_new_session"] = True

        proc = subprocess.Popen(
            args,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            **popen_kwargs,
        )
        PID_FILE.write_text(str(proc.pid), encoding="utf-8")

        deadline = time.time() + wait_seconds
        while time.time() < deadline:
            if self.is_ready():
                return True
            time.sleep(0.3)
        return self.is_ready()

    def stop(self) -> bool:
        """
        优雅关闭 9223 专用 Chrome（仅关闭我们自己的实例，绝不影响用户日常 Chrome）。
        优先通过 PID 文件终止，其次尝试 Browser.close CDP 命令。
        """
        stopped = False

        # 先尝试通过 CDP WebSocket 发送 Browser.close（最优雅，能正确刷盘 Cookie）
        ver = self.version_info()
        ws_url = ver.get("webSocketDebuggerUrl")
        if ws_url:
            try:
                import asyncio
                import websockets

                async def _close():
                    async with websockets.connect(ws_url, open_timeout=2, close_timeout=2) as ws:
                        await ws.send(json.dumps({"id": 1, "method": "Browser.close"}))
                        await asyncio.sleep(0.3)

                try:
                    asyncio.get_running_loop()
                    # 当前已在事件循环中，直接走 PID 终止避免未 await 警告
                except RuntimeError:
                    asyncio.run(_close())
                    stopped = True
            except Exception:
                pass

        # 等待进程退出
        for _ in range(15):
            if not self.is_ready():
                break
            time.sleep(0.2)

        # 若仍未退出，再按记录的 PID 强制终止
        if self.is_ready() and PID_FILE.exists():
            try:
                pid = int(PID_FILE.read_text(encoding="utf-8").strip())
                if os.name == "nt":
                    subprocess.run(
                        ["taskkill", "/F", "/T", "/PID", str(pid)],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        check=False,
                    )
                else:
                    import signal
                    os.kill(pid, signal.SIGTERM)
                stopped = True
            except Exception:
                pass

        if PID_FILE.exists():
            try:
                PID_FILE.unlink()
            except Exception:
                pass

        return stopped or not self.is_ready()

    def check_login_redirect(self) -> Optional[str]:
        """检查是否存在跳转到 Google 登录页的标签。"""
        for t in self.list_targets():
            if t.get("type") != "page":
                continue
            url = str(t.get("url", ""))
            if "accounts.google.com" in url.lower():
                return url
        return None
