# -*- coding: utf-8 -*-
"""
Studio CLI 全局配置与跨平台路径探测模块
不硬编码任何个人目录，支持 Windows / macOS / Linux 自动寻找 Chrome / Chromium / Edge，
并通过环境变量或 ~/.studio-cli/config.json 覆盖默认配置。
"""

from __future__ import annotations

import json
import os
import platform
import shutil
import time
from pathlib import Path
from typing import Any, Dict, List

# 统一存放在用户主目录 ~/.studio-cli 下（跨平台、免管理员权限、不污染源码仓库）
HOME_DATA_DIR = Path(os.environ.get("STUDIO_HOME", str(Path.home() / ".studio-cli"))).expanduser()
DATA_DIR = HOME_DATA_DIR / "data"
OUTPUT_DIR = HOME_DATA_DIR / "outputs"
CONFIG_FILE = DATA_DIR / "config.json"
MODELS_CACHE_FILE = DATA_DIR / "models_cache.json"
LOCK_FILE = DATA_DIR / "studio.lock"
PID_FILE = DATA_DIR / "chrome_cdp.pid"
DEFAULT_PROFILE_DIR = HOME_DATA_DIR / "chrome-profile"

DEFAULT_PORT = int(os.environ.get("STUDIO_CDP_PORT", "9223"))
DEFAULT_HOST = os.environ.get("STUDIO_CDP_HOST", "127.0.0.1")
DEFAULT_MODE = os.environ.get("STUDIO_MODE", "headless")  # headless | hidden | visible
AI_STUDIO_BASE_URL = "https://aistudio.google.com/prompts/new_chat"


def detect_chrome_path() -> str:
    """自动探测当前系统的 Chrome / Chromium / Edge 可执行文件路径。"""
    env_chrome = os.environ.get("STUDIO_CHROME_PATH", "").strip()
    if env_chrome and os.path.exists(env_chrome):
        return env_chrome

    system = platform.system().lower()
    candidates: List[str] = []

    if system == "windows":
        program_files = os.environ.get("ProgramFiles", r"C:\Program Files")
        program_files_x86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
        local_app = os.environ.get("LOCALAPPDATA", "")
        candidates.extend([
            os.path.join(program_files, r"Google\Chrome\Application\chrome.exe"),
            os.path.join(program_files_x86, r"Google\Chrome\Application\chrome.exe"),
            os.path.join(local_app, r"Google\Chrome\Application\chrome.exe"),
            os.path.join(program_files, r"Microsoft\Edge\Application\msedge.exe"),
            os.path.join(program_files_x86, r"Microsoft\Edge\Application\msedge.exe"),
        ])
        for cmd in ("chrome", "google-chrome", "chromium", "msedge"):
            found = shutil.which(cmd)
            if found:
                candidates.append(found)
    elif system == "darwin":
        candidates.extend([
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Chromium.app/Contents/MacOS/Chromium",
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
            str(Path.home() / "Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
        ])
    else:
        for cmd in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge"):
            found = shutil.which(cmd)
            if found:
                candidates.append(found)
        candidates.extend([
            "/usr/bin/google-chrome",
            "/usr/bin/chromium",
            "/usr/bin/chromium-browser",
        ])

    for path in candidates:
        if path and os.path.exists(path):
            return path
    return ""


def get_default_profile_dir() -> str:
    """获取 Chrome 登录态目录（优先环境变量 STUDIO_CHROME_PROFILE）。"""
    env_profile = os.environ.get("STUDIO_CHROME_PROFILE", "").strip()
    if env_profile:
        return env_profile
    return str(DEFAULT_PROFILE_DIR)


def get_default_config() -> Dict[str, Any]:
    return {
        "chrome_path": detect_chrome_path(),
        "user_data_dir": get_default_profile_dir(),
        "port": DEFAULT_PORT,
        "host": DEFAULT_HOST,
        "mode": DEFAULT_MODE,
        "default_model": "",
        "timeout": 180,
        "output_dir": str(OUTPUT_DIR),
        "auto_close_temp_tab": True,
        "image_save_dir": str(OUTPUT_DIR / "images"),
    }


def ensure_dirs() -> None:
    """确保 ~/.studio-cli 下的数据与输出目录存在。"""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUTPUT_DIR / "images").mkdir(parents=True, exist_ok=True)


def load_config() -> Dict[str, Any]:
    """读取本地配置并与当前系统自动探测结果合并。"""
    ensure_dirs()
    cfg = get_default_config()
    if CONFIG_FILE.exists():
        try:
            loaded = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                cfg.update(loaded)
        except Exception:
            pass
    # 若配置里的 chrome_path 不存在，自动重新探测
    if not cfg.get("chrome_path") or not os.path.exists(str(cfg.get("chrome_path"))):
        cfg["chrome_path"] = detect_chrome_path()
    # 环境变量始终可临时覆盖
    if os.environ.get("STUDIO_CHROME_PROFILE"):
        cfg["user_data_dir"] = os.environ["STUDIO_CHROME_PROFILE"]
    if os.environ.get("STUDIO_CHROME_PATH"):
        cfg["chrome_path"] = os.environ["STUDIO_CHROME_PATH"]
    return cfg


def save_config(cfg: Dict[str, Any]) -> None:
    ensure_dirs()
    CONFIG_FILE.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


def load_models_cache() -> List[Dict[str, str]]:
    if not MODELS_CACHE_FILE.exists():
        return []
    try:
        data = json.loads(MODELS_CACHE_FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("models"), list):
            return data["models"]
        if isinstance(data, list):
            return data
    except Exception:
        pass
    return []


def save_models_cache(models: List[Dict[str, str]]) -> None:
    ensure_dirs()
    payload = {
        "updated_at": int(time.time()),
        "count": len(models),
        "models": models,
    }
    MODELS_CACHE_FILE.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def match_model(query: str, models: List[Dict[str, str]]) -> Dict[str, str] | None:
    """模糊匹配模型名称或 ID（支持 neon / banana3 / 3.8-flash 等简写）。"""
    if not query:
        return None
    q = query.strip().lower()
    q_compact = q.replace(" ", "").replace("-", "").replace("_", "")

    for m in models:
        mid = str(m.get("id", "")).lower()
        name = str(m.get("name", "")).lower()
        if q == mid or q == name:
            return m

    candidates: List[tuple[int, Dict[str, str]]] = []
    for m in models:
        mid = str(m.get("id", "")).lower()
        name = str(m.get("name", "")).lower()
        desc = str(m.get("description", "")).lower()
        mid_c = mid.replace(" ", "").replace("-", "").replace("_", "")
        name_c = name.replace(" ", "").replace("-", "").replace("_", "")

        score = 0
        if q_compact and q_compact == mid_c:
            score = 100
        elif q_compact and q_compact == name_c:
            score = 95
        elif q in name:
            score = 80
        elif q in mid:
            score = 78
        elif q_compact and q_compact in name_c:
            score = 72
        elif q_compact and q_compact in mid_c:
            score = 70
        elif q in desc:
            score = 40

        if score > 0:
            candidates.append((score * 1000 - len(name), m))

    if not candidates:
        return None
    candidates.sort(key=lambda x: x[0], reverse=True)
    return candidates[0][1]
