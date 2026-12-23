// A nearly invisible window with Safari's engine and Apple's built-in test camera.
// Usage: run <url> <max seconds> <file that appears when the page is done>
import AppKit
import WebKit
final class D: NSObject, WKUIDelegate, WKNavigationDelegate {
  func webView(_ w: WKWebView, requestMediaCapturePermissionFor o: WKSecurityOrigin, initiatedByFrame f: WKFrameInfo, type: WKMediaCaptureType, decisionHandler h: @escaping @MainActor (WKPermissionDecision) -> Void) { h(.grant) }
  func webViewWebContentProcessDidTerminate(_ w: WKWebView) { print("PAGE PROCESS CRASHED"); exit(3) }
}
let a = CommandLine.arguments, app = NSApplication.shared; app.setActivationPolicy(.accessory)
let cfg = WKWebViewConfiguration(); cfg.mediaTypesRequiringUserActionForPlayback = []
cfg.websiteDataStore = .default()
cfg.preferences.setValue(true, forKey: "mockCaptureDevicesEnabled")
let r = NSRect(x: 40, y: 40, width: 820, height: 1180), web = WKWebView(frame: r, configuration: cfg), d = D()
web.uiDelegate = d; web.navigationDelegate = d
web.setValue(false, forKey: "windowOcclusionDetectionEnabled")
let win = NSWindow(contentRect: r, styleMask: [], backing: .buffered, defer: false)
win.contentView = web; win.alphaValue = 0.01; win.ignoresMouseEvents = true; win.orderBack(nil)
let act = ProcessInfo.processInfo.beginActivity(options: .userInitiated, reason: "test")
web.load(URLRequest(url: URL(string: a[1])!))
let end = Date().addingTimeInterval(Double(a[2])!)
Timer.scheduledTimer(withTimeInterval: 0.3, repeats: true) { _ in if Date() > end || FileManager.default.fileExists(atPath: a[3]) { exit(0) } }
app.run()
