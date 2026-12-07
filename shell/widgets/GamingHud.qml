pragma ComponentBehavior: Bound
import QtQuick
import ".."
import QtQuick.Layouts
import Quickshell
import Quickshell.Wayland

Scope {
    id: hudScope
    required property var modelData
    readonly property bool isPrimaryScreen: !Quickshell.screens.length || (modelData && modelData.name === Quickshell.screens[0].name)
    readonly property bool active: Session.loaded && isPrimaryScreen && Desktop.gameHudEnabled && !!Desktop.data.gameMode
    property real fps: 0
    property real frameMs: 0
    property var metricsData: ({})

    function refreshMetrics(): void {
        if (!hudScope.active) return;
        IpcClient.send("widgets", ["metrics"], (res, err) => {
            if (!err && res && typeof res === "object") {
                hudScope.metricsData = res;
            }
        });
    }

    onActiveChanged: {
        if (active) {
            refreshMetrics();
        } else {
            fps = 0;
            frameMs = 0;
        }
    }

    Loader {
        active: hudScope.active
        sourceComponent: Component {
            // qmllint disable uncreatable-type
            PanelWindow {
                // qmllint enable uncreatable-type
                id: hudWindow
                screen: hudScope.modelData
                visible: hudScope.active
                anchors { top: true; right: true }
                // qmllint disable missing-property
                margins { top: Session.visual.barTop + Session.visual.barHeight + 12; right: 16 }
                // qmllint enable missing-property
                implicitWidth: hudPill.implicitWidth
                implicitHeight: hudPill.implicitHeight
                color: "transparent"
                exclusionMode: ExclusionMode.Ignore
                WlrLayershell.namespace: "poly-gaming-hud"
                WlrLayershell.layer: WlrLayer.Overlay
                WlrLayershell.keyboardFocus: WlrKeyboardFocus.None
                mask: Region {}

                Timer {
                    interval: 1500
                    repeat: true
                    running: hudWindow.visible && hudScope.active
                    onTriggered: hudScope.refreshMetrics()
                }

                FrameAnimation {
                    id: frameSampler
                    running: hudWindow.visible && hudScope.active
                    property int frameCount: 0
                    property double elapsedSec: 0
                    onRunningChanged: {
                        if (!running) {
                            frameCount = 0;
                            elapsedSec = 0;
                        }
                    }
                    onTriggered: {
                        frameCount += 1;
                        elapsedSec += frameTime;
                        hudScope.frameMs = Math.round(frameTime * 10000) / 10;
                        if (elapsedSec >= 0.5) {
                            hudScope.fps = Math.round(frameCount / elapsedSec);
                            frameCount = 0;
                            elapsedSec = 0;
                        }
                    }
                }

                Rectangle {
                    id: hudPill
                    implicitWidth: hudRow.implicitWidth + 20
                    implicitHeight: hudRow.implicitHeight + 12
                    radius: 10
                    color: Glass.tint(Session.background, 0.82)
                    border.width: 1
                    border.color: Glass.tint(Session.accent, 0.45)

                    RowLayout {
                        id: hudRow
                        anchors.centerIn: parent
                        spacing: 12

                        readonly property var cpu: hudScope.metricsData.cpu || ({})
                        readonly property var gpu: hudScope.metricsData.gpu || ({})

                        Text {
                            text: hudScope.fps + " FPS (" + hudScope.frameMs.toFixed(1) + " ms)"
                            color: Session.accent
                            font.family: Session.monoFontFamily || Session.fontFamily
                            font.pixelSize: 11
                            font.weight: Font.Bold
                        }
                        Text {
                            text: "CPU " + (hudRow.cpu.percent !== null && hudRow.cpu.percent !== undefined ? Math.round(hudRow.cpu.percent) + "%" : "—")
                                + (hudRow.cpu.temperature_c ? (" " + Math.round(hudRow.cpu.temperature_c) + "°") : "")
                            color: Session.foreground
                            font.family: Session.monoFontFamily || Session.fontFamily
                            font.pixelSize: 11
                        }
                        Text {
                            text: "GPU " + (hudRow.gpu.utilization_percent !== null && hudRow.gpu.utilization_percent !== undefined ? Math.round(hudRow.gpu.utilization_percent) + "%" : "—")
                                + (hudRow.gpu.temperature_c ? (" " + Math.round(hudRow.gpu.temperature_c) + "°") : "")
                            color: Session.muted
                            font.family: Session.monoFontFamily || Session.fontFamily
                            font.pixelSize: 11
                        }
                    }
                }
            }
        }
    }
}
