#!/usr/bin/env bash
set -euo pipefail

# Antigravity SubAgent Hub Installer (Linux & macOS)
# Usage:
#   ./install.sh              # Install plugin + Python venv
#   ./install.sh --with-hud   # Also install optional GNOME AppIndicator topbar HUD (Linux only)
#   ./install.sh --rebuild-ui # Rebuild ui/src -> server/hub.html via npm before installing

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TARGET_DIR="${ANTIGRAVITY_PLUGINS_DIR:-$HOME/.gemini/config/plugins}/subagent-hub"
WITH_HUD=0
REBUILD_UI=0

for arg in "$@"; do
  case "$arg" in
    --with-hud) WITH_HUD=1 ;;
    --rebuild-ui) REBUILD_UI=1 ;;
    -h|--help)
      echo "Usage: $0 [--with-hud] [--rebuild-ui]"
      exit 0
      ;;
    *)
      echo "Unknown option: $arg" >&2
      exit 2
      ;;
  esac
done

OS_NAME="$(uname -s)"
if [ "$OS_NAME" != "Linux" ] && [ "$OS_NAME" != "Darwin" ]; then
  echo "Error: install.sh is for Linux and macOS (detected: $OS_NAME)." >&2
  echo "On Windows, please run PowerShell:  .\\install.ps1" >&2
  exit 1
fi

PYTHON_BIN=""
for cand in python3.13 python3.12 python3.11 python3; do
  if command -v "$cand" >/dev/null 2>&1; then
    if "$cand" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)'; then
      PYTHON_BIN="$(command -v "$cand")"
      break
    fi
  fi
done

if [ -z "$PYTHON_BIN" ]; then
  echo "Error: Python >= 3.11 is required. Please install Python 3.11+ first." >&2
  exit 1
fi

echo "==> Installing Antigravity SubAgent Hub ($OS_NAME)"
echo "    Python : $PYTHON_BIN ($("$PYTHON_BIN" --version))"
echo "    Target : $TARGET_DIR"

if [ "$REBUILD_UI" -eq 1 ]; then
  echo "==> Rebuilding MCP App UI bundle..."
  (cd "$SCRIPT_DIR/ui" && npm install --no-audit --no-fund && npm run build)
fi

mkdir -p "$TARGET_DIR"
# Preserve existing rules/AGENTS.md if upgrading an existing install
EXISTING_RULES=""
if [ -f "$TARGET_DIR/rules/AGENTS.md" ]; then
  EXISTING_RULES="$(mktemp)"
  cp "$TARGET_DIR/rules/AGENTS.md" "$EXISTING_RULES"
fi

rsync -a --delete \
  --exclude='.git' \
  --exclude='.venv' \
  --exclude='ui/node_modules' \
  --exclude='__pycache__' \
  --exclude='*.pyc' \
  --exclude='tests' \
  "$SCRIPT_DIR/" "$TARGET_DIR/"

if [ -n "$EXISTING_RULES" ] && [ -f "$EXISTING_RULES" ]; then
  cp "$EXISTING_RULES" "$TARGET_DIR/rules/AGENTS.md"
  rm -f "$EXISTING_RULES"
fi

chmod +x \
  "$TARGET_DIR/bin/run-server.sh" \
  "$TARGET_DIR/bin/subagent-hub-add" \
  "$TARGET_DIR/bin/add_agent.py" \
  "$TARGET_DIR/hooks/associate_chat.py" \
  "$TARGET_DIR/hooks/pre_invocation_hook.py"

echo "==> Setting up isolated Python virtualenv..."
if [ ! -x "$TARGET_DIR/.venv/bin/python" ]; then
  "$PYTHON_BIN" -m venv "$TARGET_DIR/.venv"
fi
"$TARGET_DIR/.venv/bin/pip" install --quiet --upgrade pip
"$TARGET_DIR/.venv/bin/pip" install --quiet -r "$TARGET_DIR/requirements.txt"

if [ "$WITH_HUD" -eq 1 ]; then
  if [ "$OS_NAME" = "Linux" ] && command -v systemctl >/dev/null 2>&1; then
    echo "==> Enabling optional GNOME Topbar HUD systemd user service..."
    mkdir -p "$HOME/.config/systemd/user"
    cp "$TARGET_DIR/hud/subagent-hub-hud.service" "$HOME/.config/systemd/user/subagent-hub-hud.service"
    systemctl --user daemon-reload
    systemctl --user enable --now subagent-hub-hud.service || true
  else
    echo "Note: --with-hud is only supported on Linux with systemd + GNOME AppIndicator."
  fi
fi

echo ""
echo "✓ Installation complete!"
echo "  1. Open Antigravity -> Plugins Manager -> enable 'SubAgent Hub' (or reload if upgrading)."
echo "  2. Open 'SubAgent Hub' from the sidebar to connect CLI Agents, API profiles, or custom agents."
echo "  3. Quick terminal custom-agent helper:"
echo "     $TARGET_DIR/bin/subagent-hub-add \"<agent-command>\""
