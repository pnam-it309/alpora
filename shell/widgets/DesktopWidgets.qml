pragma ComponentBehavior: Bound
import QtQuick
import ".."
import Quickshell
import Quickshell.Io
import Quickshell.Wayland
import Quickshell.Hyprland
import "../logic/WidgetGeometry.js" as Geometry

Scope {
    id: root
    required property var modelData
    readonly property real width: modelData ? modelData.width : 0
    readonly property real height: modelData ? modelData.height : 0
    readonly property real safeTop: Session.visual.barTop + Session.visual.barHeight + Math.max(20, Session.visual.barBottom + 12)
    readonly property var config: WidgetState.values
    readonly property string targetScreen: Quickshell.screens.find(s => s.name === config.screen)?.name || (Quickshell.screens.length ? Quickshell.screens[0].name : "")
    readonly property bool visible: !!modelData && Session.loaded && WidgetState.loaded && modelData.name === targetScreen && (config.clock.enabled || config.weather.enabled || config.music.enabled || (config.developer && config.developer.enabled) || (config.apps && config.apps.enabled) || (config.day && config.day.enabled) || (config.notifications && config.notifications.enabled) || (root.externalWidgets && root.externalWidgets.length > 0))
    property var externalWidgets: []

    function bounds(kind: string): var {
        if (kind === "apps" && RunningAppsState.expanded)
            return Geometry.boundsForSize(config[kind], width, height, safeTop, {width: 540, height: 620});
        return Geometry.bounds(kind, config[kind], width, height, safeTop);
    }
    property var clients: []
    readonly property var monitor: WindowTracker.isHyprland && modelData ? Hyprland.monitorFor(modelData) : null
    function exposed(kind: string): bool {
        if (!modelData) return false;
        // If workspace has fullscreen window or desktop overview is open, widgets are invisible
        if (monitor && monitor.activeWorkspace && monitor.activeWorkspace.hasFullscreen) return false;
        if (OverviewState.opened || Session.quickSettingsOpen) return false;
        const b = bounds(kind);
        const workspace = WindowTracker.isHyprland
            ? (monitor && monitor.activeWorkspace ? monitor.activeWorkspace.id : -1)
            : WindowTracker.activeWorkspaceForScreen(modelData ? modelData.name : "");
        return !clients.some(c => {
            if (!c || c.mapped === false || c.hidden) return false;
            const cWs = c.workspace ? c.workspace.id : (c.workspace_id || 0);
            if (!c.pinned && cWs !== workspace) return false;
            if (!c.at || !c.size) return false;
            const x = c.at[0] - root.modelData.x, y = c.at[1] - root.modelData.y;
            const overlapWidth = Math.max(0, Math.min(x + c.size[0], b.x + b.width) - Math.max(x, b.x));
            const overlapHeight = Math.max(0, Math.min(y + c.size[1], b.y + b.height) - Math.max(y, b.y));
            return overlapWidth * overlapHeight >= b.width * b.height * 0.88;
        });
    }
    function refreshClients(): void {
        if (!WindowTracker.isHyprland) {
            if (IpcClient.socketConnected) {
                IpcClient.request("compositor.clients", {}, (res, err) => {
                    if (!err && Array.isArray(res)) root.clients = res;
                });
            } else {
                root.clients = WindowTracker.compositorClients;
            }
            return;
        }
        try {
            if (Hyprland.toplevels && Hyprland.toplevels.values.length > 0) {
                root.clients = Hyprland.toplevels.values.map(t => t.lastIpcObject).filter(c => !!c && !!c.at && !!c.size);
                return;
            }
        } catch (_) {}
        if (!clientReader.running) clientReader.running = true;
    }
    function refreshExternalWidgets(): void {
        if (IpcClient.socketConnected) {
            IpcClient.request("widget.list", {}, (res, err) => {
                if (!err && Array.isArray(res)) {
                    root.externalWidgets = res.filter(w => w && w.valid && w.enabled !== false);
                }
            });
            return;
        }
        if (!externalReader.running) externalReader.running = true;
    }
    // Query only after compositor events, never on an animation-frame timer.
    Connections {
        target: Hyprland
        enabled: WindowTracker.isHyprland
        function onRawEvent(event): void {
            if (/^(openwindow|closewindow|movewindow|activewindow|workspace|focusedmon|fullscreen|changefloatingmode|pin|configreloaded)/.test(event.name)) visibilityRefresh.restart();
        }
    }
    Timer { id: visibilityRefresh; interval: 150; onTriggered: root.refreshClients() }
    Process {
        id: clientReader; command: ["hyprctl", "-j", "clients"]
        stdout: StdioCollector { onStreamFinished: { try { root.clients = JSON.parse(text); } catch (_) {} } }
    }
    Process {
        id: externalReader
        command: [Session.controller, "widget", "list", "--json"]
        stdout: StdioCollector {
            onStreamFinished: {
                try {
                    const list = JSON.parse(text);
                    root.externalWidgets = Array.isArray(list) ? list.filter(w => w.valid && w.enabled !== false) : [];
                } catch (_) {
                    root.externalWidgets = [];
                }
            }
        }
    }
    Connections {
        target: IpcClient
        function onEventReceived(eventName: string, _eventData: var): void {
            if (eventName === "widget.updated" || eventName === "widgets.updated") {
                root.refreshExternalWidgets();
            } else if (!WindowTracker.isHyprland && eventName.indexOf("compositor.") === 0) {
                visibilityRefresh.restart();
            }
        }
        function onSocketConnectedChanged(): void {
            if (IpcClient.socketConnected) {
                root.refreshExternalWidgets();
                if (!WindowTracker.isHyprland) root.refreshClients();
            }
        }
    }
    Component.onCompleted: {
        root.refreshClients();
        root.refreshExternalWidgets();
    }
    Variants {
        model: ["clock", "weather", "music", "developer", "apps", "day", "notifications"]
        // Each card has its own small surface: animating a cloud must not
        // repaint a full-screen transparent buffer and its compositor blur.
        // qmllint disable uncreatable-type
        PanelWindow {
            // qmllint enable uncreatable-type
            id: card
            required property string modelData
            readonly property var box: root.bounds(modelData)
            screen: root.modelData
            anchors { top: true; left: true }
            // Installed Wayland metadata marks Margins opaque; its runtime
            // grouped properties are required for live layer-shell positioning.
            // qmllint disable missing-property
            margins { top: Math.max(0, Math.round(card.box.y) - 8); left: Math.max(0, Math.round(card.box.x) - 8) }
            // qmllint enable missing-property
            implicitWidth: Math.ceil(box.width) + 16; implicitHeight: Math.ceil(box.height) + 16
            color: "transparent"
            visible: root.visible && root.config[modelData] && root.config[modelData].enabled
            WlrLayershell.layer: WlrLayer.Bottom
            // The shell's broad glass rule enables live compositor blur.
            // These mostly opaque animated cards use their own namespace.
            WlrLayershell.namespace: "poly-desktop-widget"
            WlrLayershell.keyboardFocus: modelData === "apps" && RunningAppsState.expanded ? WlrKeyboardFocus.OnDemand : WlrKeyboardFocus.None
            exclusionMode: ExclusionMode.Ignore; exclusiveZone: 0
            mask: Region { item: widgetLoader }
            Loader {
                id: widgetLoader
                x: Math.min(8, card.box.x); y: Math.min(8, card.box.y)
                width: card.box.width; height: card.box.height
                active: card.visible
                sourceComponent: card.modelData === "clock" ? clockComponent : card.modelData === "weather" ? weatherComponent : card.modelData === "music" ? musicComponent : card.modelData === "developer" ? developerComponent : card.modelData === "apps" ? appsComponent : card.modelData === "day" ? dayComponent : notificationsComponent
            }
            Component {
                id: clockComponent
                Item { DesktopClock { width: 460; height: 200; scale: card.box.width / width; transformOrigin: Item.TopLeft; motionActive: card.visible && root.exposed(card.modelData) } }
            }
            Component {
                id: weatherComponent
                Item { DesktopWeather { scale: card.box.width / width; transformOrigin: Item.TopLeft; motionActive: card.visible && root.exposed(card.modelData) } }
            }
            Component {
                id: musicComponent
                Item { DesktopMusic { width: 370; height: 190; scale: card.box.width / width; transformOrigin: Item.TopLeft; motionActive: card.visible && root.exposed(card.modelData) } }
            }
            Component {
                id: developerComponent
                Item { DesktopDeveloperWidget { width: 410; height: 206; scale: card.box.width / width; transformOrigin: Item.TopLeft; motionActive: card.visible && root.exposed(card.modelData); screenName: root.modelData ? root.modelData.name : "" } }
            }
            Component {
                id: appsComponent
                Item { width: RunningAppsState.expanded ? 540 : 390; height: RunningAppsState.expanded ? 620 : 360; scale: card.box.width / width; transformOrigin: Item.TopLeft; DesktopRunningApps { anchors.fill: parent; motionActive: card.visible && root.exposed(card.modelData) } }
            }
            Component {
                id: dayComponent
                Item { DesktopDayGlance { width: 380; height: 200; scale: card.box.width / width; transformOrigin: Item.TopLeft; motionActive: card.visible && root.exposed(card.modelData); screenName: root.modelData ? root.modelData.name : "" } }
            }
            Component {
                id: notificationsComponent
                Item { DesktopNotificationTicker { width: 360; height: 140; scale: card.box.width / width; transformOrigin: Item.TopLeft; motionActive: card.visible && root.exposed(card.modelData) } }
            }
        }
    }
    // Dynamic loader for external manifest-based widgets
    Instantiator {
        model: root.externalWidgets
        // qmllint disable uncreatable-type
        delegate: PanelWindow {
            // qmllint enable uncreatable-type
            id: extCard
            required property var modelData
            readonly property var widgetSetting: (root.config && root.config[modelData.id]) || modelData.defaultPosition || ({x: 50, y: 50})
            readonly property var naturalSize: ({width: (modelData && modelData.width) || 320, height: (modelData && modelData.height) || 180})
            readonly property var box: Geometry.boundsForSize(widgetSetting, root.width, root.height, root.safeTop, naturalSize)
            screen: root.modelData
            anchors { top: true; left: true }
            // qmllint disable missing-property
            margins { top: Math.max(0, Math.round(extCard.box.y) - 8); left: Math.max(0, Math.round(extCard.box.x) - 8) }
            // qmllint enable missing-property
            implicitWidth: Math.ceil(box.width) + 16
            implicitHeight: Math.ceil(box.height) + 16
            color: "transparent"
            visible: root.visible && (modelData && modelData.enabled !== false)
            WlrLayershell.layer: WlrLayer.Bottom
            WlrLayershell.namespace: "poly-desktop-widget"
            exclusionMode: ExclusionMode.Ignore
            exclusiveZone: 0
            mask: Region { item: extLoader }
            Loader {
                id: extLoader
                readonly property string entryFilePath: extCard.modelData ? (extCard.modelData.entry_path || (extCard.modelData.path ? (extCard.modelData.path + "/" + (extCard.modelData.entry || "Main.qml")) : "")) : ""
                x: Math.min(8, extCard.box.x)
                y: Math.min(8, extCard.box.y)
                width: extCard.box.width
                height: extCard.box.height
                active: extCard.visible
                source: entryFilePath ? ("file://" + encodeURI(entryFilePath).replace(/#/g, "%23").replace(/\?/g, "%3F")) : ""
                onLoaded: {
                    if (item) {
                        try {
                            if ("shellSession" in item) item.shellSession = Session;
                            if ("shellGlass" in item) item.shellGlass = Glass;
                            item.width = Qt.binding(function() { return extLoader.width; });
                            item.height = Qt.binding(function() { return extLoader.height; });
                        } catch (_) {}
                    }
                }
            }
        }
    }
    IpcHandler {
        target: "desktop-widgets-" + (root.modelData ? root.modelData.name : "disconnected")
        function status(): string { return JSON.stringify({visible: root.visible, screen: root.targetScreen, width: root.width, height: root.height, clock: root.bounds("clock"), weather: root.bounds("weather"), music: root.bounds("music"), developer: root.bounds("developer"), apps: root.bounds("apps"), exposed: {clock: root.exposed("clock"), weather: root.exposed("weather"), music: root.exposed("music"), developer: root.exposed("developer"), apps: root.exposed("apps")}, animations: !!root.config.animations && Session.visual.widgetAnimations && !Motion.reduced, externalWidgets: root.externalWidgets}); }
        function reload(): void { root.refreshExternalWidgets(); }
    }
}
