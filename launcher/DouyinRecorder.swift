// 拾播（LiveGlean）App 的启动器：
// 1. 用自带的 Python 运行时在后台运行录制服务（交给 launchd 托管，关掉窗口/退出界面也继续录）
// 2. 用 WKWebView 显示本地界面
// 3. 首次打开自动安装开机自启；托盘菜单可以彻底退出并停止服务
import AppKit
import Darwin
import WebKit

let serviceLabel = "com.local.douyinrecorder.app"
let defaultPort = 8765

func xmlEscape(_ s: String) -> String {
    s.replacingOccurrences(of: "&", with: "&amp;")
        .replacingOccurrences(of: "<", with: "&lt;")
        .replacingOccurrences(of: ">", with: "&gt;")
        .replacingOccurrences(of: "\"", with: "&quot;")
}

func runCommand(_ path: String, _ args: [String]) -> Int32 {
    let proc = Process()
    proc.executableURL = URL(fileURLWithPath: path)
    proc.arguments = args
    proc.standardOutput = FileHandle.nullDevice
    proc.standardError = FileHandle.nullDevice
    do {
        try proc.run()
        proc.waitUntilExit()
        return proc.terminationStatus
    } catch {
        return -1
    }
}

final class Launcher {
    let resourcesURL: URL
    let pythonURL: URL
    let backendURL: URL
    let sitePackagesURL: URL
    let ffmpegURL: URL
    let homeURL: URL
    let moviesURL: URL
    let plistURL: URL
    private var fallbackProcess: Process?

    init() {
        let fm = FileManager.default
        resourcesURL = Bundle.main.resourceURL ?? URL(fileURLWithPath: fm.currentDirectoryPath)
        pythonURL = resourcesURL.appendingPathComponent("python/bin/python3.12")
        backendURL = resourcesURL.appendingPathComponent("backend")
        sitePackagesURL = resourcesURL.appendingPathComponent("site-packages")
        ffmpegURL = resourcesURL.appendingPathComponent("ffmpeg")
        homeURL = fm.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("DouyinLiveRecorder")
        moviesURL = fm.urls(for: .moviesDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("抖音直播录像")
        plistURL = fm.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/LaunchAgents/\(serviceLabel).plist")
    }

    var environment: [String: String] {
        var env = ProcessInfo.processInfo.environment
        env["HOME"] = FileManager.default.homeDirectoryForCurrentUser.path
        env["PATH"] = "\(resourcesURL.path):/usr/bin:/bin:/usr/sbin:/sbin"
        env["LANG"] = "zh_CN.UTF-8"
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONPATH"] = "\(backendURL.path):\(sitePackagesURL.path)"
        env["DOUYIN_RECORDER_HOME"] = homeURL.path
        env["DOUYIN_RECORDER_RECORDINGS"] = moviesURL.path
        env["DOUYIN_RECORDER_FFMPEG"] = ffmpegURL.path
        env["DOUYIN_SPEECH_HELPER"] = resourcesURL.appendingPathComponent("speech_transcribe").path
        env["DOUYIN_LIVE_BINARY"] = resourcesURL.appendingPathComponent("douyinLive").path
        return env
    }

    // ---------- 准备 ----------

    /// 确保后台服务在运行，返回端口；失败时返回错误说明。
    func prepare() -> (port: Int, error: String?) {
        let fm = FileManager.default
        for dir in [homeURL, moviesURL, homeURL.appendingPathComponent("logs")] {
            try? fm.createDirectory(at: dir, withIntermediateDirectories: true)
        }
        guard fm.isExecutableFile(atPath: pythonURL.path) else {
            return (0, "应用不完整：找不到内置的 Python 运行时（\(pythonURL.path)）。请重新安装应用。")
        }
        guard fm.isExecutableFile(atPath: ffmpegURL.path) else {
            return (0, "应用不完整：找不到内置的 ffmpeg。请重新安装应用。")
        }

        let expectedVersion = appVersion
        let saved = readSavedPort()
        // 只复用版本匹配的后台服务；旧版本后台进程仍在运行时不能被新界面复用（否则接口不匹配会显示“服务未连接”）
        if let version = healthyVersion(saved), version == expectedVersion { return (saved, nil) }
        if let version = healthyVersion(defaultPort), version == expectedVersion { return (defaultPort, nil) }

        let port = choosePort()
        installAndLoadAgent(port: port)
        if waitHealthy(port: port, timeout: 15, expectedVersion: expectedVersion) {
            savePort(port)
            return (port, nil)
        }

        // launchd 加载失败时（很少见）退回到直接启动子进程
        spawnBackend(port: port)
        if waitHealthy(port: port, timeout: 15, expectedVersion: expectedVersion) {
            savePort(port)
            return (port, nil)
        }
        return (0, "后台服务没能启动。日志在：\(homeURL.appendingPathComponent("logs").path)")
    }

    // ---------- 端口 ----------

    private func readSavedPort() -> Int {
        let file = homeURL.appendingPathComponent("port.txt")
        if let text = try? String(contentsOf: file, encoding: .utf8).trimmingCharacters(in: .whitespacesAndNewlines),
           let port = Int(text), (1024...65535).contains(port) {
            return port
        }
        return defaultPort
    }

    private func savePort(_ port: Int) {
        try? "\(port)".write(to: homeURL.appendingPathComponent("port.txt"), atomically: true, encoding: .utf8)
    }

    private func portIsFree(_ port: Int) -> Bool {
        let fd = socket(AF_INET, SOCK_STREAM, 0)
        if fd < 0 { return false }
        defer { close(fd) }
        var addr = sockaddr_in()
        addr.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
        addr.sin_family = sa_family_t(AF_INET)
        addr.sin_port = in_port_t(UInt16(port)).bigEndian
        addr.sin_addr = in_addr(s_addr: inet_addr("127.0.0.1"))
        let rc = withUnsafePointer(to: &addr) { ptr in
            ptr.withMemoryRebound(to: sockaddr.self, capacity: 1) { bind(fd, $0, socklen_t(MemoryLayout<sockaddr_in>.size)) }
        }
        return rc == 0
    }

    private func choosePort() -> Int {
        if portIsFree(defaultPort) { return defaultPort }
        for port in (defaultPort + 1)...(defaultPort + 30) where portIsFree(port) { return port }
        return defaultPort
    }

    // ---------- 健康检查 ----------

    private var appVersion: String {
        (Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String) ?? ""
    }

    func healthyVersion(_ port: Int) -> String? {
        guard let url = URL(string: "http://127.0.0.1:\(port)/api/health") else { return nil }
        let config = URLSessionConfiguration.ephemeral
        config.timeoutIntervalForRequest = 1.0
        config.timeoutIntervalForResource = 1.6
        config.connectionProxyDictionary = [:]
        let session = URLSession(configuration: config)
        defer { session.finishTasksAndInvalidate() }
        let sem = DispatchSemaphore(value: 0)
        var version: String?
        session.dataTask(with: url) { data, _, _ in
            if let data = data,
               let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
               (obj["ok"] as? Bool) == true {
                version = (obj["version"] as? String) ?? ""
            }
            sem.signal()
        }.resume()
        _ = sem.wait(timeout: .now() + 1.9)
        return version
    }

    func isHealthy(_ port: Int) -> Bool {
        healthyVersion(port) != nil
    }

    private func waitHealthy(port: Int, timeout: TimeInterval, expectedVersion: String? = nil) -> Bool {
        let deadline = Date().addingTimeInterval(timeout)
        while Date() < deadline {
            if let version = healthyVersion(port), expectedVersion == nil || version == expectedVersion {
                return true
            }
            Thread.sleep(forTimeInterval: 0.4)
        }
        if let version = healthyVersion(port) {
            return expectedVersion == nil || version == expectedVersion
        }
        return false
    }

    // ---------- launchd 托管 ----------

    private func agentPlist(port: Int) -> String {
        let env = environment
        let keys = ["HOME", "PATH", "LANG", "PYTHONUNBUFFERED", "PYTHONDONTWRITEBYTECODE", "PYTHONPATH",
                    "DOUYIN_RECORDER_HOME", "DOUYIN_RECORDER_RECORDINGS", "DOUYIN_RECORDER_FFMPEG",
                    "DOUYIN_SPEECH_HELPER", "DOUYIN_LIVE_BINARY"]
        let envXML = keys.map { key in
            "    <key>\(key)</key><string>\(xmlEscape(env[key] ?? ""))</string>"
        }.joined(separator: "\n")
        let logDir = homeURL.appendingPathComponent("logs").path
        return """
        <?xml version="1.0" encoding="UTF-8"?>
        <!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
        <plist version="1.0">
        <dict>
          <key>Label</key><string>\(serviceLabel)</string>
          <key>ProgramArguments</key>
          <array>
            <string>\(xmlEscape(pythonURL.path))</string>
            <string>-m</string><string>app</string>
            <string>--port</string><string>\(port)</string>
          </array>
          <key>WorkingDirectory</key><string>\(xmlEscape(homeURL.path))</string>
          <key>EnvironmentVariables</key>
          <dict>
        \(envXML)
          </dict>
          <key>RunAtLoad</key><true/>
          <key>KeepAlive</key><true/>
          <key>ThrottleInterval</key><integer>10</integer>
          <key>StandardOutPath</key><string>\(xmlEscape(logDir))/launchd.out.log</string>
          <key>StandardErrorPath</key><string>\(xmlEscape(logDir))/launchd.err.log</string>
        </dict>
        </plist>
        """
    }

    private func installAndLoadAgent(port: Int) {
        let fm = FileManager.default
        try? fm.createDirectory(at: plistURL.deletingLastPathComponent(), withIntermediateDirectories: true)
        let xml = agentPlist(port: port)
        let existing = try? String(contentsOf: plistURL, encoding: .utf8)
        if existing != xml {
            try? xml.write(to: plistURL, atomically: true, encoding: .utf8)
        }
        let domain = "gui/\(getuid())"
        _ = runCommand("/bin/launchctl", ["bootout", domain, plistURL.path])
        _ = runCommand("/bin/launchctl", ["bootstrap", domain, plistURL.path])
    }

    func stopAgent() {
        _ = runCommand("/bin/launchctl", ["bootout", "gui/\(getuid())", plistURL.path])
        try? FileManager.default.removeItem(at: plistURL)
    }

    // ---------- 直接启动（兜底） ----------

    private func spawnBackend(port: Int) {
        let proc = Process()
        proc.executableURL = pythonURL
        proc.arguments = ["-m", "app", "--port", "\(port)"]
        proc.currentDirectoryURL = homeURL
        proc.environment = environment
        let logDir = homeURL.appendingPathComponent("logs")
        try? FileManager.default.createDirectory(at: logDir, withIntermediateDirectories: true)
        let outURL = logDir.appendingPathComponent("fallback.out.log")
        let errURL = logDir.appendingPathComponent("fallback.err.log")
        FileManager.default.createFile(atPath: outURL.path, contents: nil)
        FileManager.default.createFile(atPath: errURL.path, contents: nil)
        proc.standardOutput = try? FileHandle(forWritingTo: outURL)
        proc.standardError = try? FileHandle(forWritingTo: errURL)
        try? proc.run()
        fallbackProcess = proc
    }
}

final class AppDelegate: NSObject, NSApplicationDelegate, NSWindowDelegate, WKNavigationDelegate, WKDownloadDelegate {
    let launcher = Launcher()
    var window: NSWindow!
    var webView: WKWebView?
    var statusItem: NSStatusItem?
    var port = defaultPort
    var statusLabel: NSTextField?
    var spinner: NSProgressIndicator?
    var lastDownloadURL: URL?

    // ---------- 生命周期 ----------

    func applicationDidFinishLaunching(_ notification: Notification) {
        // 如果直接在 DMG 里打开：提醒先拖进「应用程序」，否则开机自启会指向临时挂载的磁盘
        if Bundle.main.bundlePath.hasPrefix("/Volumes/") {
            let alert = NSAlert()
            alert.messageText = "请先把「拾播」安装到「应用程序」文件夹"
            alert.informativeText = "在这个窗口里把「拾播」拖到左边的「应用程序」文件夹，然后再从「应用程序」里打开它。\n现在直接打开也能用，但重启电脑后后台录制会失效。"
            alert.addButton(withTitle: "退出，去安装")
            alert.addButton(withTitle: "仍要直接打开")
            if alert.runModal() == .alertFirstButtonReturn {
                NSApp.terminate(nil)
                return
            }
        }
        buildMainMenu()
        buildStatusItem()
        buildWindow()

        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            guard let self = self else { return }
            let result = self.launcher.prepare()
            DispatchQueue.main.async {
                if let error = result.error {
                    self.showStartupError(error)
                } else {
                    self.port = result.port
                    self.loadWeb(port: result.port)
                }
            }
        }
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { false }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        showWindow()
        return true
    }

    // ---------- 菜单 ----------

    func buildMainMenu() {
        let mainMenu = NSMenu()

        let appItem = NSMenuItem()
        mainMenu.addItem(appItem)
        let appMenu = NSMenu()
        appMenu.addItem(withTitle: "关于拾播", action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)), keyEquivalent: "")
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: "隐藏拾播", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        let hideOthers = appMenu.addItem(withTitle: "隐藏其他", action: #selector(NSApplication.hideOtherApplications(_:)), keyEquivalent: "h")
        hideOthers.keyEquivalentModifierMask = [.command, .option]
        appMenu.addItem(withTitle: "全部显示", action: #selector(NSApplication.unhideAllApplications(_:)), keyEquivalent: "")
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: "退出拾播（录制继续）", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        appItem.submenu = appMenu

        let editItem = NSMenuItem()
        mainMenu.addItem(editItem)
        let editMenu = NSMenu(title: "编辑")
        editMenu.addItem(withTitle: "撤销", action: Selector(("undo:")), keyEquivalent: "z")
        let redo = editMenu.addItem(withTitle: "重做", action: Selector(("redo:")), keyEquivalent: "z")
        redo.keyEquivalentModifierMask = [.command, .shift]
        editMenu.addItem(.separator())
        editMenu.addItem(withTitle: "剪切", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        editMenu.addItem(withTitle: "拷贝", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        editMenu.addItem(withTitle: "粘贴", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        editMenu.addItem(withTitle: "全选", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        editItem.submenu = editMenu

        let windowItem = NSMenuItem()
        mainMenu.addItem(windowItem)
        let windowMenu = NSMenu(title: "窗口")
        windowMenu.addItem(withTitle: "最小化", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        windowMenu.addItem(withTitle: "缩放", action: #selector(NSWindow.performZoom(_:)), keyEquivalent: "")
        windowItem.submenu = windowMenu

        NSApp.mainMenu = mainMenu
        NSApp.windowsMenu = windowMenu
    }

    func buildStatusItem() {
        let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
        if let button = item.button {
            let image = NSImage(systemSymbolName: "record.circle", accessibilityDescription: "拾播")
            image?.isTemplate = true
            button.image = image
            button.toolTip = "拾播"
        }
        let menu = NSMenu()
        let open = NSMenuItem(title: "打开界面", action: #selector(showWindow), keyEquivalent: "")
        open.target = self
        menu.addItem(open)
        menu.addItem(.separator())
        let quitKeep = NSMenuItem(title: "退出界面（录制继续）", action: #selector(quitKeepService), keyEquivalent: "")
        quitKeep.target = self
        menu.addItem(quitKeep)
        let quitStop = NSMenuItem(title: "退出并停止后台录制…", action: #selector(quitAndStopService), keyEquivalent: "")
        quitStop.target = self
        menu.addItem(quitStop)
        item.menu = menu
        statusItem = item
    }

    // ---------- 窗口 ----------

    func buildWindow() {
        window = NSWindow(
            contentRect: NSRect(x: 0, y: 0, width: 1220, height: 820),
            styleMask: [.titled, .closable, .miniaturizable, .resizable],
            backing: .buffered,
            defer: false
        )
        window.title = "拾播"
        window.minSize = NSSize(width: 920, height: 620)
        window.isReleasedWhenClosed = false
        window.delegate = self
        window.center()

        let container = NSView(frame: NSRect(x: 0, y: 0, width: 1220, height: 820))
        container.autoresizingMask = [.width, .height]
        window.contentView = container

        let label = NSTextField(labelWithString: "正在启动拾播…")
        label.font = NSFont.systemFont(ofSize: 16, weight: .medium)
        label.textColor = .secondaryLabelColor
        label.alignment = .center
        label.translatesAutoresizingMaskIntoConstraints = false
        container.addSubview(label)
        NSLayoutConstraint.activate([
            label.centerXAnchor.constraint(equalTo: container.centerXAnchor),
            label.centerYAnchor.constraint(equalTo: container.centerYAnchor),
        ])
        statusLabel = label

        let progress = NSProgressIndicator()
        progress.style = .spinning
        progress.controlSize = .small
        progress.isIndeterminate = true
        progress.translatesAutoresizingMaskIntoConstraints = false
        container.addSubview(progress)
        NSLayoutConstraint.activate([
            progress.centerXAnchor.constraint(equalTo: container.centerXAnchor),
            progress.bottomAnchor.constraint(equalTo: label.topAnchor, constant: -12),
        ])
        progress.startAnimation(nil)
        spinner = progress

        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    @objc func showWindow() {
        if window.isMiniaturized { window.deminiaturize(nil) }
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        notifyWebResume()
    }

    private func notifyWebResume() {
        webView?.evaluateJavaScript("window.dispatchEvent(new Event('liveglean:resume'))", completionHandler: nil)
    }

    func applicationDidBecomeActive(_ notification: Notification) {
        notifyWebResume()
    }

    func windowShouldClose(_ sender: NSWindow) -> Bool {
        sender.orderOut(nil)
        return false
    }

    @objc func quitKeepService() {
        NSApp.terminate(nil)
    }

    @objc func quitAndStopService() {
        let alert = NSAlert()
        alert.messageText = "要停止后台录制服务吗？"
        alert.informativeText = "正在进行的录制会停止（已录的内容会保存）。之后想继续录，重新打开「拾播」即可。"
        alert.addButton(withTitle: "继续录制")
        alert.addButton(withTitle: "停止服务并退出")
        let response = alert.runModal()
        if response == .alertSecondButtonReturn {
            launcher.stopAgent()
            NSApp.terminate(nil)
        }
    }

    // ---------- WebView ----------

    func loadWeb(port: Int) {
        let config = WKWebViewConfiguration()
        config.defaultWebpagePreferences.allowsContentJavaScript = true
        let web = WKWebView(frame: window.contentView?.bounds ?? .zero, configuration: config)
        web.autoresizingMask = [.width, .height]
        web.navigationDelegate = self
        window.contentView = web
        webView = web
        if let url = URL(string: "http://127.0.0.1:\(port)/") {
            web.load(URLRequest(url: url))
        }
    }

    func showStartupError(_ message: String) {
        spinner?.stopAnimation(nil)
        spinner?.isHidden = true
        statusLabel?.stringValue = message
        statusLabel?.textColor = .systemRed
        statusLabel?.maximumNumberOfLines = 0
        statusLabel?.preferredMaxLayoutWidth = 760

        let alert = NSAlert()
        alert.messageText = "拾播没能启动"
        alert.informativeText = message
        alert.addButton(withTitle: "好")
        alert.runModal()
    }

    func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        guard let url = navigationAction.request.url else {
            decisionHandler(.allow)
            return
        }
        let host = url.host ?? ""
        let internalHost = host == "127.0.0.1" || host == "localhost" || url.scheme == "about" || url.scheme == "data"
        if internalHost {
            decisionHandler(.allow)
            return
        }
        // 外部链接（例如「直播间」）用默认浏览器打开
        if navigationAction.navigationType == .linkActivated || navigationAction.targetFrame == nil {
            NSWorkspace.shared.open(url)
            decisionHandler(.cancel)
        } else {
            decisionHandler(.allow)
        }
    }

    // 导出 Markdown / zip 等附件：交给 WKDownload 保存到「下载」文件夹
    func webView(_ webView: WKWebView, decidePolicyFor navigationResponse: WKNavigationResponse,
                 decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
        if let http = navigationResponse.response as? HTTPURLResponse,
           let disposition = http.value(forHTTPHeaderField: "Content-Disposition")?.lowercased(),
           disposition.contains("attachment") {
            decisionHandler(.download)
            return
        }
        decisionHandler(.allow)
    }

    func webView(_ webView: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) {
        download.delegate = self
    }

    func webView(_ webView: WKWebView, navigationResponse: WKNavigationResponse, didBecome download: WKDownload) {
        download.delegate = self
    }

    func download(_ download: WKDownload, decideDestinationUsing response: URLResponse, suggestedFilename: String,
                  completionHandler: @escaping (URL?) -> Void) {
        let fm = FileManager.default
        guard let downloads = fm.urls(for: .downloadsDirectory, in: .userDomainMask).first else {
            completionHandler(nil)
            return
        }
        try? fm.createDirectory(at: downloads, withIntermediateDirectories: true)
        var dest = downloads.appendingPathComponent(suggestedFilename)
        if fm.fileExists(atPath: dest.path) {
            let base = dest.deletingPathExtension().lastPathComponent
            let ext = dest.pathExtension
            let stamp = Int(Date().timeIntervalSince1970)
            var idx = 1
            while fm.fileExists(atPath: dest.path) {
                let suffix = idx == 1 ? "\(stamp)" : "\(stamp)-\(idx)"
                let name = ext.isEmpty ? "\(base)-\(suffix)" : "\(base)-\(suffix).\(ext)"
                dest = downloads.appendingPathComponent(name)
                idx += 1
            }
        }
        lastDownloadURL = dest
        completionHandler(dest)
    }

    func downloadDidFinish(_ download: WKDownload) {
        DispatchQueue.main.async { [weak self] in
            if let url = self?.lastDownloadURL {
                NSWorkspace.shared.activateFileViewerSelecting([url])
            }
        }
    }

    func download(_ download: WKDownload, didFailWithError error: Error, resumeData: Data?) {
        DispatchQueue.main.async {
            let alert = NSAlert()
            alert.messageText = "导出文件保存失败"
            alert.informativeText = error.localizedDescription
            alert.addButton(withTitle: "好")
            alert.runModal()
        }
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        if webView.url == nil {
            showStartupError("界面加载失败：\(error.localizedDescription)")
        }
    }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(.regular)
app.run()
