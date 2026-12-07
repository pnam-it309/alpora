pragma Singleton
import QtQuick
import ".."
import Quickshell
import Quickshell.Io
import Quickshell.Hyprland
import "../logic/OverviewGeometry.js" as Geometry
import "../logic/OverviewGesture.js" as Gesture

Singleton {
    id: root
    property bool opened: false
    property real progress: 0
    property bool gestureActive: false
    property string gestureId: ""
    property real gestureOrigin: 0
    property bool gestureWasOpen: false
    property real gestureDistance: 0
    property real gestureTime: 0
    property real gestureVelocity: 0
    property string screenName: ""
    property int selected: 0
    property var clients: []
    property bool dragging: false
    property bool refreshPending: false
    property string error: ""
    property string response: ""
    property string action: ""
    readonly property bool busy: writer.running || actionDelay.running
    readonly property var workspaces: {
        const actual = WindowTracker.isHyprland ? Hyprland.workspaces.values : WindowTracker.compositorWorkspaces;
        const entries = [];
        for (let id = 1; id <= 10; id++) {
            const ws = actual.find(w => w && Number(w.id) === id);
            const monName = ws && ws.monitor ? (typeof ws.monitor === "string" ? ws.monitor : (ws.monitor.name || root.screenName)) : root.screenName;
            entries.push({id: id, name: ws && ws.name ? String(ws.name) : String(id), monitor: monName});
        }
        actual.forEach(ws => {
            if (!ws) return;
            const wsId = Number(ws.id || 0);
            const wsName = String(ws.name || wsId);
            if ((wsId > 10 || wsId < 0) && !wsName.startsWith("special:")) {
                const monName = ws.monitor ? (typeof ws.monitor === "string" ? ws.monitor : (ws.monitor.name || root.screenName)) : root.screenName;
                entries.push({id: wsId, name: wsName, monitor: monName});
            }
        });
        return entries;
    }
    readonly property string wallpaper: {
        if (TimelineState.active && TimelineState.loaded) {
            const stop = TimelineState.stops[TimelineState.segment.lower];
            return stop ? stop.image : "";
        }
        const theme = ThemeState.items.find(t => t.id === ThemeState.baseId);
        return theme ? theme.image : "";
    }
    readonly property string upperWallpaper: {
        const stop = TimelineState.active && TimelineState.loaded ? TimelineState.stops[TimelineState.segment.upper] : null;
        return stop ? stop.image : "";
    }
    function toggle(screen: string): void {
        if (opened) { close(); return; }
        open(screen);
    }
    function open(screen: string): void {
        if (opened) return;
        if (busy || !Session.loaded || !Quickshell.screens.some(s => s.name === screen)) return;
        screenName = screen;
        selected = Math.max(0, workspaces.findIndex(w => w.id === Session.focusedWorkspace));
        error = "";
        BarState.dismiss();
        opened = true;
        refresh();
        animateTo(1, Motion.openMs * 1.7);
    }
    function close(): void {
        gestureActive = false; gestureId = "";
        opened = false; dragging = false; actionDelay.stop();
        animateTo(0, Motion.closeMs * 1.25);
    }
    function animateTo(value: real, duration: real): void {
        settling.stop();
        if (Motion.reduced || Math.abs(progress - value) < 0.0001) { progress = value; return; }
        settling.to = value; settling.duration = Math.max(1, Math.round(duration)); settling.start();
    }
    NumberAnimation { id: settling; target: root; property: "progress"; easing.type: Easing.OutCubic }
    function swipe(data: string): void {
        const e = Gesture.parse(data);
        if (!e) return;
        if (e.phase === "start") {
            if (busy || dragging || !Session.loaded || (e.direction < 0 && progress < 0.001 && !opened)) return;
            const screen = WindowTracker.focusedMonitorName;
            if (!Quickshell.screens.some(s => s.name === screen)) return;
            settling.stop();
            gestureOrigin = progress; gestureWasOpen = opened;
            gestureId = e.id; gestureDistance = 0; gestureTime = e.time; gestureVelocity = 0;
            screenName = screen;
            if (!opened) {
                selected = Math.max(0, workspaces.findIndex(w => w.id === Session.focusedWorkspace));
                error = ""; BarState.dismiss(); opened = true; refresh();
            }
            gestureActive = true;
        }
        if (!gestureActive || e.id !== gestureId || e.time < gestureTime) return;
        if (e.phase !== "finish") {
            const elapsed = e.time - gestureTime;
            if (elapsed > 0) {
                const next = (e.distance - gestureDistance) / 300 / elapsed;
                gestureVelocity = elapsed > 100 ? next : gestureVelocity * 0.35 + next * 0.65;
            }
            gestureDistance = e.distance; gestureTime = e.time;
            // Direct assignment: a held finger holds the reveal at exactly this point.
            progress = Gesture.progress(gestureOrigin, e.distance);
            return;
        }
        const target = Gesture.destination(progress, gestureVelocity, e.time - gestureTime, e.cancelled, gestureWasOpen);
        gestureActive = false; gestureId = ""; opened = target === 1;
        animateTo(target, Math.max(70, Math.min(240, Math.abs(target - progress) * Motion.openMs)));
    }
    function refresh(): void {
        if (!opened) return;
        if (dragging) { refreshPending = true; return; }
        refreshPending = false;
        if (!WindowTracker.isHyprland) {
            WindowTracker.refreshCompositorState(true);
            if (IpcClient.socketConnected) {
                IpcClient.request("compositor.clients", {}, (res, err) => {
                    if (!err && Array.isArray(res)) {
                        if (!root.dragging) { root.clients = res; root.error = ""; }
                        else root.refreshPending = true;
                    } else if (err) {
                        root.error = I18n.tr("overview.error_windows_list");
                    }
                });
            } else {
                root.clients = WindowTracker.compositorClients;
            }
            return;
        }
        if (reader.running) { refreshPending = true; return; }
        Hyprland.refreshMonitors();
        Hyprland.refreshWorkspaces();
        Hyprland.refreshToplevels();
        reader.running = true;
    }
    function windows(id: int): var {
        if (!WindowTracker.isHyprland) {
            return clients.filter(c => c && c.mapped !== false && !c.hidden
                && Number((c.workspace ? c.workspace.id : c.workspace_id) || 0) === id)
                .sort((a, b) => Number(!!a.floating) - Number(!!b.floating) || Number(!!b.focused) - Number(!!a.focused));
        }
        const ws = workspaces.find(w => w.id === id);
        const mon = ws ? Hyprland.monitors.values.find(m => m.name === ws.monitor) : null;
        return clients.filter(c => c.mapped && !c.hidden && c.workspace && (c.workspace.id === id || (c.pinned && mon && c.monitor === mon.id)))
            .sort((a, b) => Number(a.floating) - Number(b.floating) || b.focusHistoryID - a.focusHistoryID);
    }
    function monitor(name: string): var {
        if (!WindowTracker.isHyprland) {
            const mon = WindowTracker.compositorMonitors.find(m => m && m.name === name);
            if (mon) return {name: mon.name, width: mon.width || 1920, height: mon.height || 1080, scale: mon.scale || 1, x: mon.x || 0, y: mon.y || 0};
            const scr = Quickshell.screens.find(s => s && s.name === name);
            return scr ? {name: scr.name, width: scr.width, height: scr.height, scale: 1, x: scr.x, y: scr.y} : {};
        }
        const found = Hyprland.monitors.values.find(m => m.name === name);
        return found ? found.lastIpcObject : {};
    }
    function capture(address: string): var {
        if (!WindowTracker.isHyprland) return null;
        const found = Hyprland.toplevels.values.find(t => t.address.replace(/^0x/, "") === address.replace(/^0x/, ""));
        return found ? found.wayland : null;
    }
    function appIcon(client: var): string {
        const ident = String(client.class || client.class_name || client.appId || "").toLowerCase();
        const entry = AppCatalog.entries.find(e => e.id.replace(/\.desktop$/, "").toLowerCase() === ident
            || (e.startupClass && e.startupClass.toLowerCase() === ident));
        return entry ? AppCatalog.iconSource(entry) : Quickshell.iconPath(client.class || client.class_name || client.appId || "", "application-x-executable");
    }
    function windowLabel(count: int): string {
        const end = count % 10, tens = count % 100;
        const key = (end === 1 && tens !== 11) ? "overview.window_label_1"
            : (end >= 2 && end <= 4 && (tens < 12 || tens > 14)) ? "overview.window_label_few"
            : "overview.window_label_many";
        return I18n.trWith(key, {count: count});
    }
    function navigate(delta: int): void { selected = Math.max(0, Math.min(workspaces.length - 1, selected + delta)); }
    function run(next: string, id: int, address: string): void {
        if (busy || !opened || gestureActive) return;
        const ws = workspaces.find(w => w.id === id);
        const client = clients.find(c => c.address === address && c.mapped !== false && !c.hidden);
        if (!ws || (next !== "workspace" && !client)) return;
        if (!WindowTracker.isHyprland) {
            action = next; response = ""; error = "";
            if (next === "workspace") {
                close();
                WindowTracker.focusWorkspace(id);
            } else if (next === "focus") {
                close();
                WindowTracker.focus({address: client.address, con_id: client.address, niri_id: client.address});
            } else if (next === "move") {
                if (WindowTracker.compositor === "sway") {
                    IpcClient.exec(["swaymsg", "[con_id=" + client.address + "]", "move", "container", "to", "workspace", "number", String(id)]);
                } else if (WindowTracker.compositor === "niri") {
                    IpcClient.exec(["niri", "msg", "action", "move-window-to-workspace", "--window-id", String(client.address), String(id)]);
                }
                refreshDelay.restart();
            }
            return;
        }
        if (next === "move" && client.pinned) { error = I18n.tr("overview.unpin_first"); return; }
        const command = Geometry.dispatch(next, ws, address, Hyprland.usingLua);
        if (!command) return;
        action = next; response = ""; error = "";
        writer.command = ["hyprctl", "dispatch", command];
        if (next === "move") writer.running = true;
        else { close(); actionDelay.start(); }
    }
    // Relinquish the layer keyboard grab before focusing an application.
    Timer { id: actionDelay; interval: 30; onTriggered: writer.running = true }
    Timer { id: refreshDelay; interval: 100; onTriggered: root.refresh() }
    Connections {
        target: Hyprland
        enabled: WindowTracker.isHyprland
        function onRawEvent(event): void {
            if (event.name === "custom" && event.data.startsWith("poly-overview-swipe,")) root.swipe(event.data);
            if (root.gestureActive && event.name === "configreloaded") root.close();
            if (root.opened && /^(openwindow|closewindow|movewindow|moveworkspace|workspace|createworkspace|destroyworkspace|activewindow|focusedmon|fullscreen|changefloatingmode|pin|monitor|configreloaded)/.test(event.name)) refreshDelay.restart();
        }
    }
    Connections {
        target: IpcClient
        enabled: !WindowTracker.isHyprland
        function onEventReceived(eventName: string, _eventData: var): void {
            if (root.opened && eventName.indexOf("compositor.") === 0) refreshDelay.restart();
        }
    }
    Connections {
        target: Quickshell
        function onScreensChanged(): void {
            if (root.opened && !Quickshell.screens.some(s => s.name === root.screenName)) root.close();
        }
    }
    Connections { target: ClockState; function onPreparingForSleep(): void { root.close(); } }
    Connections { target: BarState; function onSelectionChanged(): void { if (BarState.selection.name) root.close(); } }
    Process {
        id: reader
        command: ["hyprctl", "-j", "clients"]
        stdout: StdioCollector {
            onStreamFinished: {
                try {
                    const result = JSON.parse(text);
                    if (!Array.isArray(result)) throw new Error("invalid clients");
                    if (!root.dragging) root.clients = result;
                    else root.refreshPending = true;
                } catch (_) { root.error = I18n.tr("overview.error_windows_list"); }
            }
        }
        onExited: exitCode => {
            if (exitCode !== 0) root.error = I18n.tr("overview.hyprland_no_response");
            if (root.refreshPending && !root.dragging) refreshDelay.restart();
        }
    }
    Process {
        id: writer
        stdout: StdioCollector { onStreamFinished: root.response = text.trim() }
        stderr: StdioCollector { onStreamFinished: if (text.trim()) root.error = text.trim() }
        onExited: exitCode => {
            if (exitCode !== 0 || root.response !== "ok") {
                root.error = root.error || root.response || I18n.tr("overview.error_action");
                root.opened = true;
                root.animateTo(1, Motion.openMs);
            }
            refreshDelay.restart();
        }
    }
    onDraggingChanged: if (!dragging && refreshPending) refreshDelay.restart()
    IpcHandler {
        target: "overview"
        function toggle(): void { root.toggle(WindowTracker.focusedMonitorName); }
        function open(): void { root.open(WindowTracker.focusedMonitorName); }
        function close(): void { root.close(); }
        function sources(): string {
            if (!WindowTracker.isHyprland) return JSON.stringify(root.clients.map(c => ({address: c.address, wayland: false})));
            return JSON.stringify(Hyprland.toplevels.values.map(t => ({address: t.address, wayland: !!t.wayland})));
        }
        function status(): string {
            return JSON.stringify({opened: root.opened, progress: root.progress, gestureActive: root.gestureActive, gestureId: root.gestureId,
                screen: root.screenName, selected: root.selected, dragging: root.dragging, busy: root.busy,
                workspaces: root.workspaces.map(w => ({id: w.id, name: w.name, monitor: w.monitor, windows: root.windows(w.id).length})),
                clients: root.clients.length, error: root.error});
        }
    }
}
