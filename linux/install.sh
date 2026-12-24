#!/usr/bin/env bash
set -euo pipefail

APP_DIR="$(cd "$(dirname "$0")" && pwd)"
INSTALL_BASE="${HOME}/.local/share/hfut-ai-proxy"
BIN_DIR="${HOME}/.local/bin"
DESKTOP_DIR="${HOME}/.local/share/applications"
ICON_DIR="${HOME}/.local/share/icons/hicolor/256x256/apps"
SYSTEMD_DIR="${HOME}/.config/systemd/user"

mkdir -p "$INSTALL_BASE" "$BIN_DIR" "$DESKTOP_DIR" "$ICON_DIR" "$SYSTEMD_DIR"

rm -rf "${INSTALL_BASE}/app"
cp -a "${APP_DIR}/HFUT-AI-Proxy" "${INSTALL_BASE}/app"
ln -sf "${INSTALL_BASE}/app/HFUT-AI-Proxy" "${BIN_DIR}/hfut-ai-proxy"

if [ -f "${INSTALL_BASE}/app/_internal/assets/app.png" ]; then
  cp -f "${INSTALL_BASE}/app/_internal/assets/app.png" "${ICON_DIR}/hfut-ai-proxy.png"
fi

cat > "${DESKTOP_DIR}/hfut-ai-proxy.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=合工大校内 AI 代理助手
GenericName=HFUT AI Proxy
Comment=HFUT Campus AI WebVPN Local OpenAI-Compatible Proxy
Exec=${BIN_DIR}/hfut-ai-proxy
Icon=hfut-ai-proxy
Terminal=false
Categories=Network;Utility;Development;
EOF

cat > "${SYSTEMD_DIR}/hfut-ai-proxy.service" <<EOF
[Unit]
Description=HFUT Campus AI WebVPN Local Proxy
After=network-online.target

[Service]
Type=simple
ExecStart=${BIN_DIR}/hfut-ai-proxy serve --host 127.0.0.1 --port 8787
Restart=on-failure
RestartSec=5

[Install]
WantedBy=default.target
EOF

echo "安装完成！"
echo "- 启动桌面界面: ${BIN_DIR}/hfut-ai-proxy （或从应用菜单打开「合工大校内 AI 代理助手」）"
echo "- 无头命令行登录: ${BIN_DIR}/hfut-ai-proxy login"
echo "- 启用用户级后台常驻服务:"
echo "    systemctl --user daemon-reload && systemctl --user enable --now hfut-ai-proxy"
