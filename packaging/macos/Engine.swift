import Cocoa
import CryptoKit

private struct SetupError: LocalizedError {
    let errorDescription: String?
    init(_ message: String) { errorDescription = message }
}

final class Engine: NSObject {
    private let digest = Bundle.main.infoDictionary!["EngineSHA256"] as! String
    private let size = Bundle.main.infoDictionary!["EngineBytes"] as! Int64
    private let remote = URL(string: Bundle.main.infoDictionary!["EngineURL"] as! String)!
    private let status = NSTextField(labelWithString: "")
    private let bar = NSProgressIndicator()
    private var download: URLSessionDownloadTask?
    private var timer: Timer?
    private var destination: URL!
    private var smoke = false
    private var ready: ((URL) -> Void)?
    private var stopped = false

    func prepare(in window: NSWindow, smoke: Bool, ready: @escaping (URL) -> Void) {
        self.smoke = smoke
        self.ready = ready
        let files = FileManager.default
        let support = files.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        let testCache = ProcessInfo.processInfo.environment["SPEAK4U_TEST_CACHE"].map { URL(fileURLWithPath: $0) }
        let base = smoke ? (testCache ?? files.temporaryDirectory) : support
        destination = base.appendingPathComponent("Speak4U/Engines/").appendingPathComponent(digest)
        if files.isExecutableFile(atPath: destination.appendingPathComponent("bin/python3.14").path) {
            ready(destination)
            return
        }

        let title = NSTextField(labelWithString: "Setting up Speak4U")
        title.font = .systemFont(ofSize: 24, weight: .bold)
        let detail = NSTextField(labelWithString: "The voice engine is saved on this Mac for offline use.")
        detail.textColor = .secondaryLabelColor
        bar.widthAnchor.constraint(equalToConstant: 360).isActive = true
        let stack = NSStackView(views: [title, detail, bar, status])
        stack.orientation = .vertical
        stack.spacing = 16
        let view = NSView()
        window.contentView = view
        view.addSubview(stack)
        stack.translatesAutoresizingMaskIntoConstraints = false
        NSLayoutConstraint.activate([stack.centerXAnchor.constraint(equalTo: view.centerXAnchor),
                                     stack.centerYAnchor.constraint(equalTo: view.centerYAnchor)])
        let nearby = Bundle.main.bundleURL.deletingLastPathComponent().appendingPathComponent(remote.lastPathComponent)
        if (!smoke || ProcessInfo.processInfo.environment["SPEAK4U_TEST_URL"] == nil) && files.fileExists(atPath: nearby.path) {
            install(nearby)
        } else {
            fetch()
        }
    }

    private func fetch() {
        let testURL = ProcessInfo.processInfo.environment["SPEAK4U_TEST_URL"].flatMap { URL(string: $0) }
        let url = smoke ? (testURL ?? remote) : remote
        bar.isIndeterminate = false
        bar.maxValue = Double(size)
        let task = URLSession.shared.downloadTask(with: url) { file, response, error in
            guard let file, (response as? HTTPURLResponse)?.statusCode == 200 else {
                let message = error?.localizedDescription ?? "Could not download \(url.lastPathComponent). Check your connection or choose the matching engine archive."
                DispatchQueue.main.async { self.failed(message) }
                return
            }
            // URLSession owns the file only until this completion handler returns.
            self.unpack(file)
        }
        download = task
        timer = Timer.scheduledTimer(withTimeInterval: 0.2, repeats: true) { _ in
            let received = task.countOfBytesReceived
            self.bar.doubleValue = Double(received)
            self.status.stringValue = "Downloading engine · \(received / 1_000_000) of \(self.size / 1_000_000) MB"
        }
        timer?.fire()
        task.resume()
    }

    private func install(_ file: URL) {
        DispatchQueue.global(qos: .userInitiated).async { self.unpack(file) }
    }

    private func unpack(_ file: URL) {
        DispatchQueue.main.async {
            self.timer?.invalidate()
            self.status.stringValue = "Verifying engine…"
            self.bar.isIndeterminate = true
            self.bar.startAnimation(nil)
        }
        do {
            let files = FileManager.default
            let parent = destination.deletingLastPathComponent()
            try files.createDirectory(at: parent, withIntermediateDirectories: true)
            let temp = try files.url(for: .itemReplacementDirectory, in: .userDomainMask,
                                     appropriateFor: parent, create: true)
            defer { try? files.removeItem(at: temp) }
            let archive = temp.appendingPathComponent("engine.tar.gz")
            try files.copyItem(at: file.resolvingSymlinksInPath(), to: archive)
            let input = try FileHandle(forReadingFrom: archive)
            defer { try? input.close() }
            var hash = SHA256()
            while let chunk = try input.read(upToCount: 1024 * 1024), !chunk.isEmpty {
                hash.update(data: chunk)
            }
            guard hash.finalize().map({ String(format: "%02x", $0) }).joined() == digest else {
                throw SetupError("The engine checksum does not match this app. Download it again or select the matching archive.")
            }
            DispatchQueue.main.async { self.status.stringValue = "Installing voice engine…" }
            let runtime = temp.appendingPathComponent("runtime")
            try files.createDirectory(at: runtime, withIntermediateDirectories: false)
            let tar = Process()
            tar.executableURL = URL(fileURLWithPath: "/usr/bin/tar")
            tar.arguments = ["-xzf", archive.path, "-C", runtime.path]
            try tar.run()
            tar.waitUntilExit()
            guard tar.terminationStatus == 0,
                  files.isExecutableFile(atPath: runtime.appendingPathComponent("bin/python3.14").path) else {
                throw SetupError("Could not unpack the engine. Check the available disk space and try again.")
            }
            try files.moveItem(at: runtime, to: destination)
            DispatchQueue.main.async {
                if !self.stopped { self.ready?(self.destination) }
            }
        } catch {
            DispatchQueue.main.async { self.failed(error.localizedDescription) }
        }
    }

    private func failed(_ message: String) {
        timer?.invalidate()
        guard !stopped else { return }
        if smoke { print(message); exit(1) }
        status.stringValue = "Setup paused"
        bar.stopAnimation(nil)
        let alert = NSAlert()
        alert.messageText = "Speak4U couldn’t install the voice engine"
        alert.informativeText = message
        alert.addButton(withTitle: "Retry")
        alert.addButton(withTitle: "Choose Archive…")
        alert.addButton(withTitle: "Quit")
        switch alert.runModal() {
        case .alertFirstButtonReturn: fetch()
        case .alertSecondButtonReturn:
            let picker = NSOpenPanel()
            picker.message = "Choose \(remote.lastPathComponent)"
            if picker.runModal() == .OK, let url = picker.url { install(url) }
            else { fetch() }
        default: NSApp.terminate(nil)
        }
    }

    func cancel() {
        stopped = true
        timer?.invalidate()
        download?.cancel()
    }
}
