# 第三方组件

| 组件 | 用途 | 许可 | 位置 |
|---|---|---|---|
| mpegts.js 1.8.2 | 界面里的实时预览播放器（FLV over MSE） | Apache-2.0 | `app/web/vendor/mpegts.min.js`，许可证原文 `app/web/vendor/mpegts.LICENSE` |
| FFmpeg（静态构建，eugeneware/ffmpeg-static b6.1.1） | 拉流、录制、转封装 | 构建自 FFmpeg，GPL/LGPL（见随包 LICENSE 文件） | 打包 App 内 `Contents/Resources/ffmpeg` |
| Python（python-build-standalone） | 自带运行时，仅打包 App | PSF / 各依赖各自许可 | 打包 App 内 `Contents/Resources/python` |
| FastAPI / Uvicorn / httpx / Pydantic 等 | 后端 | MIT / BSD 等（见各依赖包） | 打包 App 内 `Contents/Resources/site-packages` |
| douyinLive 2.4.1 | 直播弹幕采集（独立 sidecar 进程；仓库：github.com/jwwsjlm/douyinLive/douyinLive） | MIT | 打包 App 内 `Contents/Resources/douyinLive` |
| websockets 17.4 | Python WebSocket 客户端（连接本地弹幕服务） | BSD-3-Clause | 打包 App 内 `Contents/Resources/site-packages` |
| Apple Speech 框架 | 系统离线语音转写（macOS 26+） | 系统框架，不随 App 分发 | 打包 App 内 `Contents/Resources/speech_transcribe`（自研 Swift helper） |
