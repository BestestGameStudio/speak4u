import Cocoa
import WebKit

final class App: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKUIDelegate, WKDownloadDelegate {
    let smoke = CommandLine.arguments.contains("--smoke-test")
    let server = Process()
    let engine = Engine()
    var window: NSWindow!
    var web: WKWebView!
    var origin: URL?
    var quitting = false
    var workspace: URL!

    func applicationDidFinishLaunching(_ notification: Notification) {
        let files = FileManager.default
        let options = ProcessInfo.processInfo.environment
        let documents = files.urls(for: .documentDirectory, in: .userDomainMask)[0]
        let path = options["SPEAK4U_WORKSPACE"] ?? UserDefaults.standard.string(forKey: "workspace")
        workspace = path.map { URL(fileURLWithPath: $0) } ?? documents.appendingPathComponent("Speak4U")
        let config = WKWebViewConfiguration()
        config.mediaTypesRequiringUserActionForPlayback = []
        web = WKWebView(frame: .zero, configuration: config)
        web.uiDelegate = self
        web.navigationDelegate = self
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1100, height: 800),
                          styleMask: [.titled, .closable, .resizable, .miniaturizable],
                          backing: .buffered, defer: false)
        window.title = "Speak4U"
        window.contentView = web
        window.minSize = NSSize(width: 440, height: 500)
        window.center()
        window.setFrameAutosaveName("Speak4U")
        menu()
        if !smoke {
            window.makeKeyAndOrderFront(nil)
            NSApp.activate(ignoringOtherApps: true)
        }
        engine.prepare(in: window, smoke: smoke) { runtime in
            self.startServer(runtime)
        }
    }

    func startServer(_ runtime: URL) {
        window.contentView = web
        do {
            try FileManager.default.createDirectory(at: workspace, withIntermediateDirectories: true)
            let pipe = Pipe()
            server.executableURL = runtime.appendingPathComponent("bin/python3.14")
            server.arguments = ["-P", "-s", "-B", "-u", "-m", "speak4u_ui.training", "--port", "0",
                                "--workspace", workspace.path]
            server.currentDirectoryURL = workspace
            var env = ProcessInfo.processInfo.environment.filter { !$0.key.hasPrefix("PYTHON") }
            env["PYTHONPATH"] = Bundle.main.resourceURL!.appendingPathComponent("app").path
            env["PATH"] = runtime.appendingPathComponent("bin").path + ":/usr/bin:/bin"
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            env["PYTHONNOUSERSITE"] = "1"
            env["PYTHONSAFEPATH"] = "1"
            server.environment = env
            server.standardOutput = pipe
            server.terminationHandler = { [weak self] _ in
                DispatchQueue.main.async {
                    if let self, !self.quitting { self.fail("The local voice service stopped.") }
                }
            }
            try server.run()
            DispatchQueue.global().async {
                let data = pipe.fileHandleForReading.availableData
                let line = String(decoding: data, as: UTF8.self).split(separator: "\n").first
                let address = line?.split(separator: " ").last.map(String.init) ?? ""
                DispatchQueue.main.async {
                    guard let url = URL(string: address), url.scheme == "http",
                          url.host == "127.0.0.1", url.port != nil else {
                        return self.fail("The local voice service did not start.")
                    }
                    self.origin = url
                    self.web.load(URLRequest(url: url))
                }
            }
            if smoke {
                DispatchQueue.main.asyncAfter(deadline: .now() + 30) { self.fail("UI startup timed out.") }
            }
        } catch { fail(error.localizedDescription) }
    }

    func menu() {
        let bar = NSMenu()
        let app = NSMenu()
        bar.addItem(withTitle: "", action: nil, keyEquivalent: "").submenu = app
        app.addItem(withTitle: "About Speak4U", action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)), keyEquivalent: "")
        app.addItem(.separator())
        app.addItem(withTitle: "Show Workspace", action: #selector(showWorkspace), keyEquivalent: "o").target = self
        app.addItem(withTitle: "Choose Workspace…", action: #selector(chooseWorkspace), keyEquivalent: "").target = self
        app.addItem(.separator())
        app.addItem(withTitle: "Hide Speak4U", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        app.addItem(withTitle: "Quit Speak4U", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        let edit = NSMenu(title: "Edit")
        bar.addItem(withTitle: "", action: nil, keyEquivalent: "").submenu = edit
        for (title, action, key) in [("Undo", "undo:", "z"), ("Cut", "cut:", "x"), ("Copy", "copy:", "c"),
                                     ("Paste", "paste:", "v"), ("Select All", "selectAll:", "a")] {
            edit.addItem(withTitle: title, action: Selector(action), keyEquivalent: key)
        }
        NSApp.mainMenu = bar
    }

    @objc func showWorkspace() { NSWorkspace.shared.open(workspace) }
    @objc func chooseWorkspace() {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.canCreateDirectories = true
        panel.message = "Choose the folder containing runs and VoiceRecordings. Reopen Speak4U to switch."
        if panel.runModal() == .OK, let url = panel.url {
            UserDefaults.standard.set(url.path, forKey: "workspace")
        }
    }

    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        guard let url = action.request.url, url.scheme == "http", url.host == origin?.host,
              url.port == origin?.port else { return decisionHandler(.cancel) }
        decisionHandler(action.shouldPerformDownload ? .download : .allow)
    }

    func webView(_ webView: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) {
        download.delegate = self
    }

    func download(_ download: WKDownload, decideDestinationUsing response: URLResponse,
                  suggestedFilename: String, completionHandler: @escaping (URL?) -> Void) {
        let panel = NSSavePanel()
        panel.nameFieldStringValue = suggestedFilename
        panel.beginSheetModal(for: window) { result in completionHandler(result == .OK ? panel.url : nil) }
    }

    func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping ([URL]?) -> Void) {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = parameters.allowsMultipleSelection
        panel.beginSheetModal(for: window) { result in completionHandler(result == .OK ? panel.urls : nil) }
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        if smoke { checkUI() }
    }

    func checkUI() {
        web.evaluateJavaScript("document.querySelector('#mode:enabled')?.options.length === 4 && !!customElements.get('ds-player')") { value, _ in
            if value as? Bool == true {
                print("Speak4U desktop UI ready")
                self.shutdown()
                exit(0)
            }
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.2) { self.checkUI() }
        }
    }

    func fail(_ message: String) {
        guard !quitting else { return }
        shutdown()
        if smoke { print(message); exit(1) }
        let alert = NSAlert()
        alert.messageText = "Speak4U could not start"
        alert.informativeText = message
        alert.runModal()
        NSApp.terminate(nil)
    }

    func shutdown() {
        quitting = true
        engine.cancel()
        if server.isRunning {
            server.interrupt()
            server.waitUntilExit()
        }
    }
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
    func applicationWillTerminate(_ notification: Notification) { shutdown() }
}

let app = NSApplication.shared
let delegate = App()
app.delegate = delegate
app.setActivationPolicy(delegate.smoke ? .accessory : .regular)
app.run()
