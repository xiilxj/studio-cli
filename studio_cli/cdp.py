# -*- coding: utf-8 -*-
"""
Google AI Studio 原生 CDP 客户端
核心能力：
  1. 独立标签页级会话隔离（防串台：每次默认新开专属 Target，完成后自动关闭）；
  2. 动态枚举 AI Studio 全部可用模型（兼容文本、推理 Neon、Argon、生图 Nano Banana 3 等）；
  3. 精确切换模型（URL ?model=<id> 直跳 + 下拉面板点击兜底 + 回读确认实际生效模型）；
  4. 支持 System Prompt、Temperature 参数注入；
  5. 支持流式文本提取 + 思考态判定 + 生图模型生成图片自动抓取落盘（PNG/JPG/WebP）。
"""

from __future__ import annotations

import asyncio
import base64
import json
import re
import time
import urllib.parse
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import websockets

from .config import AI_STUDIO_BASE_URL, ensure_dirs


class LoginRequiredError(RuntimeError):
    """AI Studio 未登录或 Cookie 失效，需要用户执行一次 studio login。"""


class AIStudioCDPClient:
    """面向单个 AI Studio 标签页的原生 CDP 控制器。"""

    def __init__(self, ws_url: str):
        self.ws_url = ws_url
        self._cmd_id = 0
        self.ws: Any = None

    async def __aenter__(self) -> "AIStudioCDPClient":
        self.ws = await websockets.connect(
            self.ws_url,
            ping_interval=None,
            max_size=64 * 1024 * 1024,  # 放大上限，支持抓取高清生成图片 Base64
        )
        await self.send("Runtime.enable")
        await self.send("Page.enable")
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        if self.ws is not None:
            try:
                await self.ws.close()
            except Exception:
                pass
            self.ws = None

    def _next_id(self) -> int:
        self._cmd_id += 1
        return self._cmd_id

    async def send(self, method: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """发送 CDP 命令并严格按 ID 匹配响应。"""
        cid = self._next_id()
        await self.ws.send(json.dumps({"id": cid, "method": method, "params": params or {}}))
        while True:
            raw = await self.ws.recv()
            msg = json.loads(raw)
            if msg.get("id") == cid:
                if "error" in msg:
                    raise RuntimeError(f"CDP {method} 失败: {msg['error']}")
                return msg.get("result", {})

    async def eval_js(self, script: str, await_promise: bool = True) -> Any:
        """在页面上下文执行 JS 并返回 JSON 可序列化结果。"""
        res = await self.send(
            "Runtime.evaluate",
            {
                "expression": script,
                "awaitPromise": await_promise,
                "returnByValue": True,
            },
        )
        val = res.get("result", {})
        if val.get("subtype") == "error":
            raise RuntimeError(f"JS 执行异常: {val.get('description') or val}")
        return val.get("value")

    async def navigate(self, url: str, wait_ready: float = 25.0) -> str:
        """导航到指定 URL 并等待页面核心 UI 就绪或检测到登录页。"""
        await self.send("Page.navigate", {"url": url})
        deadline = time.time() + wait_ready
        await asyncio.sleep(1.0)
        while time.time() < deadline:
            state = await self.eval_js(
                """
                (() => {
                    const href = window.location.href || '';
                    if (href.includes('accounts.google.com')) {
                        return { status: 'login', href };
                    }
                    const hasInput = !!(
                        document.querySelector('textarea[placeholder*="Start typing"]') ||
                        document.querySelector('textarea[placeholder*="prompt"]') ||
                        document.querySelector('ms-prompt-input textarea') ||
                        document.querySelector('textarea') ||
                        document.querySelector('div[contenteditable="true"]')
                    );
                    const hasSelector = !!document.querySelector(
                        'ms-model-selector button, .model-selector-btn, [data-testid="model-selector"], button.model-selector-card'
                    );
                    return {
                        status: (hasInput || hasSelector) ? 'ready' : 'loading',
                        hasInput,
                        hasSelector,
                        href,
                        readyState: document.readyState
                    };
                })()
                """
            )
            if isinstance(state, dict):
                if state.get("status") == "login":
                    raise LoginRequiredError(
                        f"Google AI Studio 跳转到了登录页 ({state.get('href')})。请先执行 `studio login` 登录一次。"
                    )
                if state.get("status") == "ready":
                    await asyncio.sleep(0.6)
                    return str(state.get("href", url))
            await asyncio.sleep(0.5)
        href = await self.eval_js("window.location.href") or url
        if "accounts.google.com" in str(href).lower():
            raise LoginRequiredError("需要登录 Google 账号，请先执行 `studio login`。")
        return str(href)

    async def native_click(self, x: float, y: float) -> None:
        """硬件级真实鼠标点击。"""
        await self.send("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y})
        await asyncio.sleep(0.04)
        await self.send(
            "Input.dispatchMouseEvent",
            {"type": "mousePressed", "x": x, "y": y, "button": "left", "clickCount": 1},
        )
        await asyncio.sleep(0.05)
        await self.send(
            "Input.dispatchMouseEvent",
            {"type": "mouseReleased", "x": x, "y": y, "button": "left", "clickCount": 1},
        )

    async def native_enter(self, ctrl: bool = False) -> None:
        """硬件级 Enter / Ctrl+Enter 按键。"""
        modifiers = 2 if ctrl else 0
        await self.send(
            "Input.dispatchKeyEvent",
            {
                "type": "rawKeyDown",
                "windowsVirtualKeyCode": 13,
                "key": "Enter",
                "code": "Enter",
                "modifiers": modifiers,
                "text": "\r",
                "unmodifiedText": "\r",
            },
        )
        await asyncio.sleep(0.05)
        await self.send(
            "Input.dispatchKeyEvent",
            {
                "type": "keyUp",
                "windowsVirtualKeyCode": 13,
                "key": "Enter",
                "code": "Enter",
                "modifiers": modifiers,
            },
        )

    async def native_escape(self) -> None:
        """按下 Escape 关闭弹出的模型面板。"""
        await self.send(
            "Input.dispatchKeyEvent",
            {"type": "rawKeyDown", "windowsVirtualKeyCode": 27, "key": "Escape", "code": "Escape"},
        )
        await asyncio.sleep(0.04)
        await self.send(
            "Input.dispatchKeyEvent",
            {"type": "keyUp", "windowsVirtualKeyCode": 27, "key": "Escape", "code": "Escape"},
        )

    async def get_active_model(self) -> str:
        """读取当前页面实际激活的模型名称或 ID。"""
        res = await self.eval_js(
            """
            (() => {
                const u = new URL(window.location.href);
                const modelParam = u.searchParams.get('model');
                const btn = document.querySelector(
                    'ms-model-selector button, .model-selector-btn, [data-testid="model-selector"], button.model-selector-card'
                );
                const btnText = btn ? (btn.innerText || '').replace(/\\s+/g, ' ').trim() : '';
                if (btnText && modelParam) return `${btnText} (${modelParam})`;
                return btnText || modelParam || 'unknown';
            })()
            """
        )
        return str(res or "unknown")

    async def open_model_selector(self) -> bool:
        """尝试点击打开右侧/顶部的模型选择器面板。"""
        rect = await self.eval_js(
            """
            (() => {
                const candidates = [
                    'ms-model-selector button',
                    'button.model-selector-card',
                    '.model-selector-btn',
                    '[data-testid="model-selector"]',
                    'button[aria-label*="model" i]',
                    'button[aria-label*="Select" i]',
                ];
                for (const sel of candidates) {
                    const el = document.querySelector(sel);
                    if (el) {
                        const r = el.getBoundingClientRect();
                        if (r.width > 10 && r.height > 10) {
                            return { x: r.x + r.width / 2, y: r.y + r.height / 2 };
                        }
                    }
                }
                return null;
            })()
            """
        )
        if not rect:
            return False
        await self.native_click(rect["x"], rect["y"])
        await asyncio.sleep(0.8)
        return True

    async def list_models(self) -> List[Dict[str, str]]:
        """
        动态抓取当前账号在 Google AI Studio 面板中可见的所有模型。
        会尝试点击类别 Tab（如 All / Featured / Images / Audio 等）并汇总去重。
        """
        opened = await self.open_model_selector()
        if not opened:
            return []

        # 尽量点开所有分类 Tab（若存在），确保不漏掉 Nano Banana / Imagen / Neon 等模型
        tab_rects = await self.eval_js(
            """
            (() => {
                const panel = document.querySelector(
                    'ms-model-carousel, .cdk-overlay-pane, [role="dialog"], ms-model-selector-panel'
                ) || document;
                const btns = Array.from(panel.querySelectorAll('button, [role="tab"]'));
                const tabs = [];
                for (const b of btns) {
                    const t = (b.innerText || '').trim();
                    if (!t || t.length > 24) continue;
                    if (/^(all|featured|gemini|images?|imagen|audio|video|gemma|live|thinking|nano|other)$/i.test(t)) {
                        const r = b.getBoundingClientRect();
                        if (r.width > 0 && r.height > 0) {
                            tabs.push({ label: t, x: r.x + r.width / 2, y: r.y + r.height / 2 });
                        }
                    }
                }
                return tabs;
            })()
            """
        ) or []

        extract_js = """
        (() => {
            const panel = document.querySelector(
                'ms-model-carousel, .cdk-overlay-pane, [role="dialog"], ms-model-selector-panel'
            ) || document;
            const items = Array.from(panel.querySelectorAll(
                'ms-model-card, [role="option"], [role="menuitem"], .model-option, button.content-button, div.model-card'
            ));
            const iconRe = /^(spark|audio_magic_eraser|image_edit_auto|video_camera_front|video_spark|music_note|auto_awesome|bolt|psychology|mic|graphic_eq|image|smart_toy|code|science|info|attach_money|new|paid)$/i;
            const out = [];
            for (const el of items) {
                const raw = (el.innerText || '').replace(/\\r/g, '').trim();
                if (!raw || raw.length < 3 || raw.length > 400) continue;
                const lines = raw.split('\\n').map(s => s.trim()).filter(Boolean);
                // 跳过 Material 图标连字与徽章标签，取真正的人类可读模型名称
                const name = lines.find(s => !iconRe.test(s) && s.length > 2) || lines[0] || '';
                if (!name || name.length > 80) continue;
                // 抓取内部 model id 并剥离 carousel DOM 前缀（如 model-carousel-row-models/）
                let mid = el.getAttribute('data-model-id')
                    || el.getAttribute('data-value')
                    || el.id
                    || '';
                mid = mid.replace(/^model-carousel-row-(models[/])?/i, '').replace(/^models[/]/i, '').trim();
                if (!mid || mid.startsWith('mat-')) {
                    const m = raw.match(/(gemini-[a-z0-9._-]+|imagen-[a-z0-9._-]+|gemma-[a-z0-9._-]+|nano[-_ ]?banana[-_ a-z0-9.]*|veo-[a-z0-9._-]+|lyria-[a-z0-9._-]+)/i);
                    mid = m ? m[1].toLowerCase().replace(/\\s+/g, '-') : '';
                }
                if (!mid) {
                    mid = name.toLowerCase().replace(/[^a-z0-9.]+/g, '-').replace(/^-|-$/g, '');
                }
                const descLines = lines.filter(s => s !== name && !iconRe.test(s));
                const desc = descLines.join(' | ').slice(0, 140);
                out.push({ id: mid, name, description: desc });
            }
            return out;
        })()
        """

        merged: Dict[str, Dict[str, str]] = {}

        # 先抓当前可见列表
        initial = await self.eval_js(extract_js) or []
        for m in initial:
            key = (m.get("name") or m.get("id") or "").lower()
            if key and key not in merged:
                merged[key] = m

        # 依次点击分类标签补充
        for tab in tab_rects:
            try:
                await self.native_click(tab["x"], tab["y"])
                await asyncio.sleep(0.45)
                rows = await self.eval_js(extract_js) or []
                for m in rows:
                    key = (m.get("name") or m.get("id") or "").lower()
                    if key and key not in merged:
                        m["category"] = tab.get("label", "")
                        merged[key] = m
            except Exception:
                continue

        await self.native_escape()
        await asyncio.sleep(0.2)
        return list(merged.values())

    async def select_model_via_ui(self, query: str) -> bool:
        """在 UI 模型面板中模糊查找并点击目标模型（用于 Nano Banana 3、Neon 等显示名模型）。"""
        opened = await self.open_model_selector()
        if not opened:
            return False

        # 如果面板有搜索框，直接填入关键词缩小范围
        escaped_q = json.dumps(query.strip())
        await self.eval_js(
            f"""
            (() => {{
                const panel = document.querySelector('.cdk-overlay-pane, [role="dialog"], ms-model-selector-panel') || document;
                const search = panel.querySelector('input[type="search"], input[placeholder*="Search" i], input[aria-label*="Search" i], input');
                if (search) {{
                    search.focus();
                    search.value = {escaped_q};
                    search.dispatchEvent(new Event('input', {{ bubbles: true }}));
                    search.dispatchEvent(new Event('change', {{ bubbles: true }}));
                    return true;
                }}
                return false;
            }})()
            """
        )
        await asyncio.sleep(0.5)

        rect = await self.eval_js(
            f"""
            (() => {{
                const q = {escaped_q}.toLowerCase();
                const qc = q.replace(/[\\s_-]+/g, '');
                const panel = document.querySelector('.cdk-overlay-pane, [role="dialog"], ms-model-selector-panel, ms-model-carousel') || document;
                const items = Array.from(panel.querySelectorAll(
                    'ms-model-card, [role="option"], [role="menuitem"], .model-option, button.content-button, div.model-card'
                ));
                let best = null;
                let bestScore = 0;
                for (const el of items) {{
                    const raw = (el.innerText || '').toLowerCase();
                    const rawc = raw.replace(/[\\s_-]+/g, '');
                    let score = 0;
                    if (raw.includes(q)) score = 100 - Math.min(raw.length, 60) / 10;
                    else if (qc && rawc.includes(qc)) score = 80 - Math.min(raw.length, 60) / 10;
                    if (score > bestScore) {{
                        const r = el.getBoundingClientRect();
                        if (r.width > 10 && r.height > 10) {{
                            bestScore = score;
                            best = {{ x: r.x + r.width / 2, y: r.y + r.height / 2, text: (el.innerText || '').split('\\n')[0] }};
                        }}
                    }}
                }}
                return best;
            }})()
            """
        )
        if not rect:
            await self.native_escape()
            return False

        await self.native_click(rect["x"], rect["y"])
        await asyncio.sleep(0.8)
        return True

    async def set_system_prompt(self, system_text: str) -> bool:
        """设置 System Instructions（如界面存在输入框）。"""
        if not system_text:
            return False
        escaped = json.dumps(system_text)
        res = await self.eval_js(
            f"""
            (() => {{
                const selectors = [
                    'textarea[aria-label*="System" i]',
                    'textarea[placeholder*="system" i]',
                    'ms-system-instructions textarea',
                ];
                let el = null;
                for (const s of selectors) {{
                    el = document.querySelector(s);
                    if (el) break;
                }}
                if (!el) return false;
                el.focus();
                el.value = {escaped};
                el.dispatchEvent(new Event('input', {{ bubbles: true }}));
                el.dispatchEvent(new Event('change', {{ bubbles: true }}));
                return true;
            }})()
            """
        )
        return bool(res)

    async def set_temperature(self, temp: float) -> bool:
        """设置 Temperature 参数（如界面右侧栏存在数值框）。"""
        res = await self.eval_js(
            f"""
            (() => {{
                const inputs = Array.from(document.querySelectorAll('input[type="number"], input[aria-label*="Temperature" i]'));
                const el = inputs.find(i => (i.getAttribute('aria-label') || '').toLowerCase().includes('temperature'))
                    || inputs.find(i => i.max === '2' || i.max === '2.0');
                if (!el) return false;
                el.focus();
                el.value = '{temp}';
                el.dispatchEvent(new Event('input', {{ bubbles: true }}));
                el.dispatchEvent(new Event('change', {{ bubbles: true }}));
                return true;
            }})()
            """
        )
        return bool(res)

    async def _save_generated_images(
        self,
        latest_turn_images: List[Dict[str, str]],
        save_dir: Path,
        model_tag: str,
    ) -> List[str]:
        """将模型生成的 data URL / blob 图片抓取并保存为本地文件。"""
        ensure_dirs()
        save_dir.mkdir(parents=True, exist_ok=True)
        saved_paths: List[str] = []
        ts = time.strftime("%Y%m%d_%H%M%S")
        safe_tag = re.sub(r"[^a-zA-Z0-9_-]+", "_", model_tag).strip("_")[:32] or "img"

        for idx, img_info in enumerate(latest_turn_images, start=1):
            src = img_info.get("src", "")
            data_url = img_info.get("dataUrl", "")
            b64_source = data_url or (src if src.startswith("data:image/") else "")
            if not b64_source or "," not in b64_source:
                continue
            header, b64_body = b64_source.split(",", 1)
            ext = "png"
            if "jpeg" in header or "jpg" in header:
                ext = "jpg"
            elif "webp" in header:
                ext = "webp"
            try:
                raw = base64.b64decode(b64_body)
                out_file = save_dir / f"{ts}_{safe_tag}_{idx}.{ext}"
                out_file.write_bytes(raw)
                saved_paths.append(str(out_file))
            except Exception:
                continue
        return saved_paths

    async def upload_images(self, image_paths: List[Path]) -> int:
        """
        通过原生 CDP DOM.setFileInputFiles 向 AI Studio 上传本地参考图片（用于 Nano Banana 图生图/一致性编辑）。
        若页面尚未渲染隐藏的 <input type="file">，会自动尝试点击添加/上传按钮触发。
        """
        abs_paths = [str(p.resolve()) for p in image_paths if p.exists()]
        if not abs_paths:
            return 0

        await self.send("DOM.enable")

        async def _find_file_input_node_id() -> int:
            doc = await self.send("DOM.getDocument", {"depth": -1, "pierce": True})
            root_id = doc.get("root", {}).get("nodeId", 0)
            if not root_id:
                return 0
            q = await self.send(
                "DOM.querySelectorAll",
                {"nodeId": root_id, "selector": 'input[type="file"]'},
            )
            node_ids = q.get("nodeIds") or []
            return int(node_ids[-1]) if node_ids else 0

        node_id = await _find_file_input_node_id()
        if not node_id:
            # 尝试点击上传/添加素材按钮，让 Angular 动态挂载 <input type="file">
            btn_rect = await self.eval_js(
                """
                (() => {
                    const btn = document.querySelector(
                        'button[aria-label*="Insert" i], button[aria-label*="Add" i], button[aria-label*="Upload" i], button[aria-label*="attach" i], ms-add-chunk-menu button'
                    );
                    if (!btn) return null;
                    const r = btn.getBoundingClientRect();
                    return (r.width > 0 && r.height > 0) ? { x: r.x + r.width / 2, y: r.y + r.height / 2 } : null;
                })()
                """
            )
            if btn_rect:
                await self.native_click(btn_rect["x"], btn_rect["y"])
                await asyncio.sleep(0.5)
                node_id = await _find_file_input_node_id()

        if not node_id:
            raise RuntimeError("未找到 AI Studio 页面中的文件上传控件 input[type=file]")

        await self.send("DOM.setFileInputFiles", {"nodeId": node_id, "files": abs_paths})
        await asyncio.sleep(1.2)
        await self.native_escape()
        await asyncio.sleep(0.3)
        return len(abs_paths)

    async def ask(
        self,
        prompt: str,
        model_id: str = "",
        model_query: str = "",
        system_prompt: str = "",
        temperature: Optional[float] = None,
        timeout: float = 180.0,
        stream_cb: Optional[Callable[[str], None]] = None,
        save_images: bool = True,
        image_dir: Optional[Path] = None,
        input_images: Optional[List[Path]] = None,
        navigate_new: bool = True,
    ) -> Dict[str, Any]:
        """
        向指定模型发送 Prompt 并等待完整输出（支持文本流式与生图自动落盘）。
        """
        # 1. 如为新会话模式，先导航到干净的 new_chat?model=<id>
        if navigate_new:
            target_url = AI_STUDIO_BASE_URL
            if model_id:
                target_url = f"{AI_STUDIO_BASE_URL}?model={urllib.parse.quote(model_id)}"
            await self.navigate(target_url)

        # 2. 若需要按显示名切换（如 Nano Banana 3 / Neon），再用 UI 下拉选择器精确点击
        if model_query:
            active_now = (await self.get_active_model()).lower()
            mq_compact = re.sub(r"[\s_-]+", "", model_query.lower())
            an_compact = re.sub(r"[\s_-]+", "", active_now)
            if mq_compact not in an_compact:
                await self.select_model_via_ui(model_query)

        confirmed_model = await self.get_active_model()

        # 3. 可选注入系统提示词 / 温度
        if system_prompt:
            await self.set_system_prompt(system_prompt)
        if temperature is not None:
            await self.set_temperature(temperature)

        # 4. 可选上传参考图片（用于 Nano Banana / 图生图 / 角色一致性）
        if input_images:
            await self.upload_images(input_images)

        # 5. 记录发送前轮次基准，严防把上一轮结果错抓成当前结果（防串台）
        init_count = await self.eval_js(
            "(() => document.querySelectorAll('ms-chat-turn').length)()"
        ) or 0

        # 5. 使用原生点击聚焦 + CDP Input.insertText 注入 Prompt（确保 Angular 表单响应）
        input_info = await self.eval_js(
            """
            (() => {
                const inputEl = document.querySelector('textarea[aria-label*="prompt" i]')
                    || document.querySelector('textarea[placeholder*="Start typing"]')
                    || document.querySelector('textarea[placeholder*="prompt"]')
                    || document.querySelector('ms-prompt-input textarea')
                    || document.querySelector('textarea')
                    || document.querySelector('div[contenteditable="true"]');
                if (!inputEl) return { success: false, error: '未找到 AI Studio 输入框' };
                inputEl.focus();
                const r = inputEl.getBoundingClientRect();
                return {
                    success: true,
                    x: r.x + r.width / 2,
                    y: r.y + r.height / 2,
                };
            })()
            """
        )
        if not isinstance(input_info, dict) or not input_info.get("success"):
            err = input_info.get("error") if isinstance(input_info, dict) else "未知错误"
            raise RuntimeError(f"提示词注入失败: {err}")

        await self.native_click(input_info["x"], input_info["y"])
        await asyncio.sleep(0.15)
        await self.send("Input.insertText", {"text": prompt})
        await asyncio.sleep(0.35)

        btn_rect = await self.eval_js(
            """
            (() => {
                const runBtn = document.querySelector('button.ctrl-enter-submits, button[class*="ctrl-enter"]')
                    || Array.from(document.querySelectorAll('button')).find(b => {
                        const t = b.innerText || '';
                        return t.includes('Run') && (t.includes('Ctrl') || b.className.includes('primary'));
                    });
                if (!runBtn || runBtn.disabled) return null;
                const r = runBtn.getBoundingClientRect();
                if (r.width > 0 && r.height > 0) {
                    return { x: r.x + r.width / 2, y: r.y + r.height / 2 };
                }
                return null;
            })()
            """
        )
        if btn_rect:
            await self.native_click(btn_rect["x"], btn_rect["y"])
        else:
            await self.native_enter(ctrl=True)

        # 6. 轮询等待生成开始与完成（兼容文本、Deep Think 思考与生图 <img>）
        check_js = f"""
        (async () => {{
            const href = window.location.href || '';
            if (href.includes('accounts.google.com')) return {{ loginRequired: true }};

            const stopBtn = Array.from(document.querySelectorAll('button')).find(
                b => b.innerText && b.innerText.includes('Stop')
            ) || document.querySelector('button[aria-label*="Stop"], button.stop-button, .spinner');

            const allTurns = Array.from(document.querySelectorAll('ms-chat-turn'));
            if (allTurns.length <= {init_count}) {{
                return {{ isGenerating: true, text: '', images: [], turnCount: allTurns.length }};
            }}
            const modelTurns = allTurns.filter(t => !t.querySelector('.user, .user-prompt-container'));
            if (modelTurns.length === 0) {{
                return {{ isGenerating: true, text: '', images: [], turnCount: allTurns.length }};
            }}
            const latest = modelTurns[modelTurns.length - 1];
            const contentNode = latest.querySelector('ms-cmark-node, .turn-content, ms-text-chunk') || latest;
            let text = (contentNode.innerText || contentNode.textContent || '').trim();
            text = text.replace(/^Model\\s+\\d+:\\d+\\s*/i, '').trim();

            // 扫描最新模型回复中的生成图片（兼容 Nano Banana 3 / Imagen 等）
            const imgs = Array.from(latest.querySelectorAll('img')).filter(img => {{
                const w = img.naturalWidth || img.width || 0;
                const h = img.naturalHeight || img.height || 0;
                return w >= 128 && h >= 128;
            }});
            const images = [];
            for (const img of imgs) {{
                const src = img.currentSrc || img.src || '';
                let dataUrl = '';
                if (src.startsWith('data:image/')) {{
                    dataUrl = src;
                }} else if (!stopBtn && src.startsWith('blob:')) {{
                    try {{
                        const resp = await fetch(src);
                        const blob = await resp.blob();
                        dataUrl = await new Promise((resolve) => {{
                            const fr = new FileReader();
                            fr.onloadend = () => resolve(fr.result || '');
                            fr.readAsDataURL(blob);
                        }});
                    }} catch (e) {{}}
                }} else if (!stopBtn && src.startsWith('http')) {{
                    try {{
                        const c = document.createElement('canvas');
                        c.width = img.naturalWidth;
                        c.height = img.naturalHeight;
                        const ctx = c.getContext('2d');
                        ctx.drawImage(img, 0, 0);
                        dataUrl = c.toDataURL('image/png');
                    }} catch (e) {{}}
                }}
                images.push({{ src: src.slice(0, 120), hasData: !!dataUrl, dataUrl }});
            }}

            return {{
                isGenerating: !!stopBtn,
                text,
                images,
                turnCount: allTurns.length,
            }};
        }})()
        """

        await asyncio.sleep(1.5)
        start_ts = time.monotonic()
        last_text = ""
        last_img_count = 0
        emitted_len = 0
        stable_rounds = 0
        started = False
        final_images_payload: List[Dict[str, str]] = []

        while True:
            elapsed = time.monotonic() - start_ts
            if elapsed > timeout:
                saved = []
                if save_images and final_images_payload and image_dir:
                    saved = await self._save_generated_images(final_images_payload, image_dir, confirmed_model)
                if last_text or saved:
                    return {
                        "model": confirmed_model,
                        "text": last_text,
                        "images": saved,
                        "elapsed": round(elapsed, 2),
                        "timed_out": True,
                    }
                raise TimeoutError(f"等待 {confirmed_model} 响应超时 ({timeout}s)")

            state = await self.eval_js(check_js)
            if not isinstance(state, dict):
                await asyncio.sleep(1.0)
                continue

            if state.get("loginRequired"):
                raise LoginRequiredError("会话被重定向到登录页，请执行 `studio login`。")

            is_gen = bool(state.get("isGenerating"))
            cur_text = str(state.get("text", ""))
            imgs = state.get("images") or []
            if imgs:
                final_images_payload = imgs

            if is_gen or cur_text or imgs:
                started = True

            # 流式增量回调
            if stream_cb and len(cur_text) > emitted_len:
                delta = cur_text[emitted_len:]
                stream_cb(delta)
                emitted_len = len(cur_text)

            if started and not is_gen and (cur_text or imgs):
                if cur_text == last_text and len(imgs) == last_img_count:
                    stable_rounds += 1
                    if stable_rounds >= 2:
                        saved = []
                        if save_images and imgs and image_dir:
                            saved = await self._save_generated_images(imgs, image_dir, confirmed_model)
                        return {
                            "model": confirmed_model,
                            "text": cur_text,
                            "images": saved,
                            "elapsed": round(elapsed, 2),
                            "timed_out": False,
                        }
                else:
                    stable_rounds = 0
                    last_text = cur_text
                    last_img_count = len(imgs)
            else:
                last_text = cur_text
                last_img_count = len(imgs)

            await asyncio.sleep(1.0)
