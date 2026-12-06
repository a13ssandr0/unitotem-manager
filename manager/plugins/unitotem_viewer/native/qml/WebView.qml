import QtQuick
import QtWebEngine
import UniTotem.Native 1.0

// Web page of a pane: a top-level QtWebEngine page with the kiosk rules of the viewer (no dialogs, no popups, no downloads, no permission
// prompts). `ready` is the moment the pane may show it: load finished, load failed (the error page is shown) or loadTimeoutMs.
Item {
    id: root

    property url url
    property real zoom: 1                  // 0.25..5, laid out like the browser's zoom: a 2x zoom lays a 960 px page out on 1920 px
    property bool pinch: false             // the visitor may pinch-zoom; false forbids it whatever the page says
    property var profile: null             // shared WebEngineProfile of the stage (cookies, cache): given at creation, before the page starts
    property bool allowInsecureCerts: false
    property int loadTimeoutMs: 10000
    property int fit: 0
    property string bgColor: ""
    property bool active: true
    property alias view: web
    property alias loadRetry: retry
    readonly property bool loading: web.loading
    signal loaded()
    signal failed(string reason)
    signal ready()

    property bool _revealed: true
    property bool _retryWaiting: false
    property bool _probeWaiting: false

    // A page that loaded but stays blank after the settle time is retried like a failed load; a frozen page is probed once active
    BlankWatch {
        id: blankWatch
        objectName: "blankWatch"
        onProbe: function (ident) {
            if (!root.active) { root._probeWaiting = true; return }
            web.runJavaScript(source, WebEngineScript.ApplicationWorld, function (result) { blankWatch.answer(ident, result === true) })
        }
        onBlank: {
            var firstFailure = retry.attempts === 0
            retry.blank(String(root.url))
            if (firstFailure) root.failed("blank page")
        }
        onFilled: retry.succeeded()
    }

    // A failed load is retried with backoff and when the network returns; a frozen page waits until it is active
    LoadRetry {
        id: retry
        objectName: "loadRetry"
        onRetry: {
            if (root.active) web.reload()
            else root._retryWaiting = true
        }
    }
    onActiveChanged: {
        if (active && _retryWaiting) {
            _retryWaiting = false
            web.reload()
        }
        if (active && _probeWaiting) {
            _probeWaiting = false
            blankWatch.loaded()
        }
    }

    // Opens a page; `ready` follows once it has loaded or after loadTimeoutMs
    function open(address) {
        _revealed = false
        timeout.restart()
        retry.reset()
        blankWatch.cancel()
        _retryWaiting = false
        _probeWaiting = false
        url = address
    }

    function reload() {
        retry.reset()
        blankWatch.cancel()
        _probeWaiting = false
        web.reload()
    }

    function _reveal() {
        timeout.stop()
        if (_revealed) return
        _revealed = true
        ready()
    }

    Timer {
        id: timeout
        interval: root.loadTimeoutMs
        onTriggered: root._reveal()
    }

    // Pinch: touch-action on the root element is intersected with every page element's own, so pan-x pan-y forbids the zoom gesture
    readonly property string noPinchSource: "(function(){var s=document.createElement('style');s.textContent='html{touch-action:pan-x pan-y !important}';(document.head||document.documentElement).appendChild(s)})()"

    function applyScripts() {
        web.userScripts.collection = root.pinch ? [] : [{
            name: "unitotem-no-pinch",
            injectionPoint: WebEngineScript.DocumentReady,
            worldId: WebEngineScript.MainWorld,
            runsOnSubFrames: true,
            sourceCode: noPinchSource
        }]
    }
    onPinchChanged: applyScripts()
    Component.onCompleted: applyScripts()

    WebEngineView {
        id: web
        anchors.fill: parent
        profile: root.profile
        url: root.url
        zoomFactor: Math.min(5, Math.max(0.25, root.zoom))
        backgroundColor: "black"
        lifecycleState: root.active ? WebEngineView.LifecycleState.Active : WebEngineView.LifecycleState.Frozen
        focus: true

        settings.playbackRequiresUserGesture: false
        settings.showScrollBars: false
        settings.focusOnNavigationEnabled: false
        settings.javascriptCanOpenWindows: true
        settings.allowRunningInsecureContent: true
        settings.localContentCanAccessRemoteUrls: false
        settings.pdfViewerEnabled: false
        settings.errorPageEnabled: true
        settings.fullScreenSupportEnabled: false
        settings.accelerated2dCanvasEnabled: true
        settings.webGLEnabled: true

        onLoadingChanged: function (request) {
            if (request.status === WebEngineView.LoadStartedStatus) {
                blankWatch.cancel()
                root._probeWaiting = false
            } else if (request.status === WebEngineView.LoadSucceededStatus) {
                // the episode of a failure ends when the page is seen not blank (BlankWatch.onFilled)
                blankWatch.loaded()
                root.loaded()
                root._reveal()
            } else if (request.status === WebEngineView.LoadFailedStatus) {
                // failed() is reported once per episode; the retries are logged by LoadRetry
                var firstFailure = retry.attempts === 0
                retry.failed(String(root.url), request.errorDomain, request.errorCode, request.responseHeaders)
                if (firstFailure || retry.attempts === 0) root.failed(retry.reason(request.errorDomain, request.errorCode, request.errorString))
                root._reveal()
            }
        }
        // A kiosk: a page that opens a window is taken to it here, nothing else may ask anything of nobody
        onNewWindowRequested: function (request) { request.openIn(web) }
        onJavaScriptDialogRequested: function (request) { request.accepted = true; request.dialogAccept() }
        onAuthenticationDialogRequested: function (request) { request.accepted = true; request.dialogReject() }
        onFileDialogRequested: function (request) { request.accepted = true; request.dialogReject() }
        onContextMenuRequested: function (request) { request.accepted = true }
        onFullScreenRequested: function (request) { request.reject() }
        onPermissionRequested: function (permission) { permission.deny() }
        onCertificateError: function (error) {
            if (root.allowInsecureCerts) error.acceptCertificate()
            else error.rejectCertificate()
        }
    }
}
