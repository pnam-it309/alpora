pragma Singleton
import QtQuick
import ".."
import Quickshell
import Quickshell.Io
import Quickshell.Hyprland
import "../logic/OverviewGeometry.js" as Geometry

Singleton {
    id: root

    // Reference Counting: only track window lifecycle when UI subscribers are active.
    property int subscribers: 0
    readonly property bool active: subscribers > 0
    property var cachedGroups: []
    property var compositorWorkspaces: []
    property var compositorClients: []
    property var compositorMonitors: []
    property bool _pendingMonitorSync: false

    // Multi-Compositor Detection (HAL)
    readonly property string compositor: {
        const sig = Quickshell.env("HYPRLAND_INSTANCE_SIGNATURE");
        if (sig && sig.length) return "hyprland";
        const sway = Quickshell.env("SWAYSOCK");
        if (sway && sway.length) return "sway";
        const niri = Quickshell.env("NIRI_SOCKET");
        if (niri && niri.length) return "niri";
        const mango = Quickshell.env("MANGOHUD");
        if (mango && mango.length) return "mango";
        const desktop = (Quickshell.env("XDG_CURRENT_DESKTOP") || "").toLowerCase();
        if (desktop.includes("sway")) return "sway";
        if (desktop.includes("niri")) return "niri";
        if (desktop.includes("hyprland")) return "hyprland";
        return "generic";
    }
    readonly property bool isHyprland: compositor === "hyprland"
    readonly property int focusedWorkspaceId: {
        if (isHyprland) return Hyprland.focusedWorkspace ? Hyprland.focusedWorkspace.id : 0;
        const ws = compositorWorkspaces.find(w => w && w.active);
        return ws ? Number(ws.id || 0) : 0;
    }
    readonly property string focusedMonitorName: {
        if (isHyprland) return Hyprland.focusedMonitor ? Hyprland.focusedMonitor.name : (Quickshell.screens.length ? Quickshell.screens[0].name : "");
        const mon = compositorMonitors.find(m => m && m.focused);
        if (mon && mon.name) return String(mon.name);
        const ws = compositorWorkspaces.find(w => w && w.active && w.monitor);
        if (ws) return String(ws.monitor);
        return Quickshell.screens.length ? Quickshell.screens[0].name : "";
    }
    readonly property string focusedClientTitle: {
        if (isHyprland) return Hyprland.activeToplevel ? Hyprland.activeToplevel.title : "";
        const focused = compositorClients.find(c => c && c.focused);
        return focused ? String(focused.title || focused.class_name || "") : "";
    }

    function activeWorkspaceForScreen(screenName: string): int {
        if (isHyprland) {
            const mon = screenName ? Hyprland.monitors.values.find(m => m && m.name === screenName) : null;
            return mon && mon.activeWorkspace ? mon.activeWorkspace.id : 1;
        }
        const onScreen = screenName ? compositorWorkspaces.find(w => w && w.monitor === screenName && w.active) : null;
        if (onScreen) return Number(onScreen.id || 1);
        const anyActive = compositorWorkspaces.find(w => w && w.active);
        return anyActive ? Number(anyActive.id || 1) : 1;
    }

    function isWorkspaceOccupied(workspaceId: int): bool {
        if (isHyprland) {
            return Hyprland.workspaces.values.some(item => item.id === workspaceId && item.toplevels.values.length > 0);
        }
        return compositorClients.some(c => c && Number(c.workspace_id || 0) === workspaceId);
    }

    function focusWindowByApp(appClass: string, hyprCommand: string): void {
        if (compositor === "hyprland") {
            if (hyprCommand) Hyprland.dispatch(hyprCommand);
        } else if (compositor === "sway") {
            Quickshell.execDetached(["swaymsg", "[app_id=\"^" + appClass + "$\"] focus"]);
        } else if (compositor === "niri") {
            const group = groups.find(g => g.id === appClass || g.id === appClass + ".desktop" || root.matches(g.entry, appClass));
            if (group && group.windows.length) focus(group.windows[0]);
        }
    }

    function subscribe(): void {
        subscribers++;
        if (subscribers === 1)
            refresh();
    }

    function unsubscribe(): void {
        subscribers = Math.max(0, subscribers - 1);
    }

    function key(value: string): string {
        return (value || "").toLowerCase().replace(/\.desktop$/, "").replace(/[^a-z0-9]/g, "");
    }

    function matches(entry: var, app: string): bool {
        if (!entry || !app) return false;
        return [entry.id, entry.startupClass, entry.icon].some(value => value && key(value) === key(app));
    }

    function computeGroups(): var {
        const favorites = AppCatalog.pinnedIds.map(id => AppCatalog.entries.find(e => e.id === id)).filter(e => !!e);
        const groups = favorites.map(e => ({id: e.id, entry: e, name: e.name, pinned: true, windows: [], active: false, urgent: false, hasMinimized: false}));
        
        if (compositor === "hyprland" && Hyprland.toplevels) {
            Hyprland.toplevels.values.forEach(t => {
                const data = t.lastIpcObject;
                if (!data) return;
                const workspace = t.workspace ? {id: t.workspace.id, name: t.workspace.name || String(t.workspace.id)}
                    : {id: Number(data.workspace?.id || 0), name: String(data.workspace?.name || data.workspace?.id || "")};
                const isMinimized = workspace.name === "special:minimized";
                if (data.mapped === false || data.hidden || (workspace.name.startsWith("special:") && !isMinimized)) return;
                const app = data.class || (t.wayland ? t.wayland.appId : "") || data.initialClass || "";
                const entry = favorites.find(e => matches(e, app)) || AppCatalog.entries.find(e => matches(e, app));
                const id = entry ? entry.id : "window:" + (app || t.address);
                let group = groups.find(g => g.id === id);
                if (!group) {
                    group = {id: id, entry: entry || null, name: entry ? entry.name : app || t.title || I18n.tr("dock.app_fallback"), pinned: false, windows: [], active: false, urgent: false, hasMinimized: false};
                    groups.push(group);
                }
                group.windows.push({
                    address: "0x" + t.address.replace(/^0x/, ""),
                    title: t.title || group.name,
                    workspace: workspace,
                    minimized: isMinimized,
                    active: t.activated,
                    urgent: t.urgent,
                    order: Number(data.focusHistoryID ?? 999)
                });
                group.active = group.active || t.activated;
                group.urgent = group.urgent || t.urgent;
                group.hasMinimized = group.hasMinimized || isMinimized;
            });
        }

        groups.forEach(g => g.windows.sort((a, b) => a.order - b.order));
        return groups.filter(g => g.pinned).concat(groups.filter(g => !g.pinned).sort((a, b) => a.name.localeCompare(b.name)));
    }

    function buildGroupsFromClients(list: var): var {
        const favorites = AppCatalog.pinnedIds.map(id => AppCatalog.entries.find(e => e.id === id)).filter(e => !!e);
        const groups = favorites.map(e => ({id: e.id, entry: e, name: e.name, pinned: true, windows: [], active: false, urgent: false, hasMinimized: false}));
        (Array.isArray(list) ? list : []).forEach(w => {
            if (!w) return;
            const app = w.class_name || w.app_id || w.class || "";
            const entry = favorites.find(e => root.matches(e, app)) || AppCatalog.entries.find(e => root.matches(e, app));
            const addr = String(w.address || w.id || "");
            const id = entry ? entry.id : "window:" + (app || addr);
            let g = groups.find(item => item.id === id);
            if (!g) {
                g = {id: id, entry: entry || null, name: entry ? entry.name : app || w.title || I18n.tr("dock.app_fallback"), pinned: false, windows: [], active: false, urgent: false, hasMinimized: false};
                groups.push(g);
            }
            const focused = !!(w.focused || w.is_focused);
            const wsId = Number(w.workspace_id || (w.workspace ? w.workspace.id : 0) || 0);
            const wsObj = root.compositorWorkspaces.find(ws => ws && Number(ws.id) === wsId);
            const wsName = w.workspace && w.workspace.name ? String(w.workspace.name) : (wsObj && wsObj.name ? String(wsObj.name) : String(wsId));
            g.windows.push({
                address: addr,
                con_id: w.con_id !== undefined ? w.con_id : addr,
                niri_id: w.niri_id !== undefined ? w.niri_id : addr,
                workspace_id: wsId,
                workspace: {id: wsId, name: wsName},
                title: w.title || g.name,
                minimized: false,
                active: focused,
                urgent: !!w.urgent,
                order: 0
            });
            g.active = g.active || focused;
            g.urgent = g.urgent || !!w.urgent;
        });
        return groups.filter(g => g.pinned).concat(groups.filter(g => !g.pinned).sort((a, b) => a.name.localeCompare(b.name)));
    }

    function refreshCompositorState(includeMonitors: bool): void {
        if (isHyprland) return;
        if (!IpcClient.socketConnected) {
            if (active) {
                if (compositor === "sway" && !swayWorker.running) swayWorker.running = true;
                else if (compositor === "niri" && !niriWorker.running) niriWorker.running = true;
            }
            return;
        }
        IpcClient.request("compositor.workspaces", {}, (res, err) => {
            if (!err && Array.isArray(res)) {
                root.compositorWorkspaces = res;
                if (root.compositorClients.length > 0) root.cachedGroups = root.buildGroupsFromClients(root.compositorClients);
            }
        });
        IpcClient.request("compositor.clients", {}, (res, err) => {
            if (!err && Array.isArray(res)) {
                root.compositorClients = res;
                root.cachedGroups = root.buildGroupsFromClients(res);
            }
        });
        if (includeMonitors || compositorMonitors.length === 0) {
            IpcClient.request("compositor.monitors", {}, (res, err) => {
                if (!err && Array.isArray(res)) root.compositorMonitors = res;
            });
        }
    }

    function scheduleCompositorRefresh(includeMonitors: bool): void {
        if (isHyprland) return;
        if (includeMonitors) _pendingMonitorSync = true;
        compositorRefresh.restart();
    }

    function refresh(): void {
        if (compositor === "hyprland") {
            cachedGroups = computeGroups();
        } else if (IpcClient.socketConnected) {
            refreshCompositorState(false);
        } else if (compositor === "sway") {
            if (!swayWorker.running) swayWorker.running = true;
        } else if (compositor === "niri") {
            if (!niriWorker.running) niriWorker.running = true;
        } else {
            cachedGroups = computeGroups();
        }
    }

    readonly property var groups: active ? cachedGroups : (cachedGroups.length ? cachedGroups : computeGroups())

    function group(id: string): var {
        return groups.find(g => g.id === id) || null;
    }

    // Compositor Hardware Abstraction Layer (HAL)
    function focus(window: var): void {
        if (!window) return;
        if (compositor === "hyprland") {
            const command = Geometry.dispatch("focus", window.workspace, window.address, Hyprland.usingLua);
            if (command) Hyprland.dispatch(command);
        } else if (compositor === "sway") {
            const conId = String(window.con_id || window.address || "");
            if (conId) Quickshell.execDetached(["swaymsg", "[con_id=" + conId + "] focus"]);
        } else if (compositor === "niri") {
            const niriId = String(window.niri_id || window.address || "");
            if (niriId) Quickshell.execDetached(["niri", "msg", "action", "focus-window", "--id", niriId]);
        } else {
            Quickshell.execDetached(["wtype", "-k", "Return"]);
        }
    }

    function close(window: var): void {
        if (!window) return;
        if (compositor === "hyprland") {
            const command = Geometry.dispatch("close", window.workspace, window.address, Hyprland.usingLua);
            if (command) Hyprland.dispatch(command);
        } else if (compositor === "sway") {
            const conId = String(window.con_id || window.address || "");
            if (conId) Quickshell.execDetached(["swaymsg", "[con_id=" + conId + "] kill"]);
        } else if (compositor === "niri") {
            const niriId = String(window.niri_id || window.address || "");
            if (niriId) Quickshell.execDetached(["niri", "msg", "action", "close-window", "--id", niriId]);
        }
    }

    function focusWorkspace(workspaceId: var): void {
        const id = String(workspaceId);
        if (compositor === "hyprland") {
            Hyprland.dispatch("workspace " + id);
        } else if (compositor === "sway") {
            if (IpcClient.socketConnected) IpcClient.request("compositor.dispatch", {dispatcher: "workspace", arg: id}, null);
            else Quickshell.execDetached(["swaymsg", "workspace", id]);
        } else if (compositor === "niri") {
            if (IpcClient.socketConnected) IpcClient.request("compositor.dispatch", {dispatcher: "focus-workspace", arg: id}, null);
            else Quickshell.execDetached(["niri", "msg", "action", "focus-workspace", id]);
        }
    }

    // Throttle / debounce updates only when UI subscribers are listening
    Connections {
        target: Hyprland
        enabled: root.active && root.compositor === "hyprland"
        function onRawEvent(event): void {
            if (/^(openwindow|closewindow|movewindow|activewindow|workspace|fullscreen|changefloatingmode|urgent)/.test(event.name)) {
                lazyRefresh.restart();
            }
        }
    }

    Connections {
        target: IpcClient
        enabled: !root.isHyprland
        function onSocketConnectedChanged(): void {
            if (IpcClient.socketConnected) root.refreshCompositorState(true);
        }
        function onEventReceived(eventName: string, _eventData: var): void {
            if (eventName.indexOf("compositor.") === 0) {
                root.scheduleCompositorRefresh(/^compositor\.(sway_|OutputsChanged|OutputConfigChanged|monitor)/.test(eventName));
            }
        }
    }

    Timer {
        id: compositorRefresh
        interval: 40
        onTriggered: {
            const mons = root._pendingMonitorSync;
            root._pendingMonitorSync = false;
            root.refreshCompositorState(mons);
        }
    }

    Component.onCompleted: {
        if (!root.isHyprland && IpcClient.socketConnected) root.refreshCompositorState(true);
    }

    Timer {
        id: lazyRefresh
        interval: 40
        onTriggered: if (root.active) root.refresh()
    }

    // Sway Window Worker
    Process {
        id: swayWorker
        command: ["swaymsg", "-t", "get_tree"]
        stdout: StdioCollector {
            onStreamFinished: {
                if (!text.trim()) return;
                try {
                    const tree = JSON.parse(text);
                    const favorites = AppCatalog.pinnedIds.map(id => AppCatalog.entries.find(e => e.id === id)).filter(e => !!e);
                    const groups = favorites.map(e => ({id: e.id, entry: e, name: e.name, pinned: true, windows: [], active: false, urgent: false}));
                    
                    function walk(node, wsId) {
                        if (!node) return;
                        const nextWs = node.type === "workspace" ? Number(node.num ?? node.id ?? wsId) : wsId;
                        if (node.app_id || node.window_properties?.class) {
                            const app = node.app_id || node.window_properties?.class || "";
                            const entry = favorites.find(e => root.matches(e, app)) || AppCatalog.entries.find(e => root.matches(e, app));
                            const id = entry ? entry.id : "window:" + (app || String(node.id));
                            let g = groups.find(item => item.id === id);
                            if (!g) {
                                g = {id: id, entry: entry || null, name: entry ? entry.name : app || node.name || I18n.tr("dock.app_fallback"), pinned: false, windows: [], active: false, urgent: false};
                                groups.push(g);
                            }
                            g.windows.push({address: String(node.id), con_id: node.id, workspace_id: nextWs, workspace: {id: nextWs, name: String(nextWs)}, title: node.name || g.name, active: !!node.focused, urgent: !!node.urgent, order: 0});
                            g.active = g.active || !!node.focused;
                            g.urgent = g.urgent || !!node.urgent;
                        }
                        if (node.nodes) node.nodes.forEach(child => walk(child, nextWs));
                        if (node.floating_nodes) node.floating_nodes.forEach(child => walk(child, nextWs));
                    }
                    walk(tree, 0);
                    root.cachedGroups = groups.filter(g => g.pinned).concat(groups.filter(g => !g.pinned).sort((a, b) => a.name.localeCompare(b.name)));
                } catch (e) { console.error("Sway tree parse error:", e); }
            }
        }
    }

    // Niri Window Worker
    Process {
        id: niriWorker
        command: ["niri", "msg", "-j", "windows"]
        stdout: StdioCollector {
            onStreamFinished: {
                if (!text.trim()) return;
                try {
                    const list = JSON.parse(text);
                    const favorites = AppCatalog.pinnedIds.map(id => AppCatalog.entries.find(e => e.id === id)).filter(e => !!e);
                    const groups = favorites.map(e => ({id: e.id, entry: e, name: e.name, pinned: true, windows: [], active: false, urgent: false}));
                    (Array.isArray(list) ? list : []).forEach(w => {
                        const app = w.app_id || "";
                        const entry = favorites.find(e => root.matches(e, app)) || AppCatalog.entries.find(e => root.matches(e, app));
                        const id = entry ? entry.id : "window:" + (app || String(w.id));
                        let g = groups.find(item => item.id === id);
                        if (!g) {
                            g = {id: id, entry: entry || null, name: entry ? entry.name : app || w.title || I18n.tr("dock.app_fallback"), pinned: false, windows: [], active: false, urgent: false};
                            groups.push(g);
                        }
                        const wsId = Number(w.workspace_id || 0);
                        g.windows.push({address: String(w.id), niri_id: w.id, workspace_id: wsId, workspace: {id: wsId, name: String(wsId)}, title: w.title || g.name, active: !!w.is_focused, urgent: false, order: 0});
                        g.active = g.active || !!w.is_focused;
                    });
                    root.cachedGroups = groups.filter(g => g.pinned).concat(groups.filter(g => !g.pinned).sort((a, b) => a.name.localeCompare(b.name)));
                } catch (e) { console.error("Niri windows parse error:", e); }
            }
        }
    }
}
