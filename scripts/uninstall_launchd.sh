#!/bin/bash
# 停止并移除 launchd 用户代理（不会动录像和数据）。
set -euo pipefail

LABEL="${LABEL:-com.local.douyin-live-recorder}"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"

launchctl bootout "gui/$(id -u)" "$PLIST" 2>/dev/null || true
rm -f "$PLIST"
echo "已停止并移除：$LABEL"
