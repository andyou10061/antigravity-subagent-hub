# Antigravity SubAgent Hub

> Multi-vendor external sub-agent orchestration plugin for **Google Antigravity** (Linux, macOS & Windows).

English | [简体中文](./README.zh-CN.md)

[![Platform](https://img.shields.io/badge/platform-Linux%20%7C%20macOS%20%7C%20Windows%20(Beta)-blue)](#installation)
[![Python](https://img.shields.io/badge/python-%3E%3D3.11-green)](#requirements)
[![License: MIT](https://img.shields.io/badge/license-MIT-yellow)](./LICENSE)

**Antigravity SubAgent Hub** lets Google Antigravity dispatch parallel read-only codebase audits, document summaries, and isolated write tasks to external CLI coding agents (Qoder, Codex, Claude Code, Gemini CLI, Cursor Agent, GitHub Copilot CLI, OpenCode, Kimi, Qwen Code, CodeBuddy, Aider, Cline, Goose, Amp, Pi, or **any custom CLI agent**) as well as direct OpenAI/Anthropic-compatible HTTP APIs—complete with a persistent per-conversation live status capsule right inside Antigravity's titlebar.

<p align="center">
  <img src="./docs/assets/hub-dashboard.png" alt="Antigravity SubAgent Hub Dashboard" width="100%" />
</p>

---

## Features

- **16 Built-in Agents + Custom Agent Support**
  - Built-in adapters for **Qoder CLI (CN)**, **Codex CLI**, **Claude Code**, **Gemini CLI**, **Cursor Agent CLI**, **GitHub Copilot CLI**, **OpenCode**, **Kimi Code CLI**, **Qwen Code**, **CodeBuddy CLI**, **Aider**, **Cline CLI**, **Goose CLI**, **Amp CLI**, **Pi Coding Agent**, and **Direct HTTP API (OpenAI & Anthropic)**.
  - **Add any custom CLI Agent** either via the 1-line terminal helper (`bin/subagent-hub-add "<agent-command>"`, which auto-sniffs `--help` flags) or via the visual form in the sidebar.
- **Built-in `cc-switch` Style API Library & Browser OAuth Login**
  - Switch any supported CLI Agent between **Official Browser Login** (Linux `xdg-open`/desktop terminal, macOS `open`/`Terminal.app`, Windows Terminal / PowerShell / CMD) and **17 official/mainstream API presets** (OpenAI, Anthropic, Google Gemini, OpenRouter, OpenCode Zen, xAI, DeepSeek, Baidu Qianfan, Alibaba DashScope, Zhipu GLM, Moonshot Kimi, MiniMax, Volcengine Ark, SiliconFlow, Ollama, LM Studio, or custom endpoints).
- **Persistent Conversation-Scoped Live Capsule**
  - Appears inside Antigravity's titlebar **only for the conversation that spawned sub-agents**—hides immediately when switching chats and restores automatically when returning.
  - Once a conversation uses a sub-agent, all sub-agent tasks in that chat are permanently saved in `~/.config/subagent-hub/chat_history/<chat_id>.json`.
  - Supports **in-capsule task cancellation**, **chat history clearing**, **optional token / credit usage display**, and **live customizable colors, tint, border radius, size, and linger duration**.
- **Multi-Language UI & Capsule**
  - Follows Antigravity's display language by default (`auto`), or switch manually between **English**, **简体中文**, **繁體中文**, and **日本語**.
- **Safety, Isolation & Diagnostics**
  - **Delegation Policies**: `Proactive`, `Balanced`, or `Manual Only`, with configurable concurrency limits (`1–8`) and per-model custom rules auto-synced into plugin-scoped `rules/AGENTS.md` (clean uninstall; never alters your personal global rules).
  - **Write Isolation**: Choose between **Main Workspace Path Locks** or **Git Worktree Isolation** (parallel conflict-free writes that produce binary-safe `.patch` files merged atomically with `git apply --check`).
  - **Security**: Local `0600` secret storage (`~/.config/subagent-hub/secrets.json`), secret redaction in logs/errors, host sensitive env filtering, per-conversation ownership enforcement, process-group cancellation, and 2-failure circuit breakers.
  - **Doctor & Portable Backup**: One-click environment self-check (generates a sanitized Markdown report for GitHub Issues) and secret-free JSON export/import.
- **Optional GNOME Topbar HUD (Linux)**
  - Optional `systemd --user` AppIndicator tray icon (`--with-hud`) showing live wave progress across workspaces.

---

## Screenshots

<table>
  <tr>
    <td align="center" width="50%">
      <img src="./docs/assets/capsule-live.png" alt="Live Conversation Capsule in Antigravity Titlebar" width="100%" />
      <br />
      <sub><b>Persistent Per-Conversation Titlebar Capsule</b> — live progress, expandable task history, cancel &amp; clear</sub>
    </td>
    <td align="center" width="50%">
      <img src="./docs/assets/hub-api-library.png" alt="Built-in cc-switch API Library" width="100%" />
      <br />
      <sub><b>Built-in API Library (17 Presets)</b> — one-click switching between official OAuth and custom endpoints</sub>
    </td>
  </tr>
  <tr>
    <td align="center" width="50%">
      <img src="./docs/assets/hub-capsule-style.png" alt="Capsule Appearance and Token Settings" width="100%" />
      <br />
      <sub><b>Capsule Appearance &amp; Optional Token Display</b> — live preview, color presets, tint, radius &amp; scale</sub>
    </td>
    <td align="center" width="50%">
      <img src="./docs/assets/hub-custom-agent.png" alt="Add Custom CLI Agent via Terminal or Form" width="100%" />
      <br />
      <sub><b>Add Any Custom CLI Agent</b> — 1-line terminal auto-sniffer (<code>subagent-hub-add</code>) or visual form</sub>
    </td>
  </tr>
</table>

---

## Requirements

- **OS**: Linux, macOS, or Windows 10/11 (**Beta** — verified via GitHub Actions `windows-latest` CI; feedback welcome on Windows desktop capsule & CLI edge cases)
- **Python**: `>= 3.11`
- **Node.js**: `>= 22` (used by Antigravity's sidecar runtime for the conversation capsule)
- **Git**: Recommended for file-change auditing and Git Worktree write isolation

---

## Installation

### Linux & macOS

```bash
git clone https://github.com/andyou10061/antigravity-subagent-hub.git
cd antigravity-subagent-hub
./install.sh
```

On **Linux (GNOME)**, if you also want the optional system topbar indicator:

```bash
./install.sh --with-hud
```

### Windows (PowerShell 5.1+ / 7+)

```powershell
git clone https://github.com/andyou10061/antigravity-subagent-hub.git
cd antigravity-subagent-hub
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

> **Windows paths**: Config & secrets are stored in `%APPDATA%\subagent-hub`, and runtime state/logs/worktrees in `%LOCALAPPDATA%\subagent-hub` (overridable via `SUBAGENT_HUB_CONFIG_DIR` / `SUBAGENT_HUB_CACHE_DIR`).

Then:
1. Open **Google Antigravity** → **Plugins Manager** → enable **SubAgent Hub**.
2. Open **SubAgent Hub** from the sidebar.
3. Click **Scan Local Agents**, connect any CLI (Browser Login or API Profile), and toggle models on.

### Adding Any Custom CLI Agent via Terminal

Linux / macOS:
```bash
# Auto-detect flags from --help and register immediately:
~/.gemini/config/plugins/subagent-hub/bin/subagent-hub-add "pi"

# Or launch the interactive guided prompt:
~/.gemini/config/plugins/subagent-hub/bin/subagent-hub-add

# List or remove custom agents:
~/.gemini/config/plugins/subagent-hub/bin/subagent-hub-add --list
~/.gemini/config/plugins/subagent-hub/bin/subagent-hub-add --remove <id>
```

Windows (PowerShell / CMD):
```powershell
& "$env:USERPROFILE\.gemini\config\plugins\subagent-hub\bin\subagent-hub-add.cmd" "pi"
& "$env:USERPROFILE\.gemini\config\plugins\subagent-hub\bin\subagent-hub-add.cmd" --list
```

---

## Uninstall

Linux / macOS:
```bash
./uninstall.sh          # Removes plugin only (preserves ~/.config/subagent-hub)
./uninstall.sh --purge  # Removes plugin + all local config, secrets, history, and cache
```

Windows (PowerShell):
```powershell
powershell -ExecutionPolicy Bypass -File .\uninstall.ps1         # Removes plugin only
powershell -ExecutionPolicy Bypass -File .\uninstall.ps1 -Purge  # Also removes %APPDATA% & %LOCALAPPDATA% data
```

---

## Architecture

```text
antigravity-subagent-hub/
├── plugin.json              # Antigravity plugin manifest
├── mcp_config.json          # MCP server entrypoint
├── hooks.json               # PreInvocation router + PreToolUse conversation binding
├── bin/
│   ├── run-server.sh        # Isolated virtualenv MCP launcher (Linux & macOS)
│   ├── run-server.cmd       # Isolated virtualenv MCP launcher (Windows)
│   ├── subagent-hub-add     # Terminal quick-add wrapper (Linux & macOS)
│   ├── subagent-hub-add.cmd # Terminal quick-add wrapper (Windows CMD / PowerShell)
│   └── add_agent.py         # Cross-platform CLI custom-agent wizard & auto-sniffer
├── server/
│   ├── platform_utils.py    # Cross-platform locks, Win32 PID checks, process-tree kill, .cmd unwrapping
│   ├── hub_server.py        # MCP tools & MCP App host (subagent_* + hub_*)
│   ├── manager.py           # Process-group/tree runner, token/credit parser, circuit breakers
│   ├── providers.py         # 16 built-in Agent adapters + custom template engine
│   ├── api_presets.py       # 17 official & mainstream OpenAI/Anthropic API presets
│   ├── oauth_launcher.py    # Linux, macOS & Windows browser OAuth / terminal launcher
│   ├── config_store.py      # Atomic config, 0600 secrets, auto rules/AGENTS.md sync
│   ├── state_store.py       # Atomic runtime state + persistent chat_history/<chat>.json
│   ├── worktree.py          # Ephemeral Git Worktree isolation + locked patch apply
│   └── hub.html             # Pre-built self-contained MCP App bundle
├── sidecars/capsule/
│   ├── main.mjs             # Conversation-scoped CDP bridge (Linux, macOS & Windows)
│   └── capsule.js           # Shadow-DOM titlebar pill, token badge, cancel & clear actions
├── ui/                      # TypeScript + esbuild source for server/hub.html
├── hud/                     # Optional Linux GNOME AppIndicator topbar HUD
└── tests/                   # Automated unittest suite
```

---

## Development & Testing

```bash
# Run backend unit tests
python3 -m unittest discover -s tests -v

# Rebuild the MCP App UI bundle (server/hub.html)
cd ui && npm install && npm run build
```

## License

[MIT](./LICENSE)
