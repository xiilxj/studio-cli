---
name: studio-cli
description: "Use the local headless Studio CLI (`studio` / `studio-mcp`) to call any Google AI Studio model via Chrome CDP (Gemini Neon, Carbon, Helium, 3.8 Flash, Nano Banana 3/2.1/Pro image generation, Lyria, Gemma 4, etc.) with strict tab isolation, arbitrary reference image uploads (-i), and auto-saved generated images."
---

# Studio CLI Agent Skill

## Commands

```bash
# Check status and discover models
studio status
studio models --refresh
studio models -k banana

# Isolated ephemeral text/code/reasoning call (anti-cross-talk by default)
studio ask "Your prompt here" -m neon -v --timeout 90
studio ask "Review this file" -m carbon -f ./target.py -v

# Image generation / editing with ANY user-provided reference image path
studio ask "Draw a dynamic anime illustration keeping the exact character design" \
  -m gemini-nano-banana-3 \
  -i "/path/to/reference.png" \
  --out-dir "./outputs/images" \
  -v --timeout 120

# Multi-turn named session (isolated from other tasks)
studio ask "Remember token ALPHA" -m neon --session task_a
studio ask "What was the token?" -m neon --session task_a

# Interactive REPL (top-left pixel STUDIO logo, numbered /models picker, paste image path)
studio
```

## MCP Server (recommended for structured Agent calls)

Register `studio-mcp` in your agent's MCP config:

```json
{
  "mcpServers": {
    "studio-cli": {
      "command": "studio-mcp"
    }
  }
}
```

Tools exposed: `studio_ask`, `studio_list_models`, `studio_status`.

## Rules for Agents
1. Keep default ephemeral tab isolation (omit `--continue`) when running concurrent or unrelated tasks.
2. Never hardcode reference image paths; always pass the path provided by the user.
3. If `accounts.google.com` redirect or permission error appears, instruct the user to run `studio login` once in a visible terminal to authenticate their Google AI Studio account.
