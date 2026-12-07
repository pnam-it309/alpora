//@ pragma AppId poly-shell-task-manager
//@ pragma Env QSG_RENDER_LOOP=threaded
//@ pragma Env QSG_USE_SIMPLE_ANIMATION_DRIVER=1
//@ pragma UseQApplication
pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import Quickshell
import Quickshell.Io
import Quickshell.Hyprland

ShellRoot {
    id: root
    property string activeTab: "processes"
    property string searchText: ""
    property int selectedPid: -1
    property string selectedProcessName: ""
    property string selectedServiceName: ""
    property var processesData: []
    property var performanceData: ({})
    property var startupData: []
    property var usersData: []
    property var detailsData: []
    property var servicesData: []
    property var cpuHistory: []
    property var memHistory: []
    property bool refreshing: false
    property string statusMessage: ""

    function show(): void {
        taskWindow.visible = true;
        taskWindow.minimized = false;
        if (Quickshell.env("HYPRLAND_INSTANCE_SIGNATURE")) {
            Hyprland.dispatch(Hyprland.usingLua ? 'hl.dsp.focus({ window = "class:^poly-shell-task-manager$" })' : 'focuswindow class:^poly-shell-task-manager$');
        } else if (Quickshell.env("SWAYSOCK")) {
            Quickshell.execDetached(["swaymsg", '[app_id="^poly-shell-task-manager$"] focus']);
        }
        fetchCurrentTab();
    }

    IpcHandler {
        target: "task-manager-app"
        function raiseWindow(): void { root.show(); }
        function selectTab(tab: string): void { root.activeTab = tab; root.fetchCurrentTab(); }
    }

    function applyTabData(tabName: string, parsed: var): void {
        if (tabName === "processes") root.processesData = parsed;
        else if (tabName === "performance") {
            root.performanceData = parsed;
            const cpuVal = parsed.cpu_percent ?? (parsed.cpu && parsed.cpu.percent) ?? 0;
            const memVal = parsed.memory_percent ?? (parsed.memory && parsed.memory.percent) ?? 0;
            const nextCpu = root.cpuHistory.slice(-29);
            nextCpu.push(cpuVal);
            root.cpuHistory = nextCpu;
            const nextMem = root.memHistory.slice(-29);
            nextMem.push(memVal);
            root.memHistory = nextMem;
        }
        else if (tabName === "startup") root.startupData = parsed;
        else if (tabName === "users") root.usersData = parsed;
        else if (tabName === "details") root.detailsData = parsed;
        else if (tabName === "services") root.servicesData = parsed;
    }

    function fetchCurrentTab(): void {
        if (root.refreshing) return;
        root.refreshing = true;
        const tabSnapshot = root.activeTab;
        if (IpcClient.socketConnected) {
            IpcClient.request("tasks.tab", { tab: tabSnapshot }, (res, err) => {
                root.refreshing = false;
                if (!err && res !== null && res !== undefined) {
                    root.applyTabData(tabSnapshot, res);
                }
            });
            return;
        }
        dataFetcher.command = [Session.controller, "tasks", "--tab", tabSnapshot];
        dataFetcher.running = true;
    }

    Process {
        id: dataFetcher
        stdout: StdioCollector {
            onStreamFinished: {
                try {
                    const parsed = JSON.parse(text);
                    root.applyTabData(root.activeTab, parsed);
                } catch (_) {}
                root.refreshing = false;
            }
        }
        onExited: root.refreshing = false
    }

    Process {
        id: actionRunner
        onExited: exitCode => {
            root.fetchCurrentTab();
            if (exitCode === 0) root.statusMessage = I18n.tr("common.done");
            else root.statusMessage = I18n.tr("tasks.action_failed");
        }
    }

    function endSelectedProcess(): void {
        if (root.selectedPid <= 1) return;
        if (IpcClient.socketConnected) {
            IpcClient.request("tasks.kill", { pid: root.selectedPid }, (_res, err) => {
                root.fetchCurrentTab();
                root.statusMessage = err ? I18n.tr("tasks.action_failed") : I18n.tr("common.done");
            });
            return;
        }
        actionRunner.command = [Session.controller, "tasks", "--kill", String(root.selectedPid)];
        actionRunner.running = true;
    }

    function toggleStartup(itemFile: string, enabled: bool): void {
        if (IpcClient.socketConnected) {
            IpcClient.request("tasks.startup_toggle", { file: itemFile, enabled: enabled }, (_res, err) => {
                root.fetchCurrentTab();
                root.statusMessage = err ? I18n.tr("tasks.action_failed") : I18n.tr("common.done");
            });
            return;
        }
        actionRunner.command = [Session.controller, "tasks", "--startup-toggle", itemFile, enabled ? "on" : "off"];
        actionRunner.running = true;
    }

    function serviceAction(unit: string, act: string): void {
        if (IpcClient.socketConnected) {
            IpcClient.request("tasks.service", { unit: unit, action: act }, (_res, err) => {
                root.fetchCurrentTab();
                root.statusMessage = err ? I18n.tr("tasks.action_failed") : I18n.tr("common.done");
            });
            return;
        }
        actionRunner.command = [Session.controller, "tasks", "--service", unit, act];
        actionRunner.running = true;
    }

    Timer {
        id: autoRefreshTimer
        interval: 2000
        repeat: true
        running: taskWindow.visible && !taskWindow.minimized
        onTriggered: root.fetchCurrentTab()
    }

    Component.onCompleted: fetchCurrentTab()

    // qmllint disable uncreatable-type
    FloatingWindow {
        // qmllint enable uncreatable-type
        id: taskWindow
        title: "ALPORA Task Manager"
        implicitWidth: 1040; implicitHeight: 700
        minimumSize: Qt.size(880, 560)
        color: "transparent"; visible: true

        Rectangle {
            anchors.fill: parent; radius: Session.visual.barRadius || 14
            gradient: Gradient {
                GradientStop { position: 0; color: Session.surface }
                GradientStop { position: 1; color: Session.background }
            }
            border.width: 1; border.color: Glass.tint(Session.accent, 0.28)
            clip: true

            ColumnLayout {
                anchors.fill: parent; spacing: 0

                // 1. Window Header & Tabs
                Rectangle {
                    Layout.fillWidth: true; Layout.preferredHeight: 52
                    color: Glass.tint(Session.background, 0.6)
                    border.width: 0; border.color: "transparent"

                    RowLayout {
                        anchors.fill: parent; anchors.leftMargin: 16; anchors.rightMargin: 16; spacing: 14

                        MouseArea {
                            Layout.preferredWidth: 130; Layout.fillHeight: true
                            onPressed: taskWindow.startSystemMove()
                            Row {
                                anchors.verticalCenter: parent.verticalCenter; spacing: 10
                                GemMark { width: 22; height: 26; anchors.verticalCenter: parent.verticalCenter }
                                Text {
                                    text: I18n.tr("tasks.title")
                                    color: Session.foreground; font.family: Session.fontFamily
                                    font.pixelSize: 14; font.weight: Font.DemiBold
                                    anchors.verticalCenter: parent.verticalCenter
                                }
                            }
                        }

                        // Navigation Tabs
                        Row {
                            Layout.fillWidth: true; spacing: 4
                            Repeater {
                                model: [
                                    {key: "processes", label: I18n.tr("tasks.tab_processes")},
                                    {key: "performance", label: I18n.tr("tasks.tab_performance")},
                                    {key: "startup", label: I18n.tr("tasks.tab_startup")},
                                    {key: "users", label: I18n.tr("tasks.tab_users")},
                                    {key: "details", label: I18n.tr("tasks.tab_details")},
                                    {key: "services", label: I18n.tr("tasks.tab_services")}
                                ]
                                delegate: Rectangle {
                                    id: tabItem
                                    required property var modelData
                                    width: tabText.implicitWidth + 24; height: 34
                                    radius: 7
                                    color: root.activeTab === tabItem.modelData.key ? Glass.tint(Session.accent, 0.20) : tabMouse.containsMouse ? Glass.tint(Session.accent, 0.08) : "transparent"
                                    border.width: root.activeTab === tabItem.modelData.key ? 1 : 0
                                    border.color: Glass.tint(Session.accent, 0.4)

                                    Text {
                                        id: tabText
                                        anchors.centerIn: parent
                                        text: tabItem.modelData.label
                                        color: root.activeTab === tabItem.modelData.key ? Session.accent : Session.muted
                                        font.family: Session.fontFamily; font.pixelSize: 12; font.weight: root.activeTab === tabItem.modelData.key ? Font.Medium : Font.Normal
                                    }
                                    MouseArea {
                                        id: tabMouse
                                        anchors.fill: parent; hoverEnabled: true
                                        onClicked: { root.activeTab = tabItem.modelData.key; root.fetchCurrentTab(); }
                                    }
                                }
                            }
                        }

                        // Search box
                        Rectangle {
                            Layout.preferredWidth: 180; Layout.preferredHeight: 30
                            radius: 6; color: Glass.tint(Session.surface, 0.6)
                            border.width: 1; border.color: searchInput.activeFocus ? Session.accent : Glass.tint(Session.muted, 0.3)

                            RowLayout {
                                anchors.fill: parent; anchors.margins: 4; spacing: 6
                                Icon { name: "search"; Layout.preferredWidth: 14; Layout.preferredHeight: 14; color: Session.muted }
                                TextInput {
                                    id: searchInput
                                    Layout.fillWidth: true
                                    text: root.searchText
                                    color: Session.foreground; font.family: Session.fontFamily; font.pixelSize: 11
                                    clip: true
                                    onTextChanged: root.searchText = text
                                    Text {
                                        visible: !searchInput.text && !searchInput.activeFocus
                                        text: I18n.tr("tasks.filter_placeholder")
                                        color: Session.muted; font.family: Session.fontFamily; font.pixelSize: 11
                                    }
                                }
                            }
                        }
                    }
                }

                Rectangle { Layout.fillWidth: true; Layout.preferredHeight: 1; color: Glass.tint(Session.accent, 0.18) }

                // 2. Tab Content Views
                StackLayout {
                    Layout.fillWidth: true; Layout.fillHeight: true
                    currentIndex: root.activeTab === "processes" ? 0
                                : root.activeTab === "performance" ? 1
                                : root.activeTab === "startup" ? 2
                                : root.activeTab === "users" ? 3
                                : root.activeTab === "details" ? 4 : 5

                    TaskProcessesTab {
                        processesData: root.processesData
                        searchText: root.searchText
                        selectedPid: root.selectedPid
                        onSelected: (pid, name) => { root.selectedPid = pid; root.selectedProcessName = name; }
                    }

                    // TAB 2: Performance
                    TaskPerformanceTab {
                        performanceData: root.performanceData
                        cpuHistory: root.cpuHistory
                    }

                    // TAB 3: Startup
                    Item {
                        ColumnLayout {
                            anchors.fill: parent; anchors.margins: 14; spacing: 10
                            Text { text: I18n.tr("tasks.startup_apps_title"); color: Session.foreground; font.pixelSize: 13; font.weight: Font.DemiBold }
                            ListView {
                                id: startupList
                                Layout.fillWidth: true; Layout.fillHeight: true; clip: true; spacing: 6
                                model: root.startupData
                                delegate: Rectangle {
                                    id: startupRow
                                    required property var modelData
                                    width: startupList.width; height: 46; radius: 6
                                    color: Glass.tint(Session.surface, 0.6)
                                    RowLayout {
                                        anchors.fill: parent; anchors.leftMargin: 14; anchors.rightMargin: 14; spacing: 12
                                        Column {
                                            Layout.fillWidth: true
                                            Text { text: startupRow.modelData.name || ""; color: Session.foreground; font.pixelSize: 12; font.weight: Font.Medium }
                                            Text { text: startupRow.modelData.comment || startupRow.modelData.command || startupRow.modelData.path || ""; color: Session.muted; font.pixelSize: 10; elide: Text.ElideRight; width: parent.width }
                                        }
                                        Button {
                                            text: startupRow.modelData.enabled ? I18n.tr("common.disable") : I18n.tr("common.enable")
                                            onClicked: root.toggleStartup(startupRow.modelData.file || startupRow.modelData.path, !startupRow.modelData.enabled)
                                        }
                                    }
                                }
                            }
                        }
                    }

                    // TAB 4: Users
                    Item {
                        ColumnLayout {
                            anchors.fill: parent; anchors.margins: 16; spacing: 12
                            Text { text: I18n.tr("tasks.users_title"); color: Session.foreground; font.pixelSize: 14; font.weight: Font.DemiBold }
                            ListView {
                                id: usersList
                                Layout.fillWidth: true; Layout.fillHeight: true; clip: true; spacing: 8
                                model: root.usersData
                                delegate: Rectangle {
                                    id: userRow
                                    required property var modelData
                                    width: usersList.width; height: 60; radius: 8
                                    color: Glass.tint(Session.surface, 0.6)
                                    RowLayout {
                                        anchors.fill: parent; anchors.margins: 14; spacing: 14
                                        Rectangle { Layout.preferredWidth: 32; Layout.preferredHeight: 32; radius: 16; color: Glass.tint(Session.accent, 0.2) }
                                        Column {
                                            Layout.fillWidth: true
                                            Text { text: userRow.modelData.user || ""; color: Session.foreground; font.pixelSize: 13; font.weight: Font.DemiBold }
                                            Text {
                                                text: "#" + (userRow.modelData.session_id || "1")
                                                    + (userRow.modelData.seat ? (" · " + userRow.modelData.seat) : "")
                                                    + (userRow.modelData.tty ? (" · " + userRow.modelData.tty) : "")
                                                color: Session.muted; font.pixelSize: 11
                                            }
                                        }
                                        Text { text: "UID " + (userRow.modelData.uid ?? ""); color: Session.accent; font.pixelSize: 13; font.weight: Font.Medium }
                                    }
                                }
                            }
                        }
                    }

                    // TAB 5: Details
                    Item {
                        ColumnLayout {
                            anchors.fill: parent; anchors.margins: 14; spacing: 10
                            ListView {
                                id: detailsList
                                Layout.fillWidth: true; Layout.fillHeight: true; clip: true; spacing: 3
                                model: root.detailsData.filter(d => !root.searchText || (d.name || "").toLowerCase().includes(root.searchText.toLowerCase()))
                                delegate: Rectangle {
                                    id: detailsRow
                                    required property var modelData
                                    width: detailsList.width; height: 32; radius: 4
                                    color: root.selectedPid === detailsRow.modelData.pid ? Glass.tint(Session.accent, 0.22) : dMouse.containsMouse ? Glass.tint(Session.surface, 0.5) : "transparent"
                                    RowLayout {
                                        anchors.fill: parent; anchors.leftMargin: 10; anchors.rightMargin: 10
                                        Text { Layout.preferredWidth: 60; text: String(detailsRow.modelData.pid); color: Session.muted; font.pixelSize: 11 }
                                        Text { Layout.fillWidth: true; text: detailsRow.modelData.name || ""; color: Session.foreground; font.pixelSize: 11 }
                                        Text { Layout.preferredWidth: 80; text: detailsRow.modelData.user || ""; color: Session.muted; font.pixelSize: 11 }
                                        Text { Layout.preferredWidth: 60; text: (detailsRow.modelData.cpu_percent ?? 0) + "%"; color: Session.accent; font.pixelSize: 11 }
                                        Text { Layout.preferredWidth: 80; text: (detailsRow.modelData.memory_mb ?? detailsRow.modelData.rss_mb ?? 0) + " MB"; color: Session.foreground; font.pixelSize: 11 }
                                        Text { Layout.preferredWidth: 60; text: String(detailsRow.modelData.threads ?? 1); color: Session.muted; font.pixelSize: 11 }
                                    }
                                    MouseArea {
                                        id: dMouse
                                        anchors.fill: parent; hoverEnabled: true
                                        onClicked: { root.selectedPid = detailsRow.modelData.pid; root.selectedProcessName = detailsRow.modelData.name || ""; }
                                    }
                                }
                            }
                        }
                    }

                    // TAB 6: Services
                    Item {
                        ColumnLayout {
                            anchors.fill: parent; anchors.margins: 14; spacing: 10
                            ListView {
                                id: serviceList
                                Layout.fillWidth: true; Layout.fillHeight: true; clip: true; spacing: 4
                                model: root.servicesData.filter(s => !root.searchText || (s.unit || "").toLowerCase().includes(root.searchText.toLowerCase()))
                                delegate: Rectangle {
                                    id: serviceRow
                                    required property var modelData
                                    width: serviceList.width; height: 42; radius: 5
                                    color: Glass.tint(Session.surface, 0.6)
                                    RowLayout {
                                        anchors.fill: parent; anchors.leftMargin: 12; anchors.rightMargin: 12; spacing: 10
                                        Rectangle {
                                            Layout.preferredWidth: 8; Layout.preferredHeight: 8; radius: 4
                                            color: serviceRow.modelData.running ? Session.accent : Session.muted
                                        }
                                        Column {
                                            Layout.fillWidth: true
                                            Text { text: serviceRow.modelData.unit || ""; color: Session.foreground; font.pixelSize: 12; font.weight: Font.Medium }
                                            Text { text: serviceRow.modelData.description || ""; color: Session.muted; font.pixelSize: 10; elide: Text.ElideRight; width: parent.width }
                                        }
                                        Button {
                                            text: I18n.tr("common.restart")
                                            onClicked: root.serviceAction(serviceRow.modelData.unit, "restart")
                                        }
                                    }
                                }
                            }
                        }
                    }
                }

                // 3. Bottom Action Footer
                Rectangle {
                    Layout.fillWidth: true; Layout.preferredHeight: 46
                    color: Glass.tint(Session.background, 0.8)
                    border.width: 1; border.color: Glass.tint(Session.accent, 0.15)

                    RowLayout {
                        anchors.fill: parent; anchors.leftMargin: 16; anchors.rightMargin: 16
                        Text {
                            text: root.selectedPid > 1 ? I18n.trWith("tasks.selected_process", {name: root.selectedProcessName, pid: root.selectedPid}) : I18n.trWith("tasks.running_processes_count", {count: root.processesData.length})
                            color: Session.muted; font.pixelSize: 12
                        }
                        Item { Layout.fillWidth: true }
                        Button {
                            visible: root.activeTab === "processes" || root.activeTab === "details"
                            enabled: root.selectedPid > 1
                            text: I18n.tr("tasks.end_task")
                            onClicked: root.endSelectedProcess()
                        }
                    }
                }
            }
        }
    }
}
