#!/bin/bash
# 把服务注册成 launchd 用户代理：登录后自动启动，崩溃了自动拉起。可以重复执行。
# 用法：scripts/install_launchd.sh            （默认端口 8765）
#       PORT=9000 scripts/install_launchd.sh  （换端口）
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
LABEL="${LABEL:-com.local.douyin-live-recorder}"
PORT="${PORT:-8765}"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
PY="$ROOT/.venv/bin/python"

[ -x "$PY" ] || { echo "找不到 $PY，请先在项目目录执行：uv sync" >&2; exit 1; }
FFMPEG="$(command -v ffmpeg || echo /opt/homebrew/bin/ffmpeg)"
[ -x "$FFMPEG" ] || { echo "找不到 ffmpeg，请先安装：brew install ffmpeg" >&2; exit 1; }
mkdir -p "$HOME/Library/LaunchAgents" "$ROOT/logs"

cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>$PY</string>
    <string>-m</string><string>app</string>
    <string>--port</string><string>$PORT</string>
  </array>
  <key>WorkingDirectory</key><string>$ROOT</string>
  <key>EnvironmentVariables</key>
  <dict>
    <key>HOME</key><string>$HOME</string>
    <key>PATH</key><string>$(dirname "$FFMPEG"):/usr/local/bin:/usr/bin:/bin</string>
    <key>LANG</key><string>zh_CN.UTF-8</string>
    <key>PYTHONUNBUFFERED</key><string>1</string>
  </dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>10</integer>
  <key>StandardOutPath</key><string>$ROOT/logs/launchd.out.log</string>
  <key>StandardErrorPath</key><string>$ROOT/logs/launchd.err.log</string>
</dict>
</plist>
EOF

launchctl bootout "gui/$(id -u)" "$PLIST" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
launchctl enable "gui/$(id -u)/$LABEL"

echo "已安装并启动：$LABEL"
echo "界面地址：http://127.0.0.1:$PORT"
echo "查看状态：launchctl print gui/$(id -u)/$LABEL | head -20"
echo "停止服务：scripts/uninstall_launchd.sh"
