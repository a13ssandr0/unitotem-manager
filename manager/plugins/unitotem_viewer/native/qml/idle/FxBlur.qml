import QtQuick
import QtQuick.Effects

// Gaussian blur of the content (CSS `filter: blur(Npx)`, N = sigma in pixels) with MultiEffect (OpenGL ES 2.0 shaders).
// The software scene graph has no shader effects: there the content is shown unblurred.
Item {
    id: root
    default property alias content: holder.data
    property real blurPx: 0
    // MultiEffect blur (0..1) per pixel of gaussian sigma, with blurMax fixed below; 0.15 fits CEF frames on a Pi 4
    property real blurPerPx: 0.15
    readonly property bool effect: GraphicsInfo.api !== GraphicsInfo.Software && blurPx > 0.05

    Item { id: holder; anchors.fill: parent; visible: !root.effect }
    Loader {
        anchors.fill: parent
        active: root.effect
        sourceComponent: MultiEffect {
            source: holder
            anchors.fill: parent
            autoPaddingEnabled: true
            blurEnabled: true
            blurMax: 64
            blur: Math.min(1, root.blurPx * root.blurPerPx)
        }
    }
}
