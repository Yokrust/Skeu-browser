// Capture only the temporary browser's normal window and its attached controls.
import AppKit
import ScreenCaptureKit

@MainActor func capture(pid: pid_t, destination: URL, pixels: CGSize) async throws {
    _ = NSApplication.shared
    guard CGMainDisplayID() != 0 else {
        throw NSError(domain: "Skeu", code: 3, userInfo: [NSLocalizedDescriptionKey: "A graphical login session is required."])
    }
    let content = try await SCShareableContent.excludingDesktopWindows(true, onScreenWindowsOnly: true)
    let windows = content.windows.filter {
        guard $0.owningApplication?.processID == pid, $0.windowLayer == 0 else { return false }
        let scale = CGFloat(SCContentFilter(desktopIndependentWindow: $0).pointPixelScale)
        return abs($0.frame.width * scale - pixels.width) <= 2 &&
               abs($0.frame.height * scale - pixels.height) <= 2
    }
    guard windows.count == 1, let window = windows.first else {
        throw NSError(domain: "Skeu", code: 1, userInfo: [
            NSLocalizedDescriptionKey: "Expected one normal ESR window for the temporary profile; found \(windows.count)."
        ])
    }
    let filter = SCContentFilter(desktopIndependentWindow: window)
    let config = SCStreamConfiguration()
    config.ignoreShadowsSingleWindow = true
    config.showsCursor = false
    if #available(macOS 14.2, *) { config.includeChildWindows = true }
    let scale = CGFloat(filter.pointPixelScale)
    config.width = Int((window.frame.width * scale).rounded())
    config.height = Int((window.frame.height * scale).rounded())
    let image = try await SCScreenshotManager.captureImage(contentFilter: filter, configuration: config)
    guard let png = NSBitmapImageRep(cgImage: image).representation(using: .png, properties: [:]) else {
        throw NSError(domain: "Skeu", code: 2)
    }
    try png.write(to: destination, options: .atomic)
    let bounds = ["width": window.frame.width, "height": window.frame.height, "scale": scale]
    FileHandle.standardOutput.write(try JSONSerialization.data(withJSONObject: bounds))
}

let args = CommandLine.arguments
guard args.count >= 3, let pid = Int32(args[1]) else { exit(1) }
if args[2] == "--activate" {
    guard let app = NSRunningApplication(processIdentifier: pid),
          app.activate(options: [.activateAllWindows]) else { exit(1) }
    for _ in 0..<50 {
        if NSWorkspace.shared.frontmostApplication?.processIdentifier == pid { exit(0) }
        try await Task.sleep(nanoseconds: 100_000_000)
    }
    exit(1)
}
guard args.count == 5, let width = Double(args[3]), let height = Double(args[4]) else { exit(1) }
do {
    try await capture(pid: pid, destination: URL(fileURLWithPath: args[2]), pixels: CGSize(width: width, height: height))
} catch {
    FileHandle.standardError.write(Data("Native window capture failed. \(error.localizedDescription)\n".utf8))
    exit(1)
}
