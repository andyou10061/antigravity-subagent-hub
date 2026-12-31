# Antigravity SubAgent Hub

> 面向 **Google Antigravity** 的多厂商外部子代理调度中心插件（支持 **Linux、macOS 与 Windows**）。

[English](./README.md) | 简体中文

[![Platform](https://img.shields.io/badge/platform-Linux%20%7C%20macOS%20%7C%20Windows%20(Beta)-blue)](#安装指南)
[![Python](https://img.shields.io/badge/python-%3E%3D3.11-green)](#环境要求)
[![License: MIT](https://img.shields.io/badge/license-MIT-yellow)](./LICENSE)

**Antigravity SubAgent Hub** 让 Google Antigravity 可以把代码库多文件调研、长日志/文档归纳、以及安全隔离的并行代码修改任务，自动分派给本机已安装的外部 CLI 编码代理（Qoder、Codex、Claude Code、Gemini CLI、Cursor Agent、GitHub Copilot CLI、OpenCode、Kimi、Qwen Code、CodeBuddy、Aider、Cline、Goose、Amp、Pi 或**任意自定义 CLI Agent**）以及直连 OpenAI / Anthropic 兼容 API；并在发起任务的对话标题栏提供**常驻可展开的实时进度胶囊**。

<p align="center">
  <img src="./docs/assets/hub-dashboard.png" alt="Antigravity SubAgent Hub 主控制台" width="100%" />
</p>

---

## 核心功能

- **内置 16 个主流 Agent + 极简自定义添加**
  - 开箱内置：**Qoder CLI (CN)**、**Codex CLI**、**Claude Code**、**Gemini CLI**、**Cursor Agent CLI**、**GitHub Copilot CLI**、**OpenCode**、**Kimi Code CLI**、**Qwen Code**、**CodeBuddy CLI**、**Aider**、**Cline CLI**、**Goose CLI**、**Amp CLI**、**Pi Coding Agent** 与 **直连 API (免 CLI)**。
  - **支持两种方式添加任意小众/自研 CLI Agent**：
    1. **终端一行命令快捷添加**：复制 `subagent-hub-add "<命令名>"`，自动读取 `--help` 识别调用参数，也可直接运行交互向导；
    2. **图形表单配置**：基础仅需填名称 + 命令名，高级参数按需展开。
- **内置 `cc-switch` 级 API 配置库 + 官方浏览器登录**
  - 每个 CLI Agent 均支持一键切换 **官方账号浏览器登录**（兼容 Linux `xdg-open`/主流终端、macOS `open`/`Terminal.app` 与 Windows Terminal / PowerShell / CMD）或 **API 方案切换**。
  - 内置 17 个国内外官方/聚合与本地预设（OpenAI、Anthropic、Google Gemini、OpenRouter、OpenCode Zen、xAI、DeepSeek、百度千帆、阿里云百炼、智谱 GLM、Moonshot Kimi、MiniMax、火山方舟、硅基流动、Ollama、LM Studio 及自定义中转站）。
- **对话级常驻实时胶囊（支持取消 / 清空 / 样式自定义）**
  - 严格按对话 ID 隔离：仅在开启过子代理的对话标题栏显示，切换其他对话自动隐藏，切回原对话立即恢复。
  - 一旦某对话使用过子代理，所有子代理任务记录永久保存在 `~/.config/subagent-hub/chat_history/<对话ID>.json`。
  - 胶囊内支持 **直接取消运行中任务**、**一键清空当前对话记录**、**可选开启 Token / 积分消耗显示**，以及 **实时自定义配色、背景浓度、圆角、尺寸与停留时长**。
- **多语言切换（默认跟随 AGY）**
  - 配置页与对话胶囊默认自动跟随 Antigravity 语言，也可手动切换 **简体中文 / English / 繁體中文 / 日本語**。
- **工程级安全隔离、自检与配置迁移**
  - **委派策略与隔离写入**：支持「主动分工 / 按需委派 / 仅手动点名」、并发数调节、单模型自定义规则（自动同步插件内 `rules/AGENTS.md`，卸载无痕），支持 **主工作区路径锁** 或 **Git Worktree 隔离写入**（生成补丁经 `git apply --check` 原子预检后再合入）。
  - **安全护栏**：密钥独立存储于 `0600` 权限 `~/.config/subagent-hub/secrets.json`、日志/报错自动脱敏、子进程敏感环境变量过滤、跨对话操作拦截、进程组优雅终止与连续失败熔断器。
  - **一键自检 (Doctor) & 无密钥导入导出**：一键检查本机环境并复制脱敏 Markdown 诊断报告（方便提 Issue）；支持导出/导入不含任何 API Key 的配置 JSON。
- **可选 GNOME 顶栏状态指示器（Linux）**
  - 安装时加 `--with-hud` 可启用可选 `systemd --user` 顶栏进度指示器。

---

## 界面预览

<table>
  <tr>
    <td align="center" width="50%">
      <img src="./docs/assets/capsule-live.png" alt="Antigravity 标题栏对话级常驻胶囊" width="100%" />
      <br />
      <sub><b>对话级常驻标题栏胶囊</b> — 实时进度、展开查看任务明细、取消与清空记录，跨对话严格隔离</sub>
    </td>
    <td align="center" width="50%">
      <img src="./docs/assets/hub-api-library.png" alt="内置 cc-switch 级 API 配置库" width="100%" />
      <br />
      <sub><b>内置 API 配置库（17 个预设）</b> — 一键切换官方登录与国内外主流/中转 API 端点</sub>
    </td>
  </tr>
  <tr>
    <td align="center" width="50%">
      <img src="./docs/assets/hub-capsule-style.png" alt="胶囊外观与 Token 显示设置" width="100%" />
      <br />
      <sub><b>胶囊外观与可选 Token 用量</b> — 实时预览、配色预设、背景浓度、圆角与尺寸自定义</sub>
    </td>
    <td align="center" width="50%">
      <img src="./docs/assets/hub-custom-agent.png" alt="终端一键添加与自定义 CLI Agent" width="100%" />
      <br />
      <sub><b>极简添加任意自定义 CLI Agent</b> — 终端一行命令自动探测（<code>subagent-hub-add</code>）或图形表单</sub>
    </td>
  </tr>
</table>

---

## 环境要求

- **操作系统**：Linux、macOS 或 Windows 10/11（**Windows Beta** — 已通过 GitHub Actions `windows-latest` 真实 Windows 环境自动化 CI 验证，欢迎提交桌面端胶囊与各厂商 CLI 实测反馈）
- **Python**：`>= 3.11`
- **Node.js**：`>= 22`（Antigravity sidecar 对话胶囊依赖内置 WebSocket）
- **Git**：推荐安装（用于文件改动审计与 Git Worktree 隔离写入）

---

## 安装指南

### Linux & macOS

```bash
git clone https://github.com/andyou10061/antigravity-subagent-hub.git
cd antigravity-subagent-hub
./install.sh
```

在 **Linux (GNOME)** 上如需同时开启系统顶栏 HUD：

```bash
./install.sh --with-hud
```

### Windows (PowerShell 5.1+ / 7+)

```powershell
git clone https://github.com/andyou10061/antigravity-subagent-hub.git
cd antigravity-subagent-hub
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

> **Windows 目录说明**：配置、密钥与对话历史默认存于 `%APPDATA%\subagent-hub`，运行态状态/日志/临时 Worktree 默认存于 `%LOCALAPPDATA%\subagent-hub`（可用 `SUBAGENT_HUB_CONFIG_DIR` / `SUBAGENT_HUB_CACHE_DIR` 覆盖）。

安装完成后：
1. 打开 **Google Antigravity** → **Plugins Manager** → 启用 **SubAgent Hub**。
2. 点击左侧边栏 **SubAgent Hub** 打开配置中心。
3. 点击右上角 **扫描本机厂商**，连接你已安装的 CLI 或配置 API 方案，打开模型右侧开关即可开始自动分工。

### 终端快速添加自定义 Agent

Linux / macOS：
```bash
# 自动识别 --help 参数并注册（例如 pi）：
~/.gemini/config/plugins/subagent-hub/bin/subagent-hub-add "pi"

# 或直接运行进入交互式向导：
~/.gemini/config/plugins/subagent-hub/bin/subagent-hub-add

# 查看 / 删除已添加的自定义 Agent：
~/.gemini/config/plugins/subagent-hub/bin/subagent-hub-add --list
~/.gemini/config/plugins/subagent-hub/bin/subagent-hub-add --remove <id>
```

Windows（PowerShell / CMD）：
```powershell
& "$env:USERPROFILE\.gemini\config\plugins\subagent-hub\bin\subagent-hub-add.cmd" "pi"
& "$env:USERPROFILE\.gemini\config\plugins\subagent-hub\bin\subagent-hub-add.cmd" --list
```

---

## 卸载

Linux / macOS：
```bash
./uninstall.sh          # 仅移除插件（保留 ~/.config/subagent-hub 中的配置与密钥）
./uninstall.sh --purge  # 彻底移除插件及所有本地配置、密钥、历史记录与缓存
```

Windows（PowerShell）：
```powershell
powershell -ExecutionPolicy Bypass -File .\uninstall.ps1         # 仅移除插件（保留配置与密钥）
powershell -ExecutionPolicy Bypass -File .\uninstall.ps1 -Purge  # 彻底移除插件及 %APPDATA%/%LOCALAPPDATA% 数据
```

---

## 开发与自测

```bash
# 运行后端自动化单元测试
python3 -m unittest discover -s tests -v

# 修改前端后重新打包 server/hub.html
cd ui && npm install && npm run build
```

## 开源协议

[MIT](./LICENSE)
