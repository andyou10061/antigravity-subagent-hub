#!/usr/bin/env bash
set -euo pipefail

# Antigravity SubAgent Hub Uninstaller (Linux & macOS)
# Usage:
#   ./uninstall.sh          # Remove plugin only (keeps user config & API secrets)
#   ./uninstall.sh --purge  # Also remove ~/.config/subagent-hub and ~/.cache/subagent-hub

TARGET_DIR="${ANTIGRAVITY_PLUGINS_DIR:-$HOME/.gemini/config/plugins}/subagent-hub"
PURGE=0

for arg in "$@"; do
  case "$arg" in
    --purge) PURGE=1 ;;
    -h|--help)
      echo "Usage: $0 [--purge]"
      exit 0
      ;;
    *)
      echo "Unknown option: $arg" >&2
      exit 2
      ;;
  esac
done

if [ "$(uname -s)" = "Linux" ] && command -v systemctl >/dev/null 2>&1; then
  systemctl --user disable --now subagent-hub-hud.service 2>/dev/null || true
  rm -f "$HOME/.config/systemd/user/subagent-hub-hud.service"
  systemctl --user daemon-reload 2>/dev/null || true
fi

if [ -d "$TARGET_DIR" ]; then
  rm -rf "$TARGET_DIR"
  echo "✓ Removed plugin directory: $TARGET_DIR"
else
  echo "Plugin directory not found (already removed): $TARGET_DIR"
fi

if [ "$PURGE" -eq 1 ]; then
  rm -rf "${SUBAGENT_HUB_CONFIG_DIR:-$HOME/.config/subagent-hub}"
  rm -rf "${SUBAGENT_HUB_CACHE_DIR:-$HOME/.cache/subagent-hub}"
  echo "✓ Purged user config, secrets, chat history, and cache."
else
  echo "Note: Your config & secrets in ~/.config/subagent-hub were preserved (pass --purge to delete)."
fi
