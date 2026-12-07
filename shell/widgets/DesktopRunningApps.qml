pragma ComponentBehavior: Bound
import QtQuick
import ".."
import QtQuick.Controls
import QtQuick.Layouts
import Quickshell.Io
import Quickshell.Hyprland
import "../theme" as PolyTheme

DesktopWidgetCard {
    id: root
    implicitWidth: expanded ? 540 : 390
    implicitHeight: expanded ? 620 : 360
    clip: true

    property var clients: []
    property var processes: []
    property string errorText: ""
    property string activeTab: "apps"
    property string processQuery: ""
    property string pendingProcessKey: ""
    property string forceProcessKey: ""
    property string requestedSignal: ""
    property bool terminationGraceElapsed: false
    property bool socketTerminating: false
    readonly property bool terminatorRunning: terminator.running || socketTerminating
    readonly property bool expanded: RunningAppsState.expanded
    readonly property var windows: clients.filter(client => client && client.address && client.mapped !== false
        && !client.hidden && (!WindowTracker.isHyprland || Number(client.pid) > 1)
        && (client.class || client.initialClass || client.appId || client.class_name || client.title || client.initialTitle))
    readonly property var apps: buildApps()
    readonly property var filteredProcesses: processes.filter(proc => {
        const q = processQuery.trim().toLocaleLowerCase();
        return !q || (String(proc.name || "") + " " + String(proc.command || "") + " "
            + String(proc.pid) + " " + String(proc.ppid) + " " + String(proc.appName || ""))
            .toLocaleLowerCase().includes(q);
    })

    function tr(key: string): string {
        return I18n.tr("running_apps." + key);
    }
    function appIdentity(client: var): string {
        return String(client.class || client.initialClass || client.appId || client.class_name || "application");
    }
    function isAlporaSettings(client: var): bool {
        const ids = [client.class, client.initialClass, client.appId, client.class_name]
            .map(value => String(value || "")).join(" ").toLocaleLowerCase();
        const title = String(client.title || client.initialTitle || "");
        return ids.includes("poly-shell-settings") || ids.includes("alpora-settings")
            || /^(?:Ajustes|Settings|Настройки)\s*[·—-]\s*ALPORA$/i.test(title);
    }
    function appKey(client: var): string {
        return appIdentity(client).toLocaleLowerCase().replace(/[^a-z0-9]+/g, "");
    }
    function appName(client: var): string {
        const raw = appIdentity(client);
        if (isAlporaSettings(client)) return I18n.tr("Settings");
        // Desktop IDs often look like org.mozilla.firefox; show the recognizable final segment.
        if (/^[A-Za-z0-9_.:/-]+$/.test(raw) && /[.:/_-]/.test(raw)) {
            const parts = raw.split(/[.:/_-]+/).filter(part => part.length);
            if (parts.length) {
                const last = parts[parts.length - 1];
                return last.charAt(0).toLocaleUpperCase() + last.slice(1);
            }
        }
        return raw;
    }
    function windowTitle(client: var): string {
        const title = String(client.title || client.initialTitle || "");
        if (isAlporaSettings(client)) return I18n.tr("Settings") + " · ALPORA";
        return title && title !== appIdentity(client) && title !== appName(client) ? title : tr("untitled");
    }
    function buildApps(): var {
        const groups = [];
        for (const client of windows) {
            const key = appKey(client);
            let group = groups.find(item => item.key === key);
            if (!group) {
                group = {key: key, name: appName(client), windows: []};
                groups.push(group);
            }
            group.windows.push(client);
        }
        groups.sort((a, b) => a.name.localeCompare(b.name));
        return groups;
    }
    function processKey(proc: var): string { return String(proc.pid) + ":" + String(proc.startTicks); }
    function processForApp(app: var): var {
        let proc = processes.find(p => p.appKey === app.key && p.appRoot);
        if (!proc) {
            const ids = app.windows.map(w => Number(w.pid));
            proc = processes.find(p => ids.includes(Number(p.pid)));
        }
        return proc || null;
    }
    function appForceReady(app: var): bool {
        const proc = processForApp(app);
        return !!proc && !!forceProcessKey && forceProcessKey === processKey(proc);
    }
    function appActionLabel(app: var): string {
        const proc = processForApp(app);
        if (!proc) return tr("endApp");
        const key = processKey(proc);
        return pendingProcessKey === key ? "…" : (forceProcessKey === key ? tr("forceKill") : tr("endApp"));
    }
    function compactActionLabel(app: var): string { return tr("closeWindow"); }
    function compactActionText(app: var): string { return "×"; }
    function compactActionEnabled(app: var): bool {
        if (!app || !app.windows || app.windows.length === 0) return false;
        // The preview represents the first window title, so its close action targets
        // that window only. Other windows of the same application remain open.
        const address = String(app.windows[0].address || "");
        return WindowTracker.isHyprland ? /^0x[0-9a-fA-F]+$/.test(address) : address.length > 0;
    }
    function compactAppAction(app: var): void {
        if (!app || !app.windows || app.windows.length === 0) return;
        const client = app.windows[0];
        // Normal close request: let the app save state or ask about unsaved changes.
        closeWindow(String(client.address || ""));
    }
    function processRoleLabel(proc: var): string {
        const roles = {main:"mainProcess", window:"ownsWindow", child:"childProcess", renderer:"renderer",
            gpu:"gpuProcess", utility:"utilityProcess", zygote:"zygoteProcess", content:"contentProcess", background:"backgroundProcess"};
        return tr(roles[proc.role] || "backgroundProcess");
    }
    function associationLabel(proc: var): string {
        if (!proc.appName) return tr("background");
        let mapping = proc.associationMethod === "name-match" ? tr("matchedName")
            : proc.associationMethod === "window-pid" ? tr("mappedWindow") : tr("mappedTree");
        return tr("associated") + ": " + proc.appName + " · " + processRoleLabel(proc) + " · " + mapping;
    }
    function countLabel(): string {
        const appCount = apps.length;
        const windowCount = windows.length;
        const lang = I18n.locale || I18n.language || "en";
        if (lang === "vi") return appCount + " ứng dụng · " + windowCount + " cửa sổ";
        if (lang === "es") return appCount + (appCount === 1 ? " aplicación" : " aplicaciones") + " · " + windowCount + (windowCount === 1 ? " ventana" : " ventanas");
        if (lang === "ru") return appCount + " прил. · " + windowCount + " " + (windowCount % 10 === 1 && windowCount % 100 !== 11 ? "окно" : windowCount % 10 >= 2 && windowCount % 10 <= 4 && (windowCount % 100 < 12 || windowCount % 100 > 14) ? "окна" : "окон");
        return appCount + (appCount === 1 ? " app" : " apps") + " · " + windowCount + (windowCount === 1 ? " window" : " windows");
    }
    function refresh(): void {
        if (!WindowTracker.isHyprland) {
            if (IpcClient.socketConnected) {
                IpcClient.request("compositor.clients", {}, (res, err) => {
                    if (!err && Array.isArray(res)) root.clients = res;
                    root.refreshProcesses();
                });
            } else {
                root.clients = WindowTracker.compositorClients;
                root.refreshProcesses();
            }
            return;
        }
        if (Hyprland.toplevels && Hyprland.toplevels.values && Hyprland.toplevels.values.length > 0) {
            root.clients = Hyprland.toplevels.values.map(t => t.lastIpcObject).filter(c => !!c);
            root.errorText = "";
            root.refreshProcesses();
            return;
        }
        if (!clientReader.running) clientReader.running = true;
    }
    function applySnapshot(data: var): void {
        root.processes = (data && data.processes) ? data.processes : [];
        root.errorText = "";
        if (root.pendingProcessKey) {
            const stillPresent = root.processes.some(p => root.processKey(p) === root.pendingProcessKey);
            if (!stillPresent) {
                root.pendingProcessKey = ""; root.forceProcessKey = "";
                root.terminationGraceElapsed = false; terminationGrace.stop();
            } else if (root.terminationGraceElapsed && !root.terminatorRunning) {
                root.forceProcessKey = root.pendingProcessKey; root.pendingProcessKey = "";
                root.terminationGraceElapsed = false; terminationGrace.stop();
            }
        }
    }
    function handleSignalResult(failed: bool): void {
        if (failed) {
            root.pendingProcessKey = ""; root.forceProcessKey = "";
            terminationGrace.stop(); root.errorText = root.tr("endError"); root.refreshDelay.restart();
        } else if (root.requestedSignal === "TERM") {
            root.terminationGraceElapsed = false;
            terminationGrace.restart();
            root.refreshDelay.restart();
        } else {
            root.pendingProcessKey = ""; root.forceProcessKey = "";
            terminationGrace.stop(); root.refreshDelay.restart();
        }
    }
    function refreshProcesses(): void {
        const refs = windows.map(w => ({pid: Number(w.pid), appClass: appIdentity(w), appName: appName(w)}));
        if (IpcClient.socketConnected) {
            IpcClient.request("apps.snapshot", { windows: refs }, (res, err) => {
                if (err || !res) { root.errorText = root.tr("readError"); return; }
                root.applySnapshot(res);
            });
            return;
        }
        if (processReader.running) return;
        processReader.command = [Session.controller, "running-apps", "snapshot", JSON.stringify(refs)];
        processReader.running = true;
    }
    function closeWindow(address: string): void {
        const addr = String(address || "");
        if (!addr) return;
        if (!WindowTracker.isHyprland) {
            errorText = "";
            WindowTracker.close({address: addr, con_id: addr, niri_id: addr});
            refreshDelay.restart();
            return;
        }
        if (!/^0x[0-9a-fA-F]+$/.test(addr)) return;
        errorText = "";
        Hyprland.dispatch(Hyprland.usingLua
            ? 'hl.dsp.window.close({window="address:' + addr + '"})'
            : 'closewindow address:' + addr);
        refreshDelay.restart();
    }
    function requestSignal(proc: var, force: bool): void {
        if (!proc || !proc.canSignal || root.terminatorRunning) return;
        const key = processKey(proc);
        if (force && key !== forceProcessKey) return;
        pendingProcessKey = key;
        forceProcessKey = "";
        terminationGraceElapsed = false;
        errorText = "";
        requestedSignal = force ? "KILL" : "TERM";
        if (IpcClient.socketConnected) {
            socketTerminating = true;
            IpcClient.request("apps.signal", { pid: proc.pid, start_ticks: proc.startTicks, sig: requestedSignal }, (res, err) => {
                socketTerminating = false;
                root.handleSignalResult(!!err);
            });
            return;
        }
        terminator.command = [Session.controller, "running-apps",
            "signal", String(proc.pid), String(proc.startTicks), requestedSignal];
        terminator.running = true;
    }
    function toggleExpanded(): void {
        RunningAppsState.expanded = !RunningAppsState.expanded;
        if (RunningAppsState.expanded) refresh();
    }

    Connections {
        target: Hyprland
        enabled: WindowTracker.isHyprland
        function onRawEvent(event): void {
            if (/^(openwindow|closewindow|movewindow|activewindow|workspace|focusedmon|windowtitle|windowtitlev2|configreloaded)/.test(event.name))
                refreshDebounce.restart();
        }
    }
    Connections {
        target: IpcClient
        function onSocketConnectedChanged(): void {
            if (!WindowTracker.isHyprland && IpcClient.socketConnected) root.refresh();
        }
        function onEventReceived(eventName, eventData): void {
            if (/^(openwindow|closewindow|movewindow|activewindow|workspace|focusedmon|windowtitle|windowtitlev2|configreloaded|compositor)/.test(eventName))
                refreshDebounce.restart();
        }
    }
    Timer { id: refreshDebounce; interval: 180; onTriggered: root.refresh() }
    Timer { id: refreshDelay; interval: 240; onTriggered: { root.refresh(); root.refreshProcesses(); } }
    Timer { id: processRefresh; interval: 2500; repeat: true; running: root.expanded; onTriggered: { root.refresh(); root.refreshProcesses(); } }
    Timer { id: terminationGrace; interval: 1400; onTriggered: { root.terminationGraceElapsed = true; root.refreshProcesses(); } }

    Process {
        id: clientReader
        command: ["hyprctl", "-j", "clients"]
        stdout: StdioCollector {
            onStreamFinished: {
                try {
                    const next = JSON.parse(text);
                    if (!Array.isArray(next)) throw new Error("Unexpected clients response");
                    root.clients = next;
                    root.errorText = "";
                    root.refreshProcesses();
                } catch (_) { root.errorText = root.tr("readError"); }
            }
        }
        stderr: StdioCollector { onStreamFinished: if (text.trim()) root.errorText = text.trim() }
        onExited: (exitCode, exitStatus) => {
            if ((exitCode !== 0 || exitStatus !== 0) && !root.errorText) root.errorText = root.tr("readError");
        }
    }
    Process {
        id: processReader
        command: []
        stdout: StdioCollector {
            onStreamFinished: {
                try {
                    const data = JSON.parse(text);
                    if (!data.ok) throw new Error(data.error || "snapshot failed");
                    root.applySnapshot(data);
                } catch (_) { root.errorText = root.tr("readError"); }
            }
        }
        stderr: StdioCollector { onStreamFinished: if (text.trim()) root.errorText = text.trim() }
    }
    Process {
        id: terminator
        command: []
        stderr: StdioCollector { onStreamFinished: if (text.trim()) root.errorText = text.trim() }
        onExited: (exitCode, exitStatus) => root.handleSignalResult(exitCode !== 0 || exitStatus !== 0)
    }
    Component.onCompleted: refreshDebounce.start()

    ColumnLayout {
        anchors.fill: parent; anchors.margins: 13; spacing: 8
        RowLayout {
            Layout.fillWidth: true; spacing: 8
            Rectangle {
                Layout.preferredWidth: 32; Layout.preferredHeight: 32; radius: 9; color: Glass.tint(Session.accent, 0.16)
                Icon { anchors.centerIn: parent; name: "monitor"; width: 19; height: 19 }
            }
            ColumnLayout {
                Layout.fillWidth: true; spacing: 1
                Text { text: root.tr("title"); color: Session.foreground; font.family: Session.fontFamily; font.pixelSize: 13; font.weight: Font.DemiBold; elide: Text.ElideRight }
                Text { text: root.countLabel(); color: Session.muted; font.family: Session.fontFamily; font.pixelSize: 10; elide: Text.ElideRight }
            }
            ToolButton { text: clientReader.running || processReader.running ? "…" : "↻"; Accessible.name: root.tr("refresh"); onClicked: { root.refresh(); root.refreshProcesses(); } }
            ToolButton { text: root.expanded ? "▴" : "↗"; Accessible.name: root.expanded ? root.tr("collapse") : root.tr("details"); onClicked: root.toggleExpanded() }
        }
        Rectangle { Layout.fillWidth: true; Layout.preferredHeight: 1; color: Session.accent; opacity: 0.18 }
        Text {
            visible: !!root.errorText; Layout.fillWidth: true; text: root.errorText
            color: PolyTheme.Theme.color("#e8a2a2"); font.family: Session.fontFamily; font.pixelSize: 10; wrapMode: Text.Wrap
        }

        // Compact preview: only applications that currently own at least one open window.
        ColumnLayout {
            visible: !root.expanded
            Layout.fillWidth: true; Layout.fillHeight: true; spacing: 6
            Text { visible: !root.apps.length && !root.errorText; Layout.fillWidth: true; Layout.fillHeight: true; text: root.tr("noWindows"); color: Session.muted; font.family: Session.fontFamily; font.pixelSize: 12; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter; wrapMode: Text.Wrap }
            Repeater {
                model: root.apps.slice(0, 4)
                delegate: Rectangle {
                    id: compactAppRow
                    required property var modelData
                    Layout.fillWidth: true; Layout.preferredHeight: 49; radius: 8
                    color: Glass.tint(Session.surface, 0.68); border.width: 1; border.color: Glass.tint(Session.accent, 0.12)
                    RowLayout {
                        anchors.fill: parent; anchors.margins: 8; spacing: 8
                        Icon { name: "app-window"; Layout.preferredWidth: 17; Layout.preferredHeight: 17 }
                        ColumnLayout {
                            Layout.fillWidth: true; spacing: 1
                            Text { text: compactAppRow.modelData.name; color: Session.foreground; font.family: Session.fontFamily; font.pixelSize: 11; font.weight: Font.DemiBold; elide: Text.ElideRight; Layout.fillWidth: true }
                            Text { text: root.windowTitle(compactAppRow.modelData.windows[0]); color: Session.muted; font.family: Session.fontFamily; font.pixelSize: 10; elide: Text.ElideRight; Layout.fillWidth: true }
                        }
                        Text { text: String(compactAppRow.modelData.windows.length) + "×"; color: Session.muted; font.family: Session.fontFamily; font.pixelSize: 10 }
                        ToolButton {
                            Layout.preferredWidth: 28; Layout.preferredHeight: 28
                            text: root.compactActionText(compactAppRow.modelData)
                            Accessible.name: root.compactActionLabel(compactAppRow.modelData)
                            ToolTip.visible: hovered; ToolTip.text: root.compactActionLabel(compactAppRow.modelData)
                            enabled: root.compactActionEnabled(compactAppRow.modelData)
                            onClicked: root.compactAppAction(compactAppRow.modelData)
                        }
                    }
                }
            }
            Text { visible: root.apps.length > 4; text: "+ " + (root.apps.length - 4) + " " + root.tr("more"); color: Session.muted; font.family: Session.fontFamily; font.pixelSize: 10 }
            Text { Layout.fillWidth: true; text: root.tr("detailsHint"); color: Session.muted; font.family: Session.fontFamily; font.pixelSize: 10; wrapMode: Text.Wrap }
        }

        // Expanded details view: separate application/window and process-tree views.
        ColumnLayout {
            visible: root.expanded
            Layout.fillWidth: true; Layout.fillHeight: true; spacing: 7
            RowLayout {
                Layout.fillWidth: true; spacing: 6
                Button { Layout.fillWidth: true; text: root.tr("apps"); highlighted: root.activeTab === "apps"; onClicked: root.activeTab = "apps" }
                Button { Layout.fillWidth: true; text: root.tr("processes"); highlighted: root.activeTab === "processes"; onClicked: { root.activeTab = "processes"; root.refreshProcesses(); } }
            }
            ColumnLayout {
                visible: root.activeTab === "apps"
                Layout.fillWidth: true; Layout.fillHeight: true; spacing: 5
                Text { visible: !root.apps.length; Layout.fillWidth: true; text: root.tr("noApps"); color: Session.muted; font.family: Session.fontFamily; font.pixelSize: 11; wrapMode: Text.Wrap }
                ListView {
                    id: appList
                    visible: root.apps.length > 0
                    Layout.fillWidth: true; Layout.fillHeight: true; clip: true; spacing: 7
                    model: root.apps
                    ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
                    delegate: Rectangle {
                        id: appRow
                        required property var modelData
                        width: appList.width
                        height: appBody.implicitHeight + 16
                        radius: 9; color: Glass.tint(Session.surface, 0.68)
                        border.width: 1; border.color: Glass.tint(Session.accent, 0.15)
                        ColumnLayout {
                            id: appBody
                            anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
                            anchors.margins: 8; spacing: 5
                            RowLayout {
                                Layout.fillWidth: true; spacing: 5
                                Text { Layout.fillWidth: true; text: appRow.modelData.name; color: Session.foreground; font.family: Session.fontFamily; font.pixelSize: 12; font.weight: Font.DemiBold; elide: Text.ElideRight }
                                Text { text: appRow.modelData.windows.length + " " + root.tr("windows"); color: Session.muted; font.family: Session.fontFamily; font.pixelSize: 9 }
                            }
                            Repeater {
                                model: appRow.modelData.windows
                                delegate: RowLayout {
                                    required property var modelData
                                    Layout.fillWidth: true; spacing: 5
                                    Text { Layout.fillWidth: true; text: root.windowTitle(modelData); color: Session.muted; font.family: Session.fontFamily; font.pixelSize: 10; elide: Text.ElideRight }
                                    Button { text: root.tr("closeWindow"); onClicked: root.closeWindow(modelData.address) }
                                }
                            }
                            RowLayout {
                                Layout.fillWidth: true; spacing: 5
                                Text {
                                    Layout.fillWidth: true
                                    text: { const proc = root.processForApp(appRow.modelData); return proc ? root.tr("pid") + " " + proc.pid + " · " + root.processRoleLabel(proc) : root.tr("mappedWindow"); }
                                    color: Session.muted; font.family: Session.fontFamily; font.pixelSize: 9; wrapMode: Text.Wrap
                                }
                                Button {
                                    text: root.appActionLabel(appRow.modelData)
                                    enabled: !!root.processForApp(appRow.modelData) && root.processForApp(appRow.modelData).canSignal
                                        && !root.terminatorRunning && root.pendingProcessKey !== root.processKey(root.processForApp(appRow.modelData))
                                    visible: !!root.processForApp(appRow.modelData)
                                    onClicked: {
                                        const proc = root.processForApp(appRow.modelData);
                                        if (proc) root.requestSignal(proc, root.appForceReady(appRow.modelData));
                                    }
                                }
                            }
                        }
                    }
                }
                Text { Layout.fillWidth: true; text: root.tr("mappingHint"); color: Session.muted; font.family: Session.fontFamily; font.pixelSize: 9; wrapMode: Text.Wrap }
            }
            ColumnLayout {
                visible: root.activeTab === "processes"
                Layout.fillWidth: true; Layout.fillHeight: true; spacing: 6
                TextField {
                    Layout.fillWidth: true
                    placeholderText: root.tr("filterProcesses")
                    Accessible.name: root.tr("filterProcesses")
                    text: root.processQuery
                    onTextEdited: root.processQuery = text
                }
                Text { visible: !root.filteredProcesses.length; Layout.fillWidth: true; text: root.tr("noProcesses"); color: Session.muted; font.family: Session.fontFamily; font.pixelSize: 11 }
                ListView {
                    id: processList
                    visible: root.filteredProcesses.length > 0
                    Layout.fillWidth: true; Layout.fillHeight: true; clip: true; spacing: 6
                    model: root.filteredProcesses
                    ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
                    delegate: DesktopProcessRow {
                        widgetRoot: root
                        listWidth: processList.width
                    }
                }
            }
        }
    }
}
