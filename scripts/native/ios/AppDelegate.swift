import Flutter
import UIKit
import WebKit

@main
@objc class AppDelegate: FlutterAppDelegate, FlutterImplicitEngineDelegate {
  override func application(
    _ application: UIApplication,
    didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]?
  ) -> Bool {
    HammerheadAuthBridge.shared.startMonitoring()
    return super.application(application, didFinishLaunchingWithOptions: launchOptions)
  }

  func didInitializeImplicitFlutterEngine(_ engineBridge: FlutterImplicitEngineBridge) {
    GeneratedPluginRegistrant.register(with: engineBridge.pluginRegistry)
  }
}

// MARK: - Weak WKScriptMessageHandler Proxy

private final class WeakScriptMessageHandler: NSObject, WKScriptMessageHandler {
  weak var target: WKScriptMessageHandler?

  init(target: WKScriptMessageHandler) {
    self.target = target
    super.init()
  }

  func userContentController(
    _ userContentController: WKUserContentController,
    didReceive message: WKScriptMessage
  ) {
    target?.userContentController(userContentController, didReceive: message)
  }
}

// MARK: - File-Trigger Bridge (Python <-> iOS WKWebView)

final class HammerheadAuthBridge {
  static let shared = HammerheadAuthBridge()

  private var timer: Timer?
  private weak var activeNavController: UINavigationController?
  private let triggerFileName = "hh_webview_trigger.json"

  private init() {}

  func startMonitoring() {
    guard timer == nil else { return }
    let pollTimer = Timer(timeInterval: 0.5, repeats: true) { [weak self] _ in
      self?.checkTriggerFiles()
    }
    RunLoop.main.add(pollTimer, forMode: .common)
    timer = pollTimer
  }

  private func candidateDirectories() -> [URL] {
    var dirs: [URL] = [URL(fileURLWithPath: NSTemporaryDirectory(), isDirectory: true)]
    let fm = FileManager.default
    if let caches = fm.urls(for: .cachesDirectory, in: .userDomainMask).first {
      dirs.append(caches)
    }
    if let appSupport = fm.urls(for: .applicationSupportDirectory, in: .userDomainMask).first {
      dirs.append(appSupport.appendingPathComponent("data", isDirectory: true))
      dirs.append(appSupport)
    }
    if let docs = fm.urls(for: .documentDirectory, in: .userDomainMask).first {
      dirs.append(docs)
    }
    return dirs
  }

  private func checkTriggerFiles() {
    let fm = FileManager.default
    var foundData: Data?

    for dir in candidateDirectories() {
      let fileURL = dir.appendingPathComponent(triggerFileName)
      if fm.fileExists(atPath: fileURL.path) {
        if foundData == nil {
          foundData = try? Data(contentsOf: fileURL)
        }
        try? fm.removeItem(at: fileURL)
      }
    }

    guard let data = foundData,
          let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
          let targetUrl = json["target_url"] as? String,
          let callbackUrl = json["callback_url"] as? String,
          !targetUrl.isEmpty,
          !callbackUrl.isEmpty
    else {
      return
    }

    let clearSession = (json["clear_session"] as? Bool) ?? false
    presentAuthWebView(targetUrl: targetUrl, callbackUrl: callbackUrl, clearSession: clearSession)
  }

  private func presentAuthWebView(targetUrl: String, callbackUrl: String, clearSession: Bool) {
    let showBlock = { [weak self] in
      guard let self = self, let presenter = Self.topMostViewController() else { return }
      let authVC = HammerheadAuthViewController(
        targetUrl: targetUrl,
        callbackUrl: callbackUrl,
        clearSession: clearSession
      )
      let nav = UINavigationController(rootViewController: authVC)
      nav.modalPresentationStyle = .pageSheet
      self.activeNavController = nav
      presenter.present(nav, animated: true)
    }

    if let existing = activeNavController {
      existing.dismiss(animated: false) {
        showBlock()
      }
    } else {
      showBlock()
    }
  }

  private static func topMostViewController() -> UIViewController? {
    let scenes = UIApplication.shared.connectedScenes
      .compactMap { $0 as? UIWindowScene }
      .filter { $0.activationState == .foregroundActive || $0.activationState == .foregroundInactive }

    let window = scenes
      .flatMap { $0.windows }
      .first(where: { $0.isKeyWindow })
      ?? scenes.flatMap { $0.windows }.first

    var top = window?.rootViewController
    while let presented = top?.presentedViewController {
      top = presented
    }
    return top
  }
}

// MARK: - Hammerhead / SRAM OAuth2 PKCE WKWebView Controller

final class HammerheadAuthViewController: UIViewController, WKNavigationDelegate, WKUIDelegate, WKScriptMessageHandler {
  private let targetUrl: String
  private let callbackUrl: String
  private let clearSession: Bool

  private var webView: WKWebView!
  private var popupWebViews: [WKWebView] = []
  private var spinner: UIActivityIndicatorView!
  private var completed = false

  private let mobileSafariUserAgent =
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_6 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.6 Mobile/15E148 Safari/604.1"

  init(targetUrl: String, callbackUrl: String, clearSession: Bool) {
    self.targetUrl = targetUrl
    self.callbackUrl = callbackUrl
    self.clearSession = clearSession
    super.init(nibName: nil, bundle: nil)
  }

  @available(*, unavailable)
  required init?(coder: NSCoder) {
    fatalError("init(coder:) has not been implemented")
  }

  deinit {
    webView?.configuration.userContentController.removeScriptMessageHandler(forName: "powerPlannerAuth")
  }

  override func viewDidLoad() {
    super.viewDidLoad()
    overrideUserInterfaceStyle = .dark
    view.backgroundColor = UIColor(red: 0.08, green: 0.10, blue: 0.13, alpha: 1.0)
    navigationItem.title = "Hammerhead / SRAM Login"

    navigationItem.leftBarButtonItem = UIBarButtonItem(
      barButtonSystemItem: .cancel,
      target: self,
      action: #selector(onCancelTapped)
    )

    spinner = UIActivityIndicatorView(style: .medium)
    spinner.hidesWhenStopped = true
    navigationItem.rightBarButtonItem = UIBarButtonItem(customView: spinner)

    let config = WKWebViewConfiguration()
    config.websiteDataStore = .default()
    config.preferences.javaScriptCanOpenWindowsAutomatically = true

    let contentController = WKUserContentController()
    contentController.add(WeakScriptMessageHandler(target: self), name: "powerPlannerAuth")

    let js = """
    (function() {
        if (window.location.hostname !== 'dashboard.hammerhead.io') return;
        if (window.__ppAuthInstalled) return;
        window.__ppAuthInstalled = true;

        function parseJwt(tok) {
            if (!tok || typeof tok !== 'string') return null;
            var clean = tok.trim();
            if (clean.toLowerCase().indexOf('bearer ') === 0) {
                clean = clean.slice(7).trim();
            }
            var parts = clean.split('.');
            if (parts.length !== 3) return null;
            try {
                var b64 = parts[1].replace(/-/g, '+').replace(/_/g, '/');
                while (b64.length % 4 !== 0) b64 += '=';
                var raw = atob(b64);
                var payload = JSON.parse(raw);
                var uid = payload.sub || payload.user_id || payload.id;
                if (!uid) return null;
                if (payload.exp && (payload.exp * 1000) < Date.now()) return null;
                var email = payload.email || payload.preferred_username || payload.name || '';
                return { token: clean, userId: String(uid), email: String(email) };
            } catch (e) {
                return null;
            }
        }

        function reportToken(rawToken, extraUserId, extraEmail) {
            if (window.__ppTokenReported) return;
            var parsed = parseJwt(rawToken);
            if (!parsed) return;
            window.__ppTokenReported = true;
            try {
                window.webkit.messageHandlers.powerPlannerAuth.postMessage({
                    token: parsed.token,
                    userId: extraUserId || parsed.userId || '',
                    email: extraEmail || parsed.email || ''
                });
            } catch (e) {}
        }

        var jwtRegex = /eyJ[A-Za-z0-9_-]{10,}\\.eyJ[A-Za-z0-9_-]{10,}\\.[A-Za-z0-9_-]{10,}/g;
        function scanStorage() {
            if (window.__ppTokenReported) return;
            if (window.location.hostname !== 'dashboard.hammerhead.io') return;
            var path = window.location.pathname || '';
            if (path.indexOf('/login') === 0 || path.indexOf('/auth') === 0) return;

            var stores = [window.localStorage, window.sessionStorage];
            for (var s = 0; s < stores.length; s++) {
                var st = stores[s];
                if (!st) continue;
                try {
                    for (var i = 0; i < st.length; i++) {
                        var k = st.key(i);
                        var v = st.getItem(k);
                        if (!v) continue;
                        var matches = v.match(jwtRegex);
                        if (matches) {
                            for (var m = 0; m < matches.length; m++) {
                                if (parseJwt(matches[m])) {
                                    reportToken(matches[m]);
                                    return;
                                }
                            }
                        }
                    }
                } catch (e) {}
            }
        }
        setInterval(scanStorage, 500);
    })();
    """
    let userScript = WKUserScript(source: js, injectionTime: .atDocumentEnd, forMainFrameOnly: true)
    contentController.addUserScript(userScript)
    config.userContentController = contentController

    webView = WKWebView(frame: view.bounds, configuration: config)
    webView.autoresizingMask = [.flexibleWidth, .flexibleHeight]
    webView.navigationDelegate = self
    webView.uiDelegate = self
    webView.customUserAgent = mobileSafariUserAgent
    view.addSubview(webView)

    let startLoad = { [weak self] in
      guard let self = self, let url = URL(string: self.targetUrl) else { return }
      self.spinner.startAnimating()
      self.webView.load(URLRequest(url: url))
    }

    if clearSession {
      let dataStore = WKWebsiteDataStore.default()
      let types = WKWebsiteDataStore.allWebsiteDataTypes()
      dataStore.fetchDataRecords(ofTypes: types) { records in
        dataStore.removeData(ofTypes: types, for: records) {
          DispatchQueue.main.async {
            startLoad()
          }
        }
      }
    } else {
      startLoad()
    }
  }

  @objc private func onCancelTapped() {
    dismiss(animated: true)
  }

  func webView(
    _ webView: WKWebView,
    createWebViewWith configuration: WKWebViewConfiguration,
    for navigationAction: WKNavigationAction,
    windowFeatures: WKWindowFeatures
  ) -> WKWebView? {
    configuration.preferences.javaScriptCanOpenWindowsAutomatically = true
    let popup = WKWebView(frame: view.bounds, configuration: configuration)
    popup.autoresizingMask = [.flexibleWidth, .flexibleHeight]
    popup.navigationDelegate = self
    popup.uiDelegate = self
    popup.customUserAgent = mobileSafariUserAgent
    view.addSubview(popup)
    popupWebViews.append(popup)
    return popup
  }

  func webViewDidClose(_ webView: WKWebView) {
    if let idx = popupWebViews.firstIndex(of: webView) {
      popupWebViews.remove(at: idx)
      webView.removeFromSuperview()
    }
  }

  func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
    spinner.stopAnimating()
  }

  func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
    spinner.stopAnimating()
  }

  private func interceptOAuthCallbackIfPresent(_ url: URL?) -> Bool {
    guard let url = url else { return false }
    let host = (url.host ?? "").lowercased()
    let path = url.path
    if host == "dashboard.hammerhead.io" && path.hasPrefix("/accounts/callback") {
      if let comps = URLComponents(url: url, resolvingAgainstBaseURL: false),
         let items = comps.queryItems,
         let codeItem = items.first(where: { $0.name == "code" }),
         let code = codeItem.value, !code.isEmpty
      {
        if !completed {
          completed = true
          reportOAuthCode(code)
        }
        return true
      }
    }
    return false
  }

  func webView(
    _ webView: WKWebView,
    decidePolicyFor navigationAction: WKNavigationAction,
    decisionHandler: @escaping (WKNavigationActionPolicy) -> Void
  ) {
    if interceptOAuthCallbackIfPresent(navigationAction.request.url) {
      decisionHandler(.cancel)
      return
    }
    decisionHandler(.allow)
  }

  func webView(
    _ webView: WKWebView,
    decidePolicyFor navigationResponse: WKNavigationResponse,
    decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void
  ) {
    if interceptOAuthCallbackIfPresent(navigationResponse.response.url) {
      decisionHandler(.cancel)
      return
    }
    decisionHandler(.allow)
  }

  private func reportOAuthCode(_ code: String) {
    spinner.startAnimating()
    navigationItem.title = "Verbinde mit Hammerhead…"

    var comps = URLComponents(string: callbackUrl)
    comps?.queryItems = [URLQueryItem(name: "code", value: code)]

    guard let finalUrl = comps?.url else {
      dismiss(animated: true)
      return
    }

    URLSession.shared.dataTask(with: finalUrl) { [weak self] data, response, _ in
      let statusCode = (response as? HTTPURLResponse)?.statusCode ?? 0
      DispatchQueue.main.async {
        guard let self = self else { return }
        self.spinner.stopAnimating()
        if statusCode == 200 {
          self.navigationItem.title = "✅ Verbunden!"
          if let data = data, let html = String(data: data, encoding: .utf8) {
            self.webView.loadHTMLString(html, baseURL: nil)
          }
          DispatchQueue.main.asyncAfter(deadline: .now() + 0.7) { [weak self] in
            self?.dismiss(animated: true)
          }
        } else {
          self.completed = false
          self.navigationItem.title = "⚠️ Anmeldung fehlgeschlagen"
          if let data = data, let html = String(data: data, encoding: .utf8) {
            self.webView.loadHTMLString(html, baseURL: nil)
          }
        }
      }
    }.resume()
  }

  func userContentController(
    _ userContentController: WKUserContentController,
    didReceive message: WKScriptMessage
  ) {
    guard !completed,
          let body = message.body as? [String: Any],
          let token = body["token"] as? String,
          !token.isEmpty
    else {
      return
    }

    completed = true
    let userId = (body["userId"] as? String) ?? ""
    let email = (body["email"] as? String) ?? "Hammerhead SRAM SSO"

    var comps = URLComponents(string: callbackUrl)
    comps?.queryItems = [
      URLQueryItem(name: "token", value: token),
      URLQueryItem(name: "user_id", value: userId),
      URLQueryItem(name: "email", value: email),
    ]

    guard let finalUrl = comps?.url else {
      dismiss(animated: true)
      return
    }

    URLSession.shared.dataTask(with: finalUrl) { [weak self] _, _, _ in
      DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) {
        self?.dismiss(animated: true)
      }
    }.resume()
  }
}
