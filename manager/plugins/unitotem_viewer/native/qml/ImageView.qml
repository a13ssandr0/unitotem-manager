import QtQuick
import UniTotem.Native 1.0

// Image pane: fit contain/cover/fill centred like CSS object-fit, background behind the image across the pane
// (bgColor, or the mean colour of the picture when empty), animated GIF/WebP, SVG at the pane resolution.
Item {
    id: root

    property url source
    property int fit: 0            // 0 contain, 1 cover, 2 fill
    property string bgColor: ""    // "" = automatic
    property bool active: true
    property bool smoothScaling: true
    property bool mipmapScaling: false
    property bool prescale: true
    signal loaded()
    signal failed(string reason)

    readonly property bool automatic: bgColor === ""
    readonly property bool animated: probe.animated
    readonly property real ratio: Screen.devicePixelRatio
    readonly property bool vector: /\.svgz?$/i.test(probe.localSource.toString())
    // Pixel-snapped rectangle the picture covers (contain: inside, cover: beyond the pane, clipped; fill: the pane)
    readonly property rect frame: {
        const iw = probe.size.width, ih = probe.size.height
        if (iw <= 0 || ih <= 0 || width <= 0 || height <= 0) return Qt.rect(0, 0, 0, 0)
        if (fit === 2) return Qt.rect(0, 0, width, height)
        const sx = width / iw, sy = height / ih
        const scale = fit === 0 ? Math.min(sx, sy) : Math.max(sx, sy)
        const x0 = Math.round((width - iw * scale) / 2), y0 = Math.round((height - ih * scale) / 2)
        return Qt.rect(x0, y0, Math.round((width + iw * scale) / 2) - x0, Math.round((height + ih * scale) / 2) - y0)
    }
    // Decoded size. Raster images are drawn at their size and scaled by the GPU (bilinear, as Chromium does for moderate
    // reductions); they are decoded smaller when the reduction exceeds 2x or the image is wider than a texture a Pi 3 holds.
    // Vector images are drawn at the size shown. Qt keeps the aspect ratio: the request covers the frame.
    readonly property int maxTexture: 2048
    readonly property size request: {
        const iw = probe.size.width, ih = probe.size.height
        if (frame.width <= 0 || !prescale) return Qt.size(0, 0)
        const scale = Math.max(frame.width * ratio / iw, frame.height * ratio / ih)
        if (vector) return Qt.size(Math.max(1, Math.round(iw * scale)), Math.max(1, Math.round(ih * scale)))
        const limit = maxTexture / Math.max(iw, ih)
        const target = limit < 1 ? Math.min(scale, limit) : scale
        if (limit >= 1 && scale >= 0.5) return Qt.size(0, 0)
        return Qt.size(Math.max(1, Math.round(iw * target)), Math.max(1, Math.round(ih * target)))
    }
    property bool shown: false

    ImageProbe {
        id: probe
        source: root.source
        onChanged: {
            if (error !== "") root.failed(error)
        }
    }

    Rectangle {
        anchors.fill: parent
        color: root.automatic ? (probe.colour !== "" ? probe.colour : "black") : root.bgColor
    }

    Item {
        anchors.fill: parent
        clip: true

    Loader {
        x: root.frame.x; y: root.frame.y; width: root.frame.width; height: root.frame.height
        active: probe.localSource.toString() !== ""
        sourceComponent: probe.animated ? animatedComponent : stillComponent
    }
    }

    Component {
        id: stillComponent
        Image {
            anchors.fill: parent
            source: probe.localSource
            sourceSize: root.request
            fillMode: Image.Stretch
            asynchronous: true
            cache: false
            autoTransform: true
            smooth: root.smoothScaling
            mipmap: root.mipmapScaling
            visible: root.shown
            onStatusChanged: root.imageStatus(status)
        }
    }

    Component {
        id: animatedComponent
        AnimatedImage {
            anchors.fill: parent
            source: probe.localSource
            fillMode: Image.Stretch
            asynchronous: true
            cache: false
            playing: root.active
            smooth: root.smoothScaling
            mipmap: root.mipmapScaling
            visible: root.shown
            onStatusChanged: root.imageStatus(status)
        }
    }

    // The picture is revealed once decoded and, for the automatic background, once its colour is known
    property int imageState: Image.Null
    function imageStatus(status) {
        imageState = status
        if (status === Image.Error) failed(qsTr("cannot decode the image"))
    }
    readonly property bool ready: imageState === Image.Ready && probe.ready && probe.error === ""
    onReadyChanged: {
        shown = ready
        if (ready) Qt.callLater(loaded)
    }
    onSourceChanged: {
        shown = false
        imageState = Image.Null
    }
}
