# 抖音直播定时录制

一个本机运行的小应用：按星期和时段盯着几个主播，开播了自动录，下播自动停，录完在浏览器里就能回看。

- **界面**：http://127.0.0.1:8765 （只监听本机，不对外网开放）
- **不依赖登录**：不需要抖音账号、Cookie，也不做接口签名；直接读取直播间网页里内嵌的房间数据和流地址
- **依赖**：Python 3.11+、[uv](https://docs.astral.sh/uv/)、ffmpeg（`brew install ffmpeg`）

## 快速开始

```bash
uv sync                              # 安装依赖（第一次）
.venv/bin/python -m app --open       # 启动并打开浏览器
```

常用命令：

```bash
.venv/bin/python -m app                       # 启动服务（前台，Ctrl+C 停止）
.venv/bin/python -m app --port 9000           # 换端口
.venv/bin/python -m app check <链接或抖音号>    # 命令行查开播状态
.venv/bin/python -m app record <链接或抖音号> --seconds 60   # 不走界面直接录 60 秒
.venv/bin/python -m pytest -q                 # 跑测试
```

## 界面怎么用

1. 把主播的 **主页分享链接**（形如 `https://v.douyin.com/xxxx/`）、**直播间链接**（`https://live.douyin.com/123456789`）或 **抖音号** 粘贴到顶部输入框，点「添加主播」。
2. 点卡片上的「定时」，按星期 + 时间窗设置监控时段（例如 工作日 09:55–12:00、14:25–18:00）。
   - 只在时段内检测开播；开播后默认一直录到下播。
   - 勾选「到点停止」则在时段结束时强制停止。
   - 不设时段 = 全天候检测，一开播就录。
3. 卡片上可以：立即检测、立即录制、手动停止、开关监控、移除主播。
   - 手动停止后，**这一场直播**不会再自动续录，直到下播或者点「恢复」。
4. 「录像库」里可以播放、复制文件路径、删除记录（可选同时删除文件）。

## 后台常驻（登录后自动启动）

```bash
scripts/install_launchd.sh      # 安装并启动 launchd 用户代理
scripts/uninstall_launchd.sh    # 停止并移除
```

安装后 http://127.0.0.1:8765 一直可用，服务崩溃会自动拉起。日志在 `logs/`。

- 电脑**睡眠期间无法录制**；录制进行时服务会启动 `caffeinate` 防止闲置休眠，但合盖睡眠仍需自行在系统设置里调整。
- 换端口：`PORT=9000 scripts/install_launchd.sh`（先卸载再安装）。

## 打包成独立 App（给别人的 Mac 用）

打包后是一个自带全部运行环境（Python、ffmpeg、界面）的 `直播录制.app`，对方不需要装任何东西：

```bash
scripts/build_mac_app.sh
# 产物：
#   dist/直播录制.app
#   dist/DouyinLiveRecorder-<版本>-arm64.dmg
```

**要求**：Apple 芯片的 Mac，macOS 12 及以上。打包机需要有 `uv`（含 Python 3.12）、`swiftc`（命令行工具的 Swift）和网络（首次会下载静态 ffmpeg 到 `.cache/`）。

**App 的行为**：

- 双击打开是一个原生窗口（内置浏览器内核显示界面）；关闭窗口或退出应用后后台录制继续。
- 首次打开会自动在 `~/Library/LaunchAgents/com.local.douyinrecorder.app.plist` 安装开机自启，并把后台服务交给 launchd 托管。
- 菜单栏的红色圆点菜单：打开界面、退出界面（录制继续）、**退出并停止后台录制…**（彻底停止）。
- 数据与录像位置：`~/Library/Application Support/DouyinLiveRecorder/`（数据库、日志、端口），录像默认保存在 `~/Movies/抖音直播录像/`。
- 如果直接在 DMG 挂载窗口里打开，会弹窗提醒先拖进「应用程序」。

**在对方电脑上安装（第一次）**：

1. 把 DMG 发给她，双击打开，把「直播录制」拖到左边的「应用程序」文件夹。
2. 如果提示「无法验证开发者」：打开 **系统设置 → 隐私与安全性**，往下找到「直播录制」，点 **仍要打开**（macOS 15 及以上）；只需要这一次。因为 App 只是本机临时签名，没有做 Apple 公证。
3. 如果你能亲手设置她的电脑，也可以用命令跳过第二步的弹窗：
   ```bash
   xattr -dr com.apple.quarantine /Applications/直播录制.app
   ```

**卸载**：菜单栏红色圆点 →「退出并停止后台录制…」，然后把「直播录制」拖进废纸篓；需要的话再删除 `~/Library/Application Support/DouyinLiveRecorder` 和 `~/Movies/抖音直播录像`。

**开发版与打包版互不干扰**：开发版跑在项目目录（数据 `data/`、日志 `logs/`），打包版用上面的用户目录。两者默认都用 8765 端口；同一台 Mac 上别同时运行两份，App 会自动换到 8766 之类的空闲端口避开冲突。

## 文件在哪里

| 内容 | 位置 |
|---|---|
| 录像（开发版） | `recordings/<主播昵称>/<日期_时间> <直播标题>.mp4`（可在设置里改保存目录） |
| 录像（打包 App） | `~/Movies/抖音直播录像/<主播昵称>/<日期_时间> <直播标题>.mp4` |
| 数据库（主播/时段/录像记录/设置） | 开发版 `data/app.db`；打包 App `~/Library/Application Support/DouyinLiveRecorder/data/app.db` |
| 日志 | 开发版 `logs/app.log`；打包 App `~/Library/Application Support/DouyinLiveRecorder/logs/app.log` |

### 环境变量（打包版由 App 启动器自动设置）

| 变量 | 作用 |
|---|---|
| `DOUYIN_RECORDER_HOME` | 运行数据目录（`data/`、`logs/`），默认项目目录 |
| `DOUYIN_RECORDER_RECORDINGS` | 默认录像保存目录，默认 `<项目目录>/recordings` |
| `DOUYIN_RECORDER_FFMPEG` | 指定 ffmpeg 可执行文件路径 |

## 设置项

| 设置 | 默认 | 说明 |
|---|---|---|
| 保存格式 | mp4 | mp4（录完无损转封装，最通用）；ts（原始分片，录到一半断掉也能播）；flv |
| 检测间隔 | 60 秒 | 时段内多久查一次开播状态 |
| 卡死判定 | 45 秒 | 超过这么久没有新画面就重连（会接在同一个文件里） |
| 磁盘最低剩余 | 2 GB | 低于这个值不再开始新的录制 |
| 网络 | 直连 | 可选跟随系统代理或自定义代理地址 |
| 系统通知 | 开 | 开播和录制结束时发 macOS 通知 |
| 保留原始分片 | 关 | 转封装成功后是否保留 `.ts` 片段 |

## 它是怎么工作的

- 分享链接 → 跟随 302 拿到 `sec_uid` → 用户资料接口拿到抖音号 → 拼出 `live.douyin.com/<抖音号>`。
- 直播间页面不需要签名：直接解析服务端渲染数据流里的 `roomInfo`，拿到开播状态、标题、FLV/HLS 流地址。
- 调度器每 5 秒检查一次谁到了检测时间；时段内且开播就启动 ffmpeg（`-c copy` 无损拉流成 TS）。
- 断流或卡死：结束当前分片，重新取一次流地址继续录，最后用 ffmpeg concat 无损合并成一个文件。
- 手动停止 / 到点停止 / 下播都会正常收尾、转封装、更新记录。

### 已知限制

- 用户资料接口来自 iesdouyin 旧接口，随时可能下线；届时可以**直接粘贴直播间链接或抖音号**添加主播。
- 如果以后抖音给直播间页面也加人机验证（JS 反爬挑战），状态检测会显示「检测出错」，需要改用真实浏览器内核取数据。
- 仅支持抖音网页端能播的直播；特殊玩法（VR、付费/连线类等拿不到流地址的）无法录制。
- 仅供个人观看录制使用，请不要二次分发。
