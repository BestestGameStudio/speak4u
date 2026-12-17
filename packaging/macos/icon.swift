import AppKit

let resources = URL(fileURLWithPath: CommandLine.arguments[1])
let iconset = resources.appendingPathComponent("Speak4U.iconset")
try FileManager.default.createDirectory(at: iconset, withIntermediateDirectories: true)
for size in [16, 32, 128, 256, 512] {
    for scale in [1, 2] {
        let side = size * scale
        let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: side, pixelsHigh: side,
            bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
            colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
        NSGraphicsContext.saveGraphicsState()
        NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
        let transform = NSAffineTransform()
        transform.scale(by: CGFloat(side) / 1024)
        transform.concat()
        let body = NSBezierPath(roundedRect: NSRect(x: 70, y: 70, width: 884, height: 884), xRadius: 196, yRadius: 196)
        NSGradient(starting: NSColor(white: 0.07, alpha: 1), ending: NSColor(white: 0.27, alpha: 1))!.draw(in: body, angle: 90)
        NSColor(white: 0.33, alpha: 1).setStroke()
        body.lineWidth = 5
        body.stroke()
        NSColor(srgbRed: 0.39, green: 0.78, blue: 1, alpha: 1).setFill()
        for (index, height) in [144, 392, 592, 230, 396].enumerated() {
            let rect = NSRect(x: 172 + index * 150, y: 512 - height / 2, width: 80, height: height)
            NSBezierPath(roundedRect: rect, xRadius: 40, yRadius: 40).fill()
        }
        NSGraphicsContext.restoreGraphicsState()
        let suffix = scale == 2 ? "@2x" : ""
        try rep.representation(using: .png, properties: [:])!.write(to: iconset.appendingPathComponent("icon_\(size)x\(size)\(suffix).png"))
    }
}
let task = Process()
task.executableURL = URL(fileURLWithPath: "/usr/bin/iconutil")
task.arguments = ["-c", "icns", iconset.path]
try task.run()
task.waitUntilExit()
guard task.terminationStatus == 0 else { exit(1) }
try FileManager.default.removeItem(at: iconset)
