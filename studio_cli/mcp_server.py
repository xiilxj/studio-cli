#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Studio CLI 轻量级标准 stdio MCP Server (`studio-mcp`)
零额外依赖，供 Antigravity / Claude Code / Cursor / Codex 等任意 Agent 直接调用 Google AI Studio 全模型。
暴露工具：
  - studio_ask: 调用指定模型（支持参考图路径上传、防串台独立标签页、生图自动落盘）
  - studio_list_models: 枚举或刷新可用模型列表
  - studio_status: 查询 9223 后台 Chrome 与登录态状态
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any, Dict

from .cli import _ask_async, _fetch_models_async
from .config import load_config, load_models_cache, save_models_cache
from .daemon import ChromeDaemon

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stdin, "reconfigure"):
    sys.stdin.reconfigure(encoding="utf-8", errors="replace")

TOOLS = [
    {
        "name": "studio_ask",
        "description": (
            "Call any Google AI Studio model headlessly via local Chrome CDP (anti-cross-talk isolated tab). "
            "Supports fuzzy model names (e.g. 'neon', '3.8-flash', 'nano banana 3', 'gemini-nano-banana-3'), "
            "optional local reference image uploads, and auto-saves generated images to disk."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string", "description": "Prompt text to send to the model."},
                "model": {
                    "type": "string",
                    "description": "Model name or ID (e.g. 'gemini-4-neon', 'neon', 'gemini-nano-banana-3').",
                },
                "images": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional local image file paths to upload as reference images.",
                },
                "system": {"type": "string", "description": "Optional system instructions."},
                "session": {
                    "type": "string",
                    "description": "Optional named session for multi-turn continuity. Omit for strict ephemeral tab isolation.",
                },
                "timeout": {"type": "integer", "default": 120, "description": "Timeout in seconds."},
                "out_dir": {"type": "string", "description": "Optional directory to save generated images."},
            },
            "required": ["prompt"],
        },
    },
    {
        "name": "studio_list_models",
        "description": "List available models from Google AI Studio (uses cache unless refresh=true).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "refresh": {"type": "boolean", "default": False, "description": "Force re-scrape from AI Studio."},
                "filter": {"type": "string", "description": "Optional substring filter (e.g. 'banana', 'neon')."},
            },
        },
    },
    {
        "name": "studio_status",
        "description": "Check headless Chrome CDP status, login redirect state, and cached model count.",
        "inputSchema": {"type": "object", "properties": {}},
    },
]


def _send(payload: Dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


async def _handle_tool(name: str, args: Dict[str, Any]) -> Dict[str, Any]:
    cfg = load_config()
    mode = str(cfg.get("mode", "headless"))

    if name == "studio_status":
        daemon = ChromeDaemon(cfg)
        ready = daemon.is_ready()
        info = {
            "port": daemon.port,
            "ready": ready,
            "chrome_path": cfg.get("chrome_path"),
            "user_data_dir": cfg.get("user_data_dir"),
            "login_redirect": daemon.check_login_redirect() if ready else None,
            "cached_models_count": len(load_models_cache()),
        }
        return {"content": [{"type": "text", "text": json.dumps(info, ensure_ascii=False, indent=2)}]}

    if name == "studio_list_models":
        refresh = bool(args.get("refresh", False))
        flt = str(args.get("filter") or "").strip().lower()
        models = load_models_cache()
        if refresh or not models:
            models = await _fetch_models_async(cfg, mode)
            if models:
                save_models_cache(models)
        if flt:
            models = [
                m for m in models
                if flt in str(m.get("name", "")).lower() or flt in str(m.get("id", "")).lower()
            ]
        return {"content": [{"type": "text", "text": json.dumps(models, ensure_ascii=False, indent=2)}]}

    if name == "studio_ask":
        prompt = str(args.get("prompt") or "").strip()
        if not prompt:
            return {"isError": True, "content": [{"type": "text", "text": "prompt cannot be empty"}]}
        image_paths = [Path(p) for p in (args.get("images") or []) if p]
        out_dir = Path(args["out_dir"]) if args.get("out_dir") else Path(cfg["image_save_dir"])
        res = await _ask_async(
            cfg=cfg,
            prompt=prompt,
            model_query=str(args.get("model") or ""),
            system_prompt=str(args.get("system") or ""),
            temperature=None,
            timeout=float(args.get("timeout") or cfg.get("timeout", 120)),
            stream=False,
            mode=mode,
            session_name=str(args.get("session") or ""),
            continue_last=False,
            keep_tab=False,
            image_dir=out_dir,
            input_images=image_paths,
        )
        return {"content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False, indent=2)}]}

    return {"isError": True, "content": [{"type": "text", "text": f"Unknown tool: {name}"}]}


async def _serve() -> None:
    loop = asyncio.get_running_loop()
    for line in iter(sys.stdin.readline, ""):
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except Exception:
            continue
        msg_id = req.get("id")
        method = req.get("method")
        params = req.get("params") or {}

        if method == "initialize":
            _send({
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "studio-cli", "version": "1.0.0"},
                },
            })
        elif method == "notifications/initialized":
            continue
        elif method == "tools/list":
            _send({"jsonrpc": "2.0", "id": msg_id, "result": {"tools": TOOLS}})
        elif method == "tools/call":
            try:
                res = await _handle_tool(str(params.get("name")), dict(params.get("arguments") or {}))
            except Exception as exc:
                res = {"isError": True, "content": [{"type": "text", "text": str(exc)}]}
            _send({"jsonrpc": "2.0", "id": msg_id, "result": res})
        else:
            _send({
                "jsonrpc": "2.0",
                "id": msg_id,
                "error": {"code": -32601, "message": f"Method not found: {method}"},
            })
    _ = loop


def main() -> None:
    asyncio.run(_serve())


if __name__ == "__main__":
    main()
