import QtQuick
import QtMultimedia
import UniTotem.Native 1.0

// Video pane: loops forever, fit like CSS object-fit, bars in the pane background (black when automatic),
// sound to the output named by audioDevice (the sink description, "" = default), paused while inactive.
Item {
    id: root

    property url source
    property int fit: 0            // 0 contain, 1 cover, 2 fill
    property string bgColor: ""    // "" = automatic (black)
    property bool active: true
    property real volume: 1.0
    property bool muted: false
    property string audioDevice: ""
    signal loaded()
    signal failed(string reason)

    property bool shown: false
    property int frames: 0         // frames delivered at the sink since the item exists (the benchmark counts them)
    property alias videoSink: output.videoSink

    readonly property bool playing: player.playbackState === MediaPlayer.PlayingState
    readonly property int position: player.position
    readonly property string outputName: route.description

    // One failure report per source
    property bool reported: false
    function fail(reason) {
        if (reported) return
        reported = true
        failed(reason)
    }

    function restart() {
        player.position = 0
        if (active) player.play()
    }

    AudioRoute { id: route; name: root.audioDevice }

    Rectangle {
        anchors.fill: parent
        color: root.bgColor === "" ? "black" : root.bgColor
    }

    MediaPlayer {
        id: player
        source: root.source
        loops: MediaPlayer.Infinite
        videoOutput: output
        audioOutput: AudioOutput {
            volume: Math.min(1, Math.max(0, root.volume))
            muted: root.muted
            device: route.device
        }
        onErrorOccurred: (error, errorString) => root.fail(errorString)
        onMediaStatusChanged: {
            if (mediaStatus === MediaPlayer.InvalidMedia) root.fail(errorString !== "" ? errorString : qsTr("invalid media"))
        }
    }

    VideoOutput {
        id: output
        anchors.fill: parent
        fillMode: root.fit === 1 ? VideoOutput.PreserveAspectCrop : (root.fit === 2 ? VideoOutput.Stretch : VideoOutput.PreserveAspectFit)
    }

    // First decoded frame: the picture is revealed and the pane reports it
    Connections {
        target: output.videoSink
        enabled: !root.shown
        function onVideoFrameChanged() {
            if (!root.shown && player.playbackState === MediaPlayer.PlayingState) {
                root.shown = true
                root.loaded()
            }
        }
    }

    Connections {
        target: output.videoSink
        function onVideoFrameChanged() { root.frames++ }
    }

    function sync() {
        if (root.source.toString() === "") return
        if (active) player.play(); else player.pause()
    }
    onActiveChanged: sync()
    onSourceChanged: {
        reported = false
        shown = false
        Qt.callLater(sync)
    }
}
