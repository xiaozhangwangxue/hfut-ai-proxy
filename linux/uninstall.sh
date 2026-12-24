#!/usr/bin/env bash
set -euo pipefail

if command -v systemctl >/dev/null 2>&1; then
  systemctl --user disable --now hfut-ai-proxy 2>/dev/null || true
fi

rm -rf "${HOME}/.local/share/hfut-ai-proxy"
rm -f "${HOME}/.local/bin/hfut-ai-proxy"
rm -f "${HOME}/.local/share/applications/hfut-ai-proxy.desktop"
rm -f "${HOME}/.local/share/icons/hicolor/256x256/apps/hfut-ai-proxy.png"
rm -f "${HOME}/.config/systemd/user/hfut-ai-proxy.service"
rm -f "${HOME}/.config/autostart/hfut-ai-proxy.desktop"

echo "已卸载 HFUT AI Proxy（保留个人配置文件于 ~/.config/HFUT-AI-Proxy）。"
