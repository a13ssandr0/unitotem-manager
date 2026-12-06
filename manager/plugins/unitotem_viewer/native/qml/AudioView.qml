import QtQuick
import QtMultimedia
import UniTotem.Native 1.0

// Hidden audio pane: loops forever, volume/mute/output like VideoView, paused while inactive.
Item {
    id: root

    property url source
    property int fit: 0            // unused: nothing is drawn
    property string bgColor: ""
    property bool active: true
    property real volume: 1.0
    property bool muted: false
    property string audioDevice: ""
    signal loaded()
    signal failed(string reason)

    property bool announced: false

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

    MediaPlayer {
        id: player
        source: root.source
        loops: MediaPlayer.Infinite
        audioOutput: AudioOutput {
            volume: Math.min(1, Math.max(0, root.volume))
            muted: root.muted
            device: route.device
        }
        onErrorOccurred: (error, errorString) => root.fail(errorString)
        onMediaStatusChanged: {
            if (mediaStatus === MediaPlayer.InvalidMedia) root.fail(errorString !== "" ? errorString : qsTr("invalid media"))
            if ((mediaStatus === MediaPlayer.LoadedMedia || mediaStatus === MediaPlayer.BufferedMedia) && !root.announced) {
                root.announced = true
                root.loaded()
            }
        }
    }

    function sync() {
        if (root.source.toString() === "") return
        if (active) player.play(); else player.pause()
    }
    onActiveChanged: sync()
    onSourceChanged: {
        reported = false
        announced = false
        Qt.callLater(sync)
    }
}
