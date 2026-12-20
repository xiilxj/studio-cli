# Studio CLI (`studio`)

<p align="left">
  <strong>Headless Google AI Studio CLI, Interactive REPL, Agent Skill &amp; MCP Server</strong><br/>
  无头操控 Google AI Studio 全部模型的终端 CLI —— 免开网页、严格防串台、编号切模型、直接贴图上传、自带 MCP Server 与 Agent Skill。
</p>

---

## Highlights / 核心特性

- **Headless CDP / 免开网页**：复用本地 Chrome / Chromium / Edge 登录态（默认 `--headless=new` 静默无弹窗），自动探测 Windows / macOS / Linux 浏览器路径。
- **All Models / 全量模型动态枚举**：自动抓取当前账号在 AI Studio 可见的全部模型（`Gemini Neon`、`Gemini Carbon`、`Gemini Helium`、`Gemini 3.8 Flash`、`Nano Banana 3` / `2.1` / `Pro`、`Lyria 4`、`Gemma 4` 等）。
- **Anti-Cross-Talk / 严格防串台**：每次 `ask` 默认独占新建独立临时标签页并在完成后自动销毁；多轮对话支持 `--session <name>` 独立命名标签页隔离。
- **Interactive UI / 精致交互终端**：直接敲 `studio` 进入交互模式，左上角 24-bit 渐变像素风 **`STUDIO`** 标志。
- **Numbered Picker / 编号秒切模型**：输入 `/models` 列出带编号与 `[生图]` 标记的模型表，直接输编号即可切换（或 `/m 12`）。
- **Paste-to-Upload / 直接粘贴路径传图**：把本地图片路径直接粘进终端回车即可挂载参考图，无需手打 `/img`；生图模型输出的高清图自动保存到本地 `~/.studio-cli/outputs/images/`。
- **Agent-Ready / 原生支持任意 Agent**：内置 `studio-mcp`（零依赖 stdio MCP Server）与 `skills/studio-cli/SKILL.md`，可接入 Antigravity / Claude Code / Cursor / Codex。

---

## Quick Install / 一键安装

### Requirements
- Python `>= 3.10`
- Google Chrome, Chromium, or Microsoft Edge installed locally

### Install via pip (recommended)
```bash
git clone https://github.com/xiilxj/studio-cli.git
cd studio-cli

# Windows (PowerShell)
.\install.ps1

# macOS / Linux
chmod +x install.sh && ./install.sh
```

Or install directly from GitHub:
```bash
pip install git+https://github.com/xiilxj/studio-cli.git
```

*(Optionally use `pipx install git+https://github.com/xiilxj/studio-cli.git` or `uv tool install git+https://github.com/xiilxj/studio-cli.git` for isolated global install.)*

---

## First-Time Login / 首次登录

```bash
studio login
```
This opens a visible browser window bound to `~/.studio-cli/chrome-profile` (override via `STUDIO_CHROME_PROFILE`). Sign in to your Google account once, close the window (or run `studio stop`), and every future call runs completely headless.

---

## Usage / 使用方法

### 1. Interactive Terminal / 交互对话模式
```bash
studio
```
Built-in slash commands:
- `/models [keyword]` — 列出编号模型表，直接输编号切换（如 `12`）
- `/m <number|name>` — 快捷切模型（如 `/m 12`、`/m neon`），自动开新会话防串台
- `/refresh` — 强制从 AI Studio 重新抓取模型列表
- **Paste image path directly** — 直接粘贴图片路径回车即自动挂载参考图
- `/clear-img` — 清空待发参考图
- `/new` / `/session <name>` — 新建或切换独立命名会话
- `/sys <prompt>` — 设置 System Instructions
- `/status` / `/help` / `/exit`

### 2. One-Shot CLI / 单条命令（适合脚本与管道）
```bash
# 文本 / 代码 / 推理（默认临时独立标签页防串台）
studio ask "Explain quicksort in 3 bullets" -m neon -v
studio ask "Review this script" -m carbon -f ./app.py -v
cat error.log | studio ask "Summarize the root cause" -m 3.8-flash --stdin

# 参考图上传 + Nano Banana 3 生图
studio ask "Draw a dynamic anime illustration keeping the exact character design" \
  -m gemini-nano-banana-3 \
  -i ./ref.png \
  --out-dir ./outputs/images \
  -v --timeout 120

# 结构化 JSON 输出
studio ask "Return ok" -m neon --json
```

### 3. Environment Variables / 环境变量覆盖
| Variable | Default | Description |
| :--- | :--- | :--- |
| `STUDIO_HOME` | `~/.studio-cli` | 配置、模型缓存、日志与默认生图保存目录 |
| `STUDIO_CHROME_PATH` | auto-detect | 手动指定 Chrome / Chromium / Edge 路径 |
| `STUDIO_CHROME_PROFILE` | `~/.studio-cli/chrome-profile` | 复用已有登录态 Chrome User Data 目录 |
| `STUDIO_CDP_PORT` | `9223` | CDP 调试端口 |
| `STUDIO_MODE` | `headless` | `headless` / `hidden` / `visible` |

---

## Agent Integration / Agent 调用集成

### Option A: MCP Server (`studio-mcp`)
Add to your MCP config (Antigravity, Claude Desktop, Cursor, etc.):
```json
{
  "mcpServers": {
    "studio-cli": {
      "command": "studio-mcp"
    }
  }
}
```
Exposed tools:
- `studio_ask(prompt, model?, images?, system?, session?, timeout?, out_dir?)`
- `studio_list_models(refresh?, filter?)`
- `studio_status()`

### Option B: Agent Skill
Copy `skills/studio-cli/` into your agent's skills directory (e.g., `~/.gemini/config/skills/studio-cli/` or `~/.claude/skills/studio-cli/`).

---

## Disclaimer / 说明
This project automates your own local browser session for personal developer productivity via Chrome DevTools Protocol (CDP). Do not commit your `~/.studio-cli/chrome-profile` or cookies.

## License
MIT
