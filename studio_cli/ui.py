# -*- coding: utf-8 -*-
"""
Studio CLI 终端视觉 UI 模块
提供：
  - 左上角 24-bit 真彩渐变像素风 STUDIO 标志（紧凑半块像素字体，适配 PowerShell 7 / Windows Terminal）
  - 简洁状态栏与命令速查卡片
  - 短模型名提取（去除 AI Studio 卡片长描述噪音）
  - 对话提示符与优雅的元信息底栏
"""

from __future__ import annotations

import os
import re
from typing import List, Tuple

# ANSI 24-bit 色彩与样式
RESET = "\033[0m"
BOLD = "\033[1m"
DIM = "\033[2m"
ITALIC = "\033[3m"

# 调色板（Google Gemini 霓虹蓝紫粉渐变）
C_BORDER = "\033[38;2;75;85;110m"
C_MUTED = "\033[38;2;130;140;165m"
C_BLUE = "\033[38;2;96;165;250m"
C_CYAN = "\033[38;2;56;189;248m"
C_PURPLE = "\033[38;2;168;139;250m"
C_PINK = "\033[38;2;244;114;182m"
C_GREEN = "\033[38;2;74;222;128m"
C_AMBER = "\033[38;2;251;191;36m"
C_RED = "\033[38;2;248;113;113m"
C_TEXT = "\033[38;2;226;232;240m"

# 左上角紧凑像素风 STUDIO 标志（5 行像素矩阵）
PIXEL_LOGO_LINES: List[str] = [
    "  █▀▀▀▀ █▀▀█▀▀ █  █ █▀▀▄  ▀█▀ █▀▀█  ",
    "  ▀▀▀▀█   █    █  █ █  █   █  █  █  ",
    "  ▀▀▀▀▀   ▀    ▀▀▀▀ ▀▀▀   ▀▀▀ ▀▀▀▀  ",
]

# 渐变关键色：(R, G, B)
_GRAD_STOPS: List[Tuple[int, int, int]] = [
    (66, 133, 244),   # Gemini 蓝
    (139, 92, 246),   # 霓虹紫
    (217, 101, 112),  # 珊瑚粉
    (244, 114, 182),  # 糖果粉
]


def enable_vt_mode() -> None:
    """在 Windows 控制台确保开启 VT100 真彩转义序列支持。"""
    if os.name != "nt":
        return
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.GetStdHandle(-11)  # STD_OUTPUT_HANDLE
        mode = ctypes.c_uint32()
        if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            kernel32.SetConsoleMode(handle, mode.value | 0x0004)
    except Exception:
        pass


def _lerp_color(t: float) -> Tuple[int, int, int]:
    """按比例 0..1 在多段渐变关键色间线性插值。"""
    t = max(0.0, min(1.0, t))
    n = len(_GRAD_STOPS) - 1
    scaled = t * n
    idx = min(int(scaled), n - 1)
    local_t = scaled - idx
    c1, c2 = _GRAD_STOPS[idx], _GRAD_STOPS[idx + 1]
    return (
        int(c1[0] + (c2[0] - c1[0]) * local_t),
        int(c1[1] + (c2[1] - c1[1]) * local_t),
        int(c1[2] + (c2[2] - c1[2]) * local_t),
    )


def gradient_line(text: str) -> str:
    """给单行字符逐字施加横向 24-bit 霓虹渐变色。"""
    length = max(len(text) - 1, 1)
    out = []
    for i, ch in enumerate(text):
        if ch == " ":
            out.append(ch)
        else:
            r, g, b = _lerp_color(i / length)
            out.append(f"\033[38;2;{r};{g};{b}m{ch}")
    out.append(RESET)
    return "".join(out)


def short_model_id(raw: str) -> str:
    """
    从 AI Studio 模型按钮的超长文本中提取干净短 ID。
    例如: "Gemini Neon gemini-4-neon Frontier-level ... (gemini-4-neon)" -> "gemini-4-neon"
    """
    if not raw:
        return "unknown"
    m = re.search(r"\(([a-z0-9._-]+)\)\s*$", raw.strip(), flags=re.IGNORECASE)
    if m:
        return m.group(1)
    m2 = re.search(r"(gemini-[a-z0-9._-]+|gemma-[a-z0-9._-]+|lyria-[a-z0-9._-]+|imagen-[a-z0-9._-]+)", raw, flags=re.IGNORECASE)
    if m2:
        return m2.group(1).lower()
    return raw.strip().split()[0][:36]


def clean_thinking_prefix(text: str) -> str:
    """清理 AI Studio 流式回复开头残留的 Thinking... 与生图悬浮按钮文字。"""
    if not text:
        return text
    cleaned = re.sub(r"^\s*Thinking\.{0,3}[。.\s]*", "", text, count=1)
    noise_tokens = {"high_res", "upscale", "keyboard_arrow_down", "download", "fullscreen", "open_in_full"}
    lines = [ln for ln in cleaned.splitlines() if ln.strip().lower() not in noise_tokens]
    return "\n".join(lines).strip()


def render_banner(model: str, session: str, mode: str, port: int = 9223) -> str:
    """渲染 Studio CLI 顶部像素标志 + 简洁状态条 + 快捷键提示。"""
    enable_vt_mode()
    lines = [""]
    # 左上角像素风 STUDIO 标志
    logo_block = [
        "  ▄█▀▀▀ ▀█▀ █  █ █▀▀▄ ▀█▀ █▀▀█",
        "  ▀▀▀█▄  █  █  █ █  █  █  █  █",
        "  ▀▀▀▀▀  ▀   ▀▀  ▀▀▀  ▀▀▀  ▀▀ ",
    ]
    badge_right = [
        f"  {C_PURPLE}{BOLD}✦{RESET} {C_TEXT}{BOLD}Studio CLI{RESET} {C_MUTED}v1.0{RESET}",
        f"  {C_MUTED}Google AI Studio · Headless CDP{RESET}",
        f"  {C_MUTED}model {C_AMBER}{model}{RESET} {C_BORDER}│{RESET} {C_MUTED}tab {C_PINK}{session}{RESET} {C_BORDER}│{RESET} {C_MUTED}{mode}:{port}{RESET}",
    ]
    for art, info in zip(logo_block, badge_right):
        lines.append(f"{BOLD}{gradient_line(art)}{RESET}  {info}")

    lines.append(f"  {C_BORDER}{'─' * 72}{RESET}")
    lines.append(
        f"  {C_CYAN}/models{RESET}{C_MUTED} 列表  "
        f"{C_CYAN}/model{RESET}{C_MUTED} <名> 切换  "
        f"{C_CYAN}/img{RESET}{C_MUTED} <图> 挂载  "
        f"{C_CYAN}/new{RESET}{C_MUTED} 新会话  "
        f"{C_CYAN}/help{RESET}{C_MUTED} 帮助  "
        f"{C_CYAN}/exit{RESET}{C_MUTED} 退出{RESET}"
    )
    lines.append("")
    return "\n".join(lines)


def render_prompt(model: str, img_count: int = 0) -> str:
    """生成精致的交互提示符。"""
    img_pill = f" {C_AMBER}[+{img_count} img]{RESET}" if img_count > 0 else ""
    return f"{C_PURPLE}✦{RESET} {C_BLUE}{BOLD}{model}{RESET}{img_pill} {C_CYAN}❯{RESET} "


def render_footer(raw_model: str, target_id: str, elapsed: float) -> str:
    """生成单行低干扰的元信息底栏。"""
    mid = short_model_id(raw_model)
    tab = str(target_id or "")[:8]
    return f"{C_BORDER}╰─ {C_MUTED}{mid} {C_BORDER}·{C_MUTED} tab {tab} {C_BORDER}·{C_MUTED} {elapsed}s{RESET}\n"


def render_help() -> str:
    """渲染排版整齐的斜杠命令帮助面板。"""
    rows = [
        ("/models [词]", "列出编号模型表，直接输编号即可秒切模型（标 [生图] 的支持贴图）"),
        ("/m <编号/名>", "快捷切换模型（如 /m 12、/m neon）并自动开新会话防串台"),
        ("/refresh", "强制重新从 AI Studio 抓取最新模型表"),
        ("直接贴图路径", "粘贴本地图片路径回车即自动挂载参考图（也可 /img <路径>）"),
        ("/clear-img", "清空待发参考图"),
        ("/new", "新建独立干净会话（彻底防串台）"),
        ("/session <名>", "切换至指定命名会话"),
        ("/sys <指令>", "设置 System Instructions"),
        ("/status", "查看 9223 后台守护与登录状态"),
        ("/exit", "退出 Studio CLI"),
    ]
    out = [f"\n{C_BORDER}╭─ {C_TEXT}{BOLD}斜杠命令速查{RESET}"]
    for cmd, desc in rows:
        out.append(f"{C_BORDER}│{RESET}  {C_CYAN}{cmd:<15}{RESET} {C_MUTED}{desc}{RESET}")
    out.append(f"{C_BORDER}╰─{RESET}\n")
    return "\n".join(out)
