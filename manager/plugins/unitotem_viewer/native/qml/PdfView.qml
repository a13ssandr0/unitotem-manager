import QtQuick
import UniTotem.Native 1.0

// One page of a PDF: the cached image (a full pane with the paper placed by the fit mode) over the background colour.
Item {
    id: root
    property string file: ""
    property int page: 1
    property int fit: 0
    property string bgColor: ""
    property bool active: true
    property string cacheDir: ""
    property int outputRotation: 0
    property int pages: 1
    property int shownPage: 0
    readonly property color paneColor: bgColor === "" ? "#000000" : bgColor

    signal loaded()
    signal failed(string reason)
    signal pageCount(int count)

    clip: true

    function prune(files) { renderer.prune(files) }

    Rectangle { anchors.fill: parent; color: root.paneColor }

    PdfRenderer {
        id: renderer
        file: root.file
        page: root.page
        paneWidth: Math.max(1, Math.round(root.width * Screen.devicePixelRatio))
        paneHeight: Math.max(1, Math.round(root.height * Screen.devicePixelRatio))
        fit: root.fit
        bgColor: root.paneColor.toString().substring(0, 7)
        rotation: root.outputRotation
        cacheDir: root.cacheDir
        onCountKnown: n => { root.pages = n; root.pageCount(n) }
        onImageReady: (n, url) => { root.shownPage = n; image.source = url }
        onFailedWith: reason => root.failed(reason)
    }

    Image {
        id: image
        anchors.fill: parent
        fillMode: Image.Stretch
        asynchronous: true
        cache: false
        retainWhileLoading: true
        smooth: false
        onStatusChanged: {
            if (status === Image.Error) {
                source = ""
                renderer.rerender()
            } else if (status === Image.Ready) {
                if (root.Window.window) root.Window.window.frameSwapped.connect(announce)
                else announce()
                if (root.Window.window) root.Window.window.update()
            }
        }
        function announce() {
            if (root.Window.window) root.Window.window.frameSwapped.disconnect(announce)
            root.loaded()
        }
    }
}
