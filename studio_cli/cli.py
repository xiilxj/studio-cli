#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Google AI Studio 无头终端 CLI 主入口 (`studio`)
特性：
  - 免开网页：默认静默拉起 --headless=new 后台 Chrome（9223 端口），复用现有 Google 登录态；
  - 全模型调度：动态枚举 AI Studio 全部模型，支持模糊匹配 Neon、Argon、Nano Banana 3、Flash、Pro 等；
  - 严格防串台：每次 ask 默认独占新建独立标签页 + 发送前轮次计数锁定 + 完成后自动销毁临时页；
    亦支持 --session <名称> 维护命名独立会话，互不干扰；
  - 多模态输出：文本支持 --stream 流式吐字；生图模型（如 Nano Banana 3）自动抓取图片并落盘。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import urllib.parse
from pathlib import Path
from typing import Any, Dict, List, Optional


from .cdp import AIStudioCDPClient, LoginRequiredError
from .config import (
    AI_STUDIO_BASE_URL,
    DATA_DIR,
    ensure_dirs,
    load_config,
    load_models_cache,
    match_model,
    save_config,
    save_models_cache,
)
from .daemon import ChromeDaemon
from .ui import (
    C_AMBER,
    C_CYAN,
    C_GREEN,
    C_MUTED,
    C_PINK,
    C_RED,
    RESET,
    clean_thinking_prefix,
    enable_vt_mode,
    render_banner,
    render_footer,
    render_help,
    render_prompt,
    short_model_id,
)

# Windows 控制台强制 UTF-8 输出，防止中文或符号乱码
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

SESSIONS_FILE = DATA_DIR / "sessions.json"


def _load_sessions() -> Dict[str, str]:
    """读取命名会话映射：{session_name: target_id}。"""
    if not SESSIONS_FILE.exists():
        return {}
    try:
        data = json.loads(SESSIONS_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_sessions(sessions: Dict[str, str]) -> None:
    """持久化命名会话映射。"""
    ensure_dirs()
    SESSIONS_FILE.write_text(json.dumps(sessions, ensure_ascii=False, indent=2), encoding="utf-8")


def _print_err(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def _resolve_model(query: str, cfg: Dict[str, Any]) -> tuple[str, str]:
    """
    将用户输入的模型简称解析为 (model_id, display_query)。
    优先查询本地 models_cache.json；未命中缓存时原样透传供 UI 下拉框搜索匹配。
    """
    raw = (query or cfg.get("default_model") or "").strip()
    if not raw:
        return "", ""

    models = load_models_cache()
    hit = match_model(raw, models) if models else None
    if hit:
        return str(hit.get("id", "")), str(hit.get("name", raw))

    # 看起来像标准 model_id（含连字符且无空格）时同时作为 URL 参数和 UI 搜索词
    if " " not in raw and ("-" in raw or "." in raw):
        return raw.lower(), raw
    return "", raw


def _read_prompt_input(args: argparse.Namespace) -> str:
    """组合命令行位置参数、-f 文件内容与 stdin 管道输入（防止非交互终端卡死在 stdin.read()）。"""
    import os

    parts: List[str] = []
    if getattr(args, "file", None):
        fpath = Path(args.file)
        if not fpath.exists():
            raise FileNotFoundError(f"输入文件不存在: {fpath}")
        parts.append(fpath.read_text(encoding="utf-8", errors="replace"))

    has_prompt_arg = bool(getattr(args, "prompt", None) and " ".join(args.prompt).strip())
    want_stdin = bool(
        getattr(args, "stdin", False)
        or os.environ.get("STUDIO_HAS_PIPE") == "1"
        or (not has_prompt_arg and not getattr(args, "file", None) and not sys.stdin.isatty())
    )
    if want_stdin:
        piped = sys.stdin.read()
        if piped.strip():
            parts.append(piped)

    if has_prompt_arg:
        parts.append(" ".join(args.prompt).strip())

    return "\n\n".join(parts).strip()


def cmd_status(args: argparse.Namespace, cfg: Dict[str, Any]) -> int:
    daemon = ChromeDaemon(cfg)
    ready = daemon.is_ready()
    pages = daemon.get_ai_studio_pages() if ready else []
    login_url = daemon.check_login_redirect() if ready else None
    cached_models = load_models_cache()
    sessions = _load_sessions()
    active_ids = {t.get("id") for t in daemon.list_targets()} if ready else set()
    alive_sessions = {k: v for k, v in sessions.items() if v in active_ids}

    info = {
        "port": daemon.port,
        "ready": ready,
        "mode_default": cfg.get("mode"),
        "default_model": cfg.get("default_model") or "(未设置)",
        "login_redirect": login_url,
        "ai_studio_tabs": [
            {"id": t.get("id"), "title": t.get("title"), "url": t.get("url")}
            for t in pages
        ],
        "alive_sessions": alive_sessions,
        "cached_models_count": len(cached_models),
        "user_data_dir": cfg.get("user_data_dir"),
    }
    if args.json:
        print(json.dumps(info, ensure_ascii=False, indent=2))
        return 0

    print(f"=== Studio CLI 状态 (127.0.0.1:{daemon.port}) ===")
    print(f"后台状态: {'🟢 在线 (Ready)' if ready else '⚪ 离线'}")
    print(f"默认模式: {cfg.get('mode')}")
    print(f"默认模型: {cfg.get('default_model') or '(未设置)'}")
    print(f"缓存模型数: {len(cached_models)}")
    if login_url:
        print(f"登录状态: ⚠ 检测到跳转到登录页，请执行 `studio login`")
    elif ready:
        print("登录状态: ✅ 正常")
    print(f"AI Studio 标签页: {len(pages)}")
    for p in pages:
        print(f"  - [{str(p.get('id', ''))[:8]}] {p.get('title', '')} -> {p.get('url', '')}")
    if alive_sessions:
        print(f"存活命名会话: {alive_sessions}")
    return 0


def cmd_start(args: argparse.Namespace, cfg: Dict[str, Any]) -> int:
    mode = args.mode or str(cfg.get("mode", "headless"))
    daemon = ChromeDaemon(cfg)
    if daemon.is_ready():
        print(f"🟢 后台 Chrome 已在线 (127.0.0.1:{daemon.port})，直接复用。")
        return 0
    _print_err(f"[*] 正在以 [{mode}] 模式启动后台 Chrome (端口 {daemon.port})...")
    ok = daemon.start(mode=mode)
    if not ok:
        _print_err("[!] 启动超时，请检查 Chrome 路径或尝试 `studio start --mode hidden`。")
        return 1
    print(f"🟢 后台 Chrome 已就绪 (mode={mode}, port={daemon.port})。")
    return 0


def cmd_stop(args: argparse.Namespace, cfg: Dict[str, Any]) -> int:
    daemon = ChromeDaemon(cfg)
    if not daemon.is_ready():
        print("⚪ 9223 后台 Chrome 当前未运行。")
        return 0
    ok = daemon.stop()
    if ok:
        _save_sessions({})
        print("✅ 已关闭 9223 专用后台 Chrome（不影响你的日常 Chrome）。")
        return 0
    _print_err("[!] 未能确认进程退出。")
    return 1


def cmd_login(args: argparse.Namespace, cfg: Dict[str, Any]) -> int:
    daemon = ChromeDaemon(cfg)
    if daemon.is_ready():
        _print_err("[*] 正在重启为可见窗口以便完成 Google 登录...")
        daemon.stop()
    ok = daemon.start(mode="visible", initial_url=AI_STUDIO_BASE_URL)
    if not ok:
        _print_err("[!] 可见窗口启动失败。")
        return 1
    print("已弹出 Google AI Studio 登录窗口。")
    print("请完成 Google 账号登录并进入 AI Studio 主界面，然后执行 `studio stop`；")
    print("此后每次 `studio ask` 都会自动以纯静默无头模式复用登录态！")
    return 0


async def _fetch_models_async(cfg: Dict[str, Any], mode: str) -> List[Dict[str, str]]:
    daemon = ChromeDaemon(cfg)
    if not daemon.is_ready():
        _print_err(f"[*] 后台未启动，正在静默拉起 [{mode}] 模式 Chrome...")
        if not daemon.start(mode=mode):
            raise RuntimeError("无法启动后台 Chrome (9223)")

    tab = daemon.create_tab(AI_STUDIO_BASE_URL)
    target_id = str(tab.get("id", ""))
    ws_url = str(tab.get("webSocketDebuggerUrl", ""))
    if not ws_url:
        raise RuntimeError("创建独立标签页失败，未获取到 WebSocket URL")

    try:
        async with AIStudioCDPClient(ws_url) as client:
            await client.navigate(AI_STUDIO_BASE_URL)
            models = await client.list_models()
            return models
    finally:
        daemon.close_tab(target_id)


def cmd_models(args: argparse.Namespace, cfg: Dict[str, Any]) -> int:
    models = load_models_cache()
    if args.refresh or not models:
        try:
            mode = args.mode or str(cfg.get("mode", "headless"))
            models = asyncio.run(_fetch_models_async(cfg, mode))
            if models:
                save_models_cache(models)
        except LoginRequiredError as e:
            _print_err(f"[!] {e}")
            return 2
        except Exception as e:
            _print_err(f"[!] 枚举模型失败: {e}")
            return 1

    keyword = (args.filter or "").strip().lower()
    if keyword:
        models = [
            m for m in models
            if keyword in str(m.get("name", "")).lower()
            or keyword in str(m.get("id", "")).lower()
            or keyword in str(m.get("description", "")).lower()
        ]

    if args.json:
        print(json.dumps(models, ensure_ascii=False, indent=2))
        return 0

    if not models:
        print("未找到匹配的模型。你可以直接 `studio models --refresh` 重新抓取，或在 `studio ask -m <模型名>` 中直接传入显示名。")
        return 0

    print(f"共发现 {len(models)} 个可用模型：")
    for idx, m in enumerate(models, start=1):
        cat = f" [{m['category']}]" if m.get("category") else ""
        desc = f" — {m['description']}" if m.get("description") else ""
        print(f"  {idx:2d}. {m.get('name', '')}  (id: {m.get('id', '')}){cat}{desc}")
    return 0


def cmd_use(args: argparse.Namespace, cfg: Dict[str, Any]) -> int:
    target = args.model.strip()
    model_id, model_name = _resolve_model(target, cfg)
    chosen = model_id or model_name or target
    cfg["default_model"] = chosen
    save_config(cfg)
    print(f"✅ 已设置默认模型为: {chosen}")
    return 0


async def _ask_async(
    cfg: Dict[str, Any],
    prompt: str,
    model_query: str,
    system_prompt: str,
    temperature: Optional[float],
    timeout: float,
    stream: bool,
    mode: str,
    session_name: str,
    continue_last: bool,
    keep_tab: bool,
    image_dir: Path,
    input_images: Optional[List[Path]] = None,
) -> Dict[str, Any]:
    daemon = ChromeDaemon(cfg)
    if not daemon.is_ready():
        _print_err(f"[*] 后台未启动，正在静默拉起 [{mode}] 模式 Chrome...")
        if not daemon.start(mode=mode):
            raise RuntimeError("无法启动后台 Chrome (9223)")

    model_id, display_query = _resolve_model(model_query, cfg)
    sessions = _load_sessions()
    active_map = {str(t.get("id")): t for t in daemon.list_targets() if t.get("type") == "page"}

    reuse_tab: Optional[Dict[str, Any]] = None
    navigate_new = True
    temp_tab = False

    # 严格的防串台路由策略：
    # 1. 指定 --session <name>：每个名字绑定自己独立的 Target 标签页，绝不互相干扰；
    # 2. 指定 --continue：复用 _default_last 会话；
    # 3. 默认模式（防串台最高等级）：每次新建全新独立标签页，跑完自动关闭销毁。
    session_key = session_name or ("_default_last" if continue_last else "")
    if session_key:
        existing_id = sessions.get(session_key, "")
        if existing_id and existing_id in active_map:
            reuse_tab = active_map[existing_id]
            navigate_new = False

    if reuse_tab is not None:
        tab = reuse_tab
        target_id = str(tab.get("id", ""))
        ws_url = str(tab.get("webSocketDebuggerUrl", ""))
    else:
        open_url = AI_STUDIO_BASE_URL
        if model_id:
            open_url = f"{AI_STUDIO_BASE_URL}?model={urllib.parse.quote(model_id)}"
        tab = daemon.create_tab(open_url)
        target_id = str(tab.get("id", ""))
        ws_url = str(tab.get("webSocketDebuggerUrl", ""))
        if not session_key and not keep_tab:
            temp_tab = True
        if session_key:
            sessions[session_key] = target_id
            _save_sessions(sessions)

    if not ws_url:
        raise RuntimeError("未能获取独立标签页的 WebSocket 调试地址")

    def _on_delta(chunk: str) -> None:
        sys.stdout.write(chunk)
        sys.stdout.flush()

    try:
        async with AIStudioCDPClient(ws_url) as client:
            res = await client.ask(
                prompt=prompt,
                model_id=model_id,
                model_query=display_query,
                system_prompt=system_prompt,
                temperature=temperature,
                timeout=timeout,
                stream_cb=_on_delta if stream else None,
                save_images=True,
                image_dir=image_dir,
                input_images=input_images,
                navigate_new=navigate_new,
            )
            res["target_id"] = target_id
            res["session"] = session_key or "ephemeral"
            return res
    finally:
        if temp_tab:
            daemon.close_tab(target_id)


def cmd_ask(args: argparse.Namespace, cfg: Dict[str, Any]) -> int:
    try:
        prompt = _read_prompt_input(args)
    except Exception as e:
        _print_err(f"[!] 读取输入失败: {e}")
        return 1

    if not prompt:
        _print_err("[!] 提示词不能为空。示例: studio ask \"你好\" -m neon")
        return 1

    mode = args.mode or str(cfg.get("mode", "headless"))
    timeout = float(args.timeout or cfg.get("timeout", 180))
    image_dir = Path(args.out_dir) if args.out_dir else Path(cfg.get("image_save_dir"))
    stream = bool(args.stream and not args.json)

    try:
        result = asyncio.run(
            _ask_async(
                cfg=cfg,
                prompt=prompt,
                model_query=args.model or "",
                system_prompt=args.system or "",
                temperature=args.temp,
                timeout=timeout,
                stream=stream,
                mode=mode,
                session_name=args.session or "",
                continue_last=bool(args.continue_chat),
                keep_tab=bool(args.keep_tab),
                image_dir=image_dir,
                input_images=[Path(p) for p in (args.image or [])],
            )
        )
    except LoginRequiredError as e:
        _print_err(f"[!] {e}")
        return 2
    except Exception as e:
        _print_err(f"[!] 调用失败: {e}")
        return 1

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    if stream:
        print()  # 流式输出结束后补一个换行
    else:
        if result.get("text"):
            print(result["text"])

    images = result.get("images") or []
    if images:
        print("\n[已保存生成图片]")
        for p in images:
            print(f"  - {p}")

    if args.verbose:
        _print_err(
            f"[meta] model={result.get('model')} | session={result.get('session')} | "
            f"tab={str(result.get('target_id', ''))[:8]} | elapsed={result.get('elapsed')}s"
        )
    return 0


_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}


def _is_image_model(model_name: str) -> bool:
    """判断当前模型是否属于生图类模型（用于给出粘贴图片路径提示）。"""
    low = (model_name or "").lower()
    return any(k in low for k in ("banana", "image", "imagen", "nano-banana"))


def _try_parse_image_path(raw: str) -> Optional[Path]:
    """
    检测用户是否直接粘贴了本地图片路径（支持带引号、file:/// 前缀、正/反斜杠）。
    若是存在的本地图片文件，则返回 Path 对象，无需再手打 /img。
    """
    s = (raw or "").strip()
    if not s:
        return None
    # 兼容直接从资源管理器拖入/复制路径产生的首尾引号或 PowerShell 的 & 前缀
    if s.startswith("& "):
        s = s[2:].strip()
    s = s.strip('"').strip("'").strip()
    if s.lower().startswith("file:///"):
        s = urllib.parse.unquote(s[8:])
    p = Path(s)
    try:
        if p.suffix.lower() in _IMAGE_EXTS and p.exists() and p.is_file():
            return p
    except OSError:
        return None
    return None


def cmd_chat(args: argparse.Namespace, cfg: Dict[str, Any]) -> int:
    """
    交互式终端对话模式（类似 Antigravity CLI）：
    在终端直接输入 `studio` 或 `studio chat` 即可进入。
    亮点：
      - `/models` 列出编号表后可直接输编号秒切模型（也支持 `/model 12` 或 `/m 12`）；
      - 直接粘贴图片路径回车即可自动挂载参考图（不用再打 `/img`）；
      - 切换模型自动新建独立防串台会话。
    """
    current_model = args.model or str(cfg.get("default_model") or "gemini-4-neon")
    session_name = args.session or f"cli_{int(Path(__file__).stat().st_mtime) % 10000}"
    mode = args.mode or str(cfg.get("mode", "headless"))
    image_dir = Path(args.out_dir) if args.out_dir else Path(cfg.get("image_save_dir"))
    pending_images: List[Path] = []
    system_prompt = args.system or ""
    turn_idx = 0
    # 记住最近一次展示的模型列表，方便 /model <编号> 对应
    last_listed_models: List[Dict[str, str]] = load_models_cache()

    def _switch_to_model(target: Dict[str, str] | str) -> None:
        nonlocal current_model, session_name, turn_idx
        if isinstance(target, dict):
            chosen = str(target.get("id") or target.get("name") or "")
            label = f"{target.get('name', chosen)} ({chosen})" if target.get("name") and target.get("id") else chosen
        else:
            mid, mname = _resolve_model(target, cfg)
            chosen = mid or mname or target
            label = chosen
        current_model = chosen
        turn_idx = 0
        session_name = f"cli_{int(__import__('time').time())}"
        print(f"{C_GREEN}✓{RESET} 已切换至 {C_AMBER}{label}{RESET} {C_MUTED}（新会话 {C_PINK}{session_name}{C_MUTED}）{RESET}")
        if _is_image_model(current_model):
            print(f"{C_MUTED}  💡 生图模式：直接粘贴图片路径回车即可挂载参考图，再输入画面描述出图。{RESET}")

    print(render_banner(current_model, session_name, mode, int(cfg.get("port", 9223))))

    while True:
        try:
            raw = input(render_prompt(current_model, len(pending_images))).lstrip("\ufeff").strip()
        except (EOFError, KeyboardInterrupt):
            print(f"\n{C_MUTED}已退出 Studio CLI。{RESET}")
            return 0

        if not raw:
            continue

        # 直接粘贴本地图片路径 -> 自动识别并挂载参考图（免打 /img）
        pasted_img = _try_parse_image_path(raw)
        if pasted_img is not None:
            pending_images.append(pasted_img)
            print(f"{C_GREEN}📎{RESET} 已自动挂载参考图 ({len(pending_images)}): {C_MUTED}{pasted_img}{RESET} {C_MUTED}（继续贴图或直接输入提示词发送）{RESET}")
            continue

        if raw.startswith("/"):
            parts = raw.split(maxsplit=1)
            cmd = parts[0].lower()
            arg = parts[1].strip() if len(parts) > 1 else ""

            if cmd in ("/exit", "/quit", "/q"):
                print(f"{C_MUTED}已退出 Studio CLI。{RESET}")
                return 0
            elif cmd == "/help":
                print(render_help())
            elif cmd in ("/models", "/ls"):
                models = load_models_cache()
                if not models:
                    ns = argparse.Namespace(refresh=True, filter=None, mode=mode, json=False)
                    cmd_models(ns, cfg)
                    models = load_models_cache()
                kw = arg.strip().lower()
                filtered = [
                    m for m in models
                    if not kw
                    or kw in str(m.get("name", "")).lower()
                    or kw in str(m.get("id", "")).lower()
                    or kw in str(m.get("description", "")).lower()
                ]
                last_listed_models = filtered
                if not filtered:
                    print(f"{C_MUTED}未找到匹配模型。{RESET}")
                    continue
                print(f"\n{C_MUTED}共 {len(filtered)} 个模型（输入编号直接切换，回车取消）：{RESET}")
                for idx, m in enumerate(filtered, start=1):
                    mark = f" {C_GREEN}●{RESET}" if str(m.get("id", "")).lower() == current_model.lower() else ""
                    img_tag = f" {C_PINK}[生图]{RESET}" if _is_image_model(str(m.get("id", "")) + " " + str(m.get("name", ""))) else ""
                    print(f"  {C_CYAN}{idx:2d}{RESET}. {m.get('name', '')} {C_MUTED}({m.get('id', '')}){RESET}{img_tag}{mark}")
                print()
                try:
                    pick = input(f"{C_MUTED}选择编号 (1-{len(filtered)}，回车跳过) ❯ {RESET}").strip()
                except (EOFError, KeyboardInterrupt):
                    pick = ""
                if pick.isdigit():
                    num = int(pick)
                    if 1 <= num <= len(filtered):
                        _switch_to_model(filtered[num - 1])
                    else:
                        print(f"{C_RED}✗ 编号超出范围 (1-{len(filtered)}){RESET}")
            elif cmd == "/refresh":
                ns = argparse.Namespace(refresh=True, filter=None, mode=mode, json=False)
                cmd_models(ns, cfg)
                last_listed_models = load_models_cache()
            elif cmd in ("/model", "/m"):
                if not arg:
                    print(f"{C_MUTED}当前模型: {C_AMBER}{current_model}{RESET}")
                elif arg.isdigit() and last_listed_models:
                    num = int(arg)
                    if 1 <= num <= len(last_listed_models):
                        _switch_to_model(last_listed_models[num - 1])
                    else:
                        print(f"{C_RED}✗ 编号超出范围 (1-{len(last_listed_models)}){RESET}")
                else:
                    _switch_to_model(arg)
            elif cmd == "/img":
                clean_path = arg.strip('"').strip("'")
                p = Path(clean_path)
                if not p.exists():
                    print(f"{C_RED}✗ 图片不存在: {p}{RESET}")
                else:
                    pending_images.append(p)
                    print(f"{C_GREEN}📎{RESET} 已挂载参考图 ({len(pending_images)}): {C_MUTED}{p}{RESET}")
            elif cmd == "/clear-img":
                pending_images.clear()
                print(f"{C_MUTED}已清空待发参考图。{RESET}")
            elif cmd == "/new":
                turn_idx = 0
                session_name = f"cli_{int(__import__('time').time())}"
                print(f"{C_GREEN}✓{RESET} 已新建独立防串台会话: {C_PINK}{session_name}{RESET}")
            elif cmd == "/session":
                if arg:
                    session_name = arg
                    print(f"{C_GREEN}✓{RESET} 已切换至命名会话: {C_PINK}{session_name}{RESET}")
                else:
                    print(f"{C_MUTED}当前会话: {C_PINK}{session_name}{RESET}")
            elif cmd == "/sys":
                system_prompt = arg
                print(f"{C_GREEN}✓{RESET} 已更新 System Prompt（长度 {len(system_prompt)}）")
            elif cmd == "/status":
                cmd_status(argparse.Namespace(json=False), cfg)
            else:
                print(f"{C_MUTED}未知命令: {cmd}（输入 {C_CYAN}/help{C_MUTED} 查看说明）{RESET}")
            continue

        # 正常发送消息
        imgs_to_send = list(pending_images)
        pending_images.clear()
        try:
            result = asyncio.run(
                _ask_async(
                    cfg=cfg,
                    prompt=raw,
                    model_query=current_model,
                    system_prompt=system_prompt,
                    temperature=None,
                    timeout=float(cfg.get("timeout", 180)),
                    stream=False,
                    mode=mode,
                    session_name=session_name,
                    continue_last=(turn_idx > 0),
                    keep_tab=True,
                    image_dir=image_dir,
                    input_images=imgs_to_send,
                )
            )
            turn_idx += 1
            text_out = clean_thinking_prefix(str(result.get("text", "")))
            if text_out:
                print(text_out)
            imgs = result.get("images") or []
            if imgs:
                print(f"\n{C_GREEN}[已保存生成图片]{RESET}")
                for p in imgs:
                    print(f"  - {p}")
            print(render_footer(str(result.get("model", current_model)), str(result.get("target_id", "")), float(result.get("elapsed", 0))))
        except LoginRequiredError as e:
            _print_err(f"{C_RED}✗ {e}{RESET}")
        except Exception as e:
            _print_err(f"{C_RED}✗ 调用失败: {e}{RESET}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="studio",
        description="Google AI Studio 无头终端 CLI（复用 9223 登录态，支持任意模型与严格防串台）",
    )
    sub = parser.add_subparsers(dest="command", required=False)

    p_chat = sub.add_parser("chat", help="进入交互式终端对话模式（直接敲 `studio` 默认进入）")
    p_chat.add_argument("-m", "--model", help="初始模型（默认 gemini-4-neon 或 config 默认模型）")
    p_chat.add_argument("--session", help="指定独立命名会话")
    p_chat.add_argument("--system", help="设置 System Instructions")
    p_chat.add_argument("--out-dir", help="生图输出目录")
    p_chat.add_argument("--mode", choices=["headless", "hidden", "visible"], help="后台模式")

    p_status = sub.add_parser("status", help="查看 9223 后台状态、登录态与会话列表")
    p_status.add_argument("--json", action="store_true", help="输出 JSON 格式")

    p_start = sub.add_parser("start", help="静默启动 9223 后台 Chrome")
    p_start.add_argument("--mode", choices=["headless", "hidden", "visible"], help="启动模式")

    sub.add_parser("stop", help="优雅关闭 9223 专用后台 Chrome")
    sub.add_parser("login", help="弹出可见窗口登录一次 Google 账号")

    p_models = sub.add_parser("models", help="列出当前账号在 AI Studio 可用的全部模型")
    p_models.add_argument("--refresh", action="store_true", help="强制重新从 AI Studio 页面抓取")
    p_models.add_argument("--filter", "-k", help="按关键词过滤（如 banana / neon / pro）")
    p_models.add_argument("--mode", choices=["headless", "hidden", "visible"], help="后台模式")
    p_models.add_argument("--json", action="store_true", help="输出 JSON 格式")

    p_use = sub.add_parser("use", help="设置默认模型（支持模糊名或 model_id）")
    p_use.add_argument("model", help="模型名称或 ID（如 neon、nano-banana-3、gemini-2.5-pro）")

    p_ask = sub.add_parser("ask", help="静默向 AI Studio 指定模型发送提示词（默认独立标签页防串台）")
    p_ask.add_argument("prompt", nargs="*", help="提示词（也可通过 -f 或 stdin 管道传入）")
    p_ask.add_argument("-m", "--model", help="目标模型（支持模糊匹配，如 neon / nano banana 3 / argon / flash）")
    p_ask.add_argument("-f", "--file", help="从本地文件读取上下文/代码附加到提示词")
    p_ask.add_argument("-i", "--image", action="append", help="上传参考图片路径（可多次传入，用于 Nano Banana 图生图/角色一致性）")
    p_ask.add_argument("--stdin", action="store_true", help="显式从 stdin 读取管道输入")
    p_ask.add_argument("--system", help="设置 System Instructions")
    p_ask.add_argument("--temp", type=float, help="设置 Temperature (0.0 - 2.0)")
    p_ask.add_argument("--timeout", type=int, help="等待超时秒数（默认 180）")
    p_ask.add_argument("--session", help="指定独立命名会话（隔离防串台且支持多轮续聊）")
    p_ask.add_argument("-c", "--continue", dest="continue_chat", action="store_true", help="续聊上一轮")
    p_ask.add_argument("--keep-tab", action="store_true", help="保留本次新建的标签页不自动关闭")
    p_ask.add_argument("--out-dir", help="生图模型输出图片保存目录")
    p_ask.add_argument("--stream", action="store_true", help="终端实时流式输出")
    p_ask.add_argument("--json", action="store_true", help="输出 JSON 结构化结果")
    p_ask.add_argument("--mode", choices=["headless", "hidden", "visible"], help="后台模式")
    p_ask.add_argument("-v", "--verbose", action="store_true", help="在 stderr 输出模型与会话元信息")

    return parser


def main() -> int:
    cfg = load_config()
    parser = build_parser()
    args = parser.parse_args()

    dispatch = {
        "chat": cmd_chat,
        "status": cmd_status,
        "start": cmd_start,
        "stop": cmd_stop,
        "login": cmd_login,
        "models": cmd_models,
        "use": cmd_use,
        "ask": cmd_ask,
    }
    if not args.command:
        # 直接在终端敲 `studio` 时，默认进入类似 Antigravity CLI 的交互对话模式
        return cmd_chat(
            argparse.Namespace(model=None, session=None, system=None, out_dir=None, mode=None),
            cfg,
        )
    fn = dispatch.get(args.command)
    if not fn:
        parser.print_help()
        return 1
    return fn(args, cfg)


if __name__ == "__main__":
    sys.exit(main())
