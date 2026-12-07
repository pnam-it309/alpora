pragma Singleton
import QtQuick
import ".."
import Quickshell
import Quickshell.Io
import Quickshell.Hyprland

Singleton {
    id: root

    property bool opened: false
    property string screen: ""
    property string currentMode: "extend"
    property var monitors: []

    readonly property bool hasExternal: monitors.length > 1

    function open(screenName: string): void {
        screen = screenName || (Quickshell.screens.length ? Quickshell.screens[0].name : "");
        refreshMonitors();
        opened = true;
    }

    function close(): void {
        opened = false;
    }

    function toggle(screenName: string): void {
        if (opened) close();
        else open(screenName);
    }

    function refreshMonitors(): void {
        if (WindowTracker.isHyprland) {
            if (!monitorQuery.running) monitorQuery.running = true;
            return;
        }
        if (IpcClient.socketConnected) {
            IpcClient.request("compositor.monitors", {}, (res, err) => {
                if (!err && Array.isArray(res)) root.monitors = res;
            });
        } else {
            root.monitors = WindowTracker.compositorMonitors;
        }
    }

    Process {
        id: monitorQuery
        command: ["hyprctl", "-j", "monitors"]
        stdout: StdioCollector {
            onStreamFinished: {
                try {
                    root.monitors = JSON.parse(text);
                } catch (_) {
                    root.monitors = [];
                }
            }
        }
    }

    function applyMode(mode: string): void {
        currentMode = mode;
        AudioFeedback.playTock();

        if (monitors.length < 2) {
            closeTimer.restart();
            return;
        }

        const internal = monitors.find(m => /^(eDP|LVDS|DSI)/i.test(m.name)) || monitors[0];
        const external = monitors.find(m => m.name !== internal.name) || (monitors.length > 1 ? monitors[1] : null);

        if (!external) {
            closeTimer.restart();
            return;
        }

        if (WindowTracker.compositor === "sway") {
            const intW = Number(internal.width || 1920);
            if (mode === "internal") {
                IpcClient.exec(["swaymsg", "output", external.name, "disable"]);
                IpcClient.exec(["swaymsg", "output", internal.name, "enable", "pos", "0", "0"]);
            } else if (mode === "mirror") {
                IpcClient.exec(["swaymsg", "output", internal.name, "enable", "pos", "0", "0"]);
                IpcClient.exec(["swaymsg", "output", external.name, "enable", "pos", "0", "0"]);
            } else if (mode === "extend") {
                IpcClient.exec(["swaymsg", "output", internal.name, "enable", "pos", "0", "0"]);
                IpcClient.exec(["swaymsg", "output", external.name, "enable", "pos", String(intW), "0"]);
            } else if (mode === "external") {
                IpcClient.exec(["swaymsg", "output", internal.name, "disable"]);
                IpcClient.exec(["swaymsg", "output", external.name, "enable", "pos", "0", "0"]);
            }
            closeTimer.restart();
            return;
        }

        if (WindowTracker.compositor === "niri") {
            const intW = Number(internal.width || 1920);
            if (mode === "internal") {
                IpcClient.exec(["niri", "msg", "output", external.name, "off"]);
                IpcClient.exec(["niri", "msg", "output", internal.name, "on"]);
            } else if (mode === "mirror") {
                IpcClient.exec(["niri", "msg", "output", internal.name, "on"]);
                IpcClient.exec(["niri", "msg", "output", external.name, "on"]);
                IpcClient.exec(["niri", "msg", "output", external.name, "position", "set", "0", "0"]);
            } else if (mode === "extend") {
                IpcClient.exec(["niri", "msg", "output", internal.name, "on"]);
                IpcClient.exec(["niri", "msg", "output", external.name, "on"]);
                IpcClient.exec(["niri", "msg", "output", external.name, "position", "set", String(intW), "0"]);
            } else if (mode === "external") {
                IpcClient.exec(["niri", "msg", "output", internal.name, "off"]);
                IpcClient.exec(["niri", "msg", "output", external.name, "on"]);
            }
            closeTimer.restart();
            return;
        }

        if (!WindowTracker.isHyprland) {
            closeTimer.restart();
            return;
        }

        if (mode === "internal") {
            IpcClient.exec(["hyprctl", "keyword", "monitor", external.name + ",disable"]);
            IpcClient.exec(["hyprctl", "keyword", "monitor", internal.name + ",preferred,auto,1"]);
        } else if (mode === "mirror") {
            IpcClient.exec(["hyprctl", "keyword", "monitor", external.name + ",preferred,auto,1,mirror," + internal.name]);
            IpcClient.exec(["hyprctl", "keyword", "monitor", internal.name + ",preferred,auto,1"]);
        } else if (mode === "extend") {
            IpcClient.exec(["hyprctl", "keyword", "monitor", internal.name + ",preferred,0x0,1"]);
            IpcClient.exec(["hyprctl", "keyword", "monitor", external.name + ",preferred,auto,1"]);
        } else if (mode === "external") {
            IpcClient.exec(["hyprctl", "keyword", "monitor", internal.name + ",disable"]);
            IpcClient.exec(["hyprctl", "keyword", "monitor", external.name + ",preferred,0x0,1"]);
        }

        closeTimer.restart();
    }

    Timer {
        id: closeTimer
        interval: 350
        onTriggered: root.close()
    }

    Connections {
        target: Hyprland
        enabled: WindowTracker.isHyprland
        function onRawEvent(event): void {
            if (["monitoradded", "monitoraddedv2", "monitorremoved"].includes(event.name)) {
                root.refreshMonitors();
            }
        }
    }
    Connections {
        target: IpcClient
        enabled: !WindowTracker.isHyprland
        function onSocketConnectedChanged(): void {
            if (IpcClient.socketConnected) root.refreshMonitors();
        }
        function onEventReceived(eventName: string, _eventData: var): void {
            if (/^compositor\.(sway_|OutputsChanged|OutputConfigChanged|monitor)/.test(eventName)) root.refreshMonitors();
        }
    }

    Component.onCompleted: refreshMonitors()

    IpcHandler {
        target: "display-project"
        function open(): void { root.open(""); }
        function close(): void { root.close(); }
        function toggle(): void { root.toggle(""); }
        function setMode(mode: string): void { root.applyMode(mode); }
        function status(): string {
            return JSON.stringify({
                opened: root.opened,
                mode: root.currentMode,
                monitors: root.monitors.length,
                hasExternal: root.hasExternal
            });
        }
    }
}
