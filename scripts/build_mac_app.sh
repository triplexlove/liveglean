#!/bin/bash
# 打包 macOS（Apple 芯片）独立应用：dist/拾播.app 和 dist/LiveGlean-<版本>-arm64.dmg
# 用法：scripts/build_mac_app.sh
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

APP_NAME="拾播"
DMG_BASENAME="LiveGlean"
BUNDLE_ID="com.douyinrecorder.app"
EXEC_NAME="DouyinRecorder"
VERSION="$(sed -nE 's/^__version__ = "([^"]+)".*/\1/p' app/__init__.py)"
FFMPEG_URL="https://github.com/eugeneware/ffmpeg-static/releases/download/b6.1.1/ffmpeg-darwin-arm64.gz"
FFMPEG_CACHE="$ROOT/.cache/ffmpeg"
DOUYIN_LIVE_VERSION="v2.4.1"
DOUYIN_LIVE_URL="https://github.com/jwwsjlm/douyinLive/releases/download/v2.4.1/douyinLive-v2.4.1-c79f2ee64603-darwin-arm64.tar.gz"
DOUYIN_LIVE_SHA256="73b71de27b67a5514c77eb1748472f1ed4e11813cb65b5bd46a3e84ce9549b54"
DOUYIN_LIVE_CACHE="$ROOT/.cache/douyinLive-$DOUYIN_LIVE_VERSION"
BUILD="$ROOT/build"
DIST="$ROOT/dist"
APP="$DIST/$APP_NAME.app"
RES="$APP/Contents/Resources"

echo "==> 打包 $APP_NAME v$VERSION (arm64)"
rm -rf "$BUILD" "$APP"
mkdir -p "$BUILD" "$DIST" "$APP/Contents/MacOS" "$RES"

# 1. 可移植的 Python 运行时（uv 自带的 python-build-standalone 构建）
# 注意：不能用 `uv python find 3.12`，在项目目录里它返回的是 .venv，不可迁移。
PYBIN="$(.venv/bin/python -c 'import os, sys; print(os.path.realpath(sys.executable))')"
PYSRC="$(dirname "$(dirname "$PYBIN")")"
[ -x "$PYSRC/bin/python3.12" ] || { echo "找不到独立的 Python 3.12 运行时：$PYSRC" >&2; exit 1; }
if [ -f "$PYSRC/pyvenv.cfg" ]; then
  echo "解析到的不是独立的 Python 运行时（$PYSRC 是虚拟环境），请检查 .venv/bin/python 的指向" >&2
  exit 1
fi
echo "==> 复制 Python 运行时：$PYSRC"
cp -R "$PYSRC" "$RES/python"
# 精简用不到的部分
rm -rf "$RES/python/lib/python3.12/test" "$RES/python/lib/python3.12/idlelib" \
       "$RES/python/lib/python3.12/ensurepip" "$RES/python/share" "$RES/python/include" 2>/dev/null || true

# 2. 第三方依赖装到独立的 site-packages，靠 PYTHONPATH 加载
echo "==> 安装依赖"
mkdir -p "$RES/site-packages"
uv pip install --quiet --target "$RES/site-packages" \
  "fastapi==0.168.1" "uvicorn==0.57.0" "httpx==0.29.0" "websockets==17.4"

# 3. 后端代码 + 网页界面
echo "==> 复制后端代码"
mkdir -p "$RES/backend"
rsync -a --exclude '__pycache__' --exclude '*.pyc' --exclude '.DS_Store' "$ROOT/app" "$RES/backend/"

# 验证打包后的 Python + 依赖能跑
env -i HOME="$HOME" PATH=/usr/bin:/bin PYTHONPATH="$RES/backend:$RES/site-packages" \
  "$RES/python/bin/python3.12" -c "import app, fastapi, uvicorn, httpx, websockets, sqlite3, ssl; print('    运行时自检通过')"

# 4. 静态 ffmpeg（只依赖系统库）
if [ ! -x "$FFMPEG_CACHE" ]; then
  echo "==> 下载静态 ffmpeg"
  mkdir -p "$(dirname "$FFMPEG_CACHE")"
  curl -fsSL --max-time 180 -o "$FFMPEG_CACHE.gz" "$FFMPEG_URL"
  gunzip -c "$FFMPEG_CACHE.gz" > "$FFMPEG_CACHE"
  chmod +x "$FFMPEG_CACHE"
fi
echo "==> 复制 ffmpeg"
cp "$FFMPEG_CACHE" "$RES/ffmpeg"
chmod +x "$RES/ffmpeg"
"$RES/ffmpeg" -hide_banner -version | head -1 | sed 's/^/    /'

# 4.5 MIT 弹幕采集服务 douyinLive（免登录）
if [ ! -x "$DOUYIN_LIVE_CACHE" ]; then
  echo "==> 下载弹幕采集服务 douyinLive $DOUYIN_LIVE_VERSION"
  mkdir -p "$(dirname "$DOUYIN_LIVE_CACHE")"
  TARBALL="$ROOT/.cache/douyinLive-$DOUYIN_LIVE_VERSION.tar.gz"
  curl -fsSL --max-time 180 -o "$TARBALL" "$DOUYIN_LIVE_URL"
  echo "$DOUYIN_LIVE_SHA256  $TARBALL" | shasum -a 256 -c - >/dev/null
  EXTRACT="$(mktemp -d)"
  tar xzf "$TARBALL" -C "$EXTRACT" douyinLive
  cp "$EXTRACT/douyinLive" "$DOUYIN_LIVE_CACHE"
  chmod +x "$DOUYIN_LIVE_CACHE"
  rm -rf "$EXTRACT"
fi
echo "==> 复制弹幕采集服务"
cp "$DOUYIN_LIVE_CACHE" "$RES/douyinLive"
chmod +x "$RES/douyinLive"

# 4.6 Apple 系统语音转写助手（macOS 26+）
echo "==> 编译 Apple 语音转写助手"
swiftc -O -swift-version 5 -target arm64-apple-macos26.0 -parse-as-library \
  -framework Speech -framework AVFoundation -framework CoreMedia \
  -o "$RES/speech_transcribe" launcher/speech_transcribe.swift

# 5. 图标
echo "==> 生成图标"
mkdir -p "$BUILD/AppIcon.iconset"
swift scripts/make_icon.swift "$BUILD/AppIcon.iconset" >/dev/null
iconutil -c icns "$BUILD/AppIcon.iconset" -o "$RES/AppIcon.icns"

# 6. 编译 Swift 启动器
echo "==> 编译启动器"
swiftc -O -swift-version 5 -target arm64-apple-macos12.0 \
  -framework AppKit -framework WebKit \
  -o "$APP/Contents/MacOS/$EXEC_NAME" launcher/DouyinRecorder.swift

# 7. Info.plist
cat > "$APP/Contents/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleDevelopmentRegion</key><string>zh_CN</string>
  <key>CFBundleDisplayName</key><string>$APP_NAME</string>
  <key>CFBundleExecutable</key><string>$EXEC_NAME</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>CFBundleIdentifier</key><string>$BUNDLE_ID</string>
  <key>CFBundleInfoDictionaryVersion</key><string>6.0</string>
  <key>CFBundleName</key><string>$APP_NAME</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>$VERSION</string>
  <key>CFBundleVersion</key><string>$VERSION</string>
  <key>LSApplicationCategoryType</key><string>public.app-category.video</string>
  <key>LSMinimumSystemVersion</key><string>12.0</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSPrincipalClass</key><string>NSApplication</string>
  <key>NSAppTransportSecurity</key>
  <dict><key>NSAllowsLocalNetworking</key><true/></dict>
  <key>NSSpeechRecognitionUsageDescription</key>
  <string>用于把直播录像中的语音在本地转写成学习笔记。</string>
</dict>
</plist>
EOF
printf 'APPL????' > "$APP/Contents/PkgInfo"

# 8. 临时签名（本机运行够用；分发到别的 Mac 首次打开需要按说明放行）
echo "==> 签名"
codesign --force --deep --sign - "$APP" >/dev/null 2>&1
codesign --verify --deep --strict "$APP" && echo "    签名校验通过"

# 9. DMG
echo "==> 制作 DMG"
DMGSRC="$BUILD/dmg"
mkdir -p "$DMGSRC"
cp -R "$APP" "$DMGSRC/"
ln -s /Applications "$DMGSRC/应用程序"
cat > "$DMGSRC/使用说明.txt" <<'EOF'
拾播 · LiveGlean（macOS · Apple 芯片）

安装：
1. 把「拾播」拖到左边的「应用程序」文件夹。
2. 第一次打开如果提示「无法验证开发者」：
   打开「系统设置 → 隐私与安全性」，往下找到「拾播」，
   点「仍要打开」，再确认一次。只需要做这一次。
   如果你之前装过旧名字「直播录制」：第一次打开「拾播」时会自动
   弹出提示，点「移除旧版 App」即可移到废纸篓；数据目录和录像保存
   路径不变，主播、时段、设置和录像都会保留。
3. 打开后在窗口里粘贴主播的主页分享链接，点「添加主播」，
   再点卡片上的「定时」设置监控时段即可。

AI 学习笔记：
- 录完直播后默认不自动分析；需要时在录像库点「AI 笔记」手动生成学习笔记和观众问答（需要 macOS 26 或更新）。
- 使用前在「设置 → AI 学习笔记」里填写 AI 接口地址、模型和 Key。
- 第一次打开会自动播放 9 步新手引导，跟着操作一遍就会用了；
  以后想再看，点右上角的「?」按钮。
- 录像库支持搜索、筛选和分页；点录像标题或「AI 笔记」进入详情页，
  可以看录像、学习笔记、转写全文，也能向这场录屏提问和导出 .md。
- 「知识库 → 跨场提问」可以针对全部录像提问，回答会带来源时间戳。
- 默认会自动清理超过 30 天的视频文件（保留笔记/转写文字）；
  「存储与清理」里可以查看占用、立即清理或清理失败记录。
  AI 设置里可选 DeepSeek 或 GLM Coding Plan 预设，点「获取模型」「测试连接」即可使用。

说明：
- 关掉窗口或退出应用，后台录制不会中断；直播开始时电脑要保持开机、不睡眠。
- 录像默认保存在「影片/抖音直播录像」。
- 菜单栏的红色圆点菜单里可以「退出并停止后台录制」。
EOF
hdiutil create -quiet -volname "$APP_NAME" -srcfolder "$DMGSRC" -ov -format UDZO \
  "$DIST/${DMG_BASENAME}-${VERSION}-arm64.dmg"

echo
echo "==> 完成"
echo "    App: $APP ($(du -sh "$APP" | cut -f1))"
echo "    DMG: $DIST/${DMG_BASENAME}-${VERSION}-arm64.dmg ($(du -sh "$DIST/${DMG_BASENAME}-${VERSION}-arm64.dmg" | cut -f1))"
