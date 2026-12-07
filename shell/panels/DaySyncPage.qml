pragma ComponentBehavior: Bound
import QtQuick
import ".."
import QtQuick.Controls
import QtQuick.Layouts
import Quickshell
import Quickshell.Io

ColumnLayout {
    id: syncPage
    signal backRequested()
    property string icsPath: (Quickshell.env("HOME") || "") + "/alpora-planner.ics"
    property string pickerMode: ""
    property string localStatus: ""
    property bool allowInsecureHttp: false

    spacing: 10

    function syncFieldsFromStatus(): void {
        const st = DayState.caldavStatus || ({});
        if (!caldavUrl.activeFocus && st.url !== undefined) caldavUrl.text = st.url || "";
        if (!caldavUser.activeFocus && st.username !== undefined) caldavUser.text = st.username || "";
        syncPage.allowInsecureHttp = !!st.allow_insecure_http;
    }

    function openPicker(mode: string): void {
        if (filePicker.running) return;
        pickerMode = mode;
        const unit = "app-alpora-ics-picker-" + Date.now();
        const script = mode === "export"
            ? 'if command -v zenity >/dev/null 2>&1; then exec zenity --file-selection --save --filename="$HOME/alpora-planner.ics"; elif command -v kdialog >/dev/null 2>&1; then exec kdialog --getsavefilename "$HOME/alpora-planner.ics" "*.ics"; fi'
            : 'if command -v zenity >/dev/null 2>&1; then exec zenity --file-selection --file-filter="*.ics"; elif command -v kdialog >/dev/null 2>&1; then exec kdialog --getopenfilename "$HOME" "*.ics"; fi';
        const launcher = 'if command -v systemd-run >/dev/null 2>&1 && systemctl --user is-active --quiet default.target 2>/dev/null; then exec systemd-run --user --slice=app.slice --quiet --collect --pipe --wait -p PartOf=graphical-session.target -p ExitType=cgroup --unit="$1" -- sh -c "$2"; else exec sh -c "$2"; fi';
        filePicker.command = ["sh", "-c", launcher, "picker", unit, script];
        filePicker.running = true;
    }

    Process {
        id: filePicker
        stdout: StdioCollector {
            onStreamFinished: {
                const chosen = text.trim();
                if (!chosen) return;
                syncPage.icsPath = chosen;
                syncPage.localStatus = "";
                if (syncPage.pickerMode === "import") {
                    DayState.importIcs(chosen);
                } else if (syncPage.pickerMode === "export") {
                    DayState.exportIcs(chosen);
                }
            }
        }
    }

    Connections {
        target: DayState
        function onCaldavStatusChanged(): void {
            syncPage.syncFieldsFromStatus();
        }
        function onSaved(action: string): void {
            if (action === "import") syncPage.localStatus = I18n.tr("day.ics_imported");
            else if (action === "export") syncPage.localStatus = I18n.tr("day.ics_exported");
            else if (action === "sync") syncPage.localStatus = I18n.tr("day.caldav_synced");
        }
        function onErrorChanged(): void {
            if (DayState.error) syncPage.localStatus = "";
        }
    }

    onVisibleChanged: {
        if (visible) {
            syncPage.localStatus = "";
            DayState.refreshCaldavStatus();
            DayState.refreshWellbeing();
            syncPage.syncFieldsFromStatus();
        }
    }

    RowLayout {
        Layout.fillWidth: true
        Text {
            Layout.fillWidth: true
            text: I18n.tr("day.sync_caldav")
            color: Session.foreground
            font.family: Session.fontFamily
            font.pixelSize: 13
            font.weight: Font.DemiBold
        }
        DayAction {
            text: I18n.tr("common.back")
            onClicked: syncPage.backRequested()
        }
    }

    ScrollView {
        id: syncScroll
        Layout.fillWidth: true
        Layout.fillHeight: true
        clip: true
        contentWidth: syncScroll.availableWidth

        ColumnLayout {
            width: syncScroll.availableWidth
            spacing: 8

            Text {
                text: I18n.tr("day.ics_file_label")
                color: Session.muted
                font.family: Session.fontFamily
                font.pixelSize: 11
            }
            RowLayout {
                Layout.fillWidth: true
                spacing: 6
                DayField {
                    Layout.fillWidth: true
                    text: syncPage.icsPath
                    placeholderText: "~/alpora-planner.ics"
                    onTextEdited: syncPage.icsPath = text
                }
                BarButton {
                    symbol: "folder"
                    hint: I18n.tr("day.browse_ics")
                    implicitWidth: 28
                    implicitHeight: 28
                    onClicked: syncPage.openPicker("import")
                }
            }
            RowLayout {
                Layout.fillWidth: true
                spacing: 6
                DayAction {
                    text: I18n.tr("day.import_ics")
                    onClicked: DayState.importIcs(syncPage.icsPath)
                }
                DayAction {
                    text: I18n.tr("day.export_ics")
                    onClicked: DayState.exportIcs(syncPage.icsPath)
                }
                DayAction {
                    text: I18n.tr("day.pick_save_ics")
                    onClicked: syncPage.openPicker("export")
                }
            }

            Rectangle { Layout.fillWidth: true; Layout.preferredHeight: 1; color: Session.accent; opacity: 0.2 }

            Text {
                text: I18n.tr("day.caldav_settings_title")
                color: Session.foreground
                font.family: Session.fontFamily
                font.pixelSize: 12
                font.weight: Font.DemiBold
            }
            DayField {
                id: caldavUrl
                Layout.fillWidth: true
                text: DayState.caldavStatus.url || ""
                placeholderText: "https://cloud.example.com/remote.php/dav/calendars/user/personal/"
            }
            DayField {
                id: caldavUser
                Layout.fillWidth: true
                text: DayState.caldavStatus.username || ""
                placeholderText: I18n.tr("day.caldav_username")
            }
            DayField {
                id: caldavPass
                Layout.fillWidth: true
                echoMode: TextInput.Password
                placeholderText: I18n.tr("day.caldav_password")
            }
            Rectangle {
                Layout.fillWidth: true
                implicitHeight: 34
                radius: 8
                color: Glass.tint(Session.surface, 0.3)
                border.width: 1
                border.color: Glass.tint(Session.accent, 0.15)
                RowLayout {
                    anchors.fill: parent
                    anchors.margins: 8
                    spacing: 8
                    Rectangle {
                        Layout.preferredWidth: 16
                        Layout.preferredHeight: 16
                        radius: 4
                        color: syncPage.allowInsecureHttp ? Session.accent : "transparent"
                        border.width: 1.5
                        border.color: syncPage.allowInsecureHttp ? Session.accent : Session.muted
                        Icon { anchors.centerIn: parent; name: "check"; implicitWidth: 12; implicitHeight: 12; visible: syncPage.allowInsecureHttp }
                    }
                    Text {
                        Layout.fillWidth: true
                        text: I18n.tr("day.caldav_allow_insecure_http")
                        color: Session.foreground
                        font.family: Session.fontFamily
                        font.pixelSize: 11
                        elide: Text.ElideRight
                    }
                }
                MouseArea {
                    anchors.fill: parent
                    cursorShape: Qt.PointingHandCursor
                    onClicked: syncPage.allowInsecureHttp = !syncPage.allowInsecureHttp
                }
            }
            RowLayout {
                Layout.fillWidth: true
                spacing: 8
                DayAction {
                    text: I18n.tr("common.save")
                    primary: true
                    onClicked: {
                        syncPage.localStatus = "";
                        DayState.saveCaldavConfig(caldavUrl.text, caldavUser.text, caldavPass.text, syncPage.allowInsecureHttp, function(_res, err) {
                            if (err === "") {
                                syncPage.localStatus = I18n.tr("day.caldav_saved");
                                caldavPass.clear();
                            } else {
                                syncPage.localStatus = "";
                            }
                        });
                    }
                }
                DayAction {
                    text: I18n.tr("day.sync_caldav")
                    onClicked: {
                        syncPage.localStatus = "";
                        DayState.syncCaldav();
                    }
                }
            }

            Rectangle { Layout.fillWidth: true; Layout.preferredHeight: 1; color: Session.accent; opacity: 0.2 }

            Text {
                text: I18n.trWith("day.wellbeing_today", { minutes: DayState.wellbeingSummary.total_minutes || 0 })
                color: Session.foreground
                font.family: Session.fontFamily
                font.pixelSize: 12
                font.weight: Font.DemiBold
            }
            Repeater {
                model: (DayState.wellbeingSummary.apps || []).slice(0, 4)
                RowLayout {
                    id: wellbeingRow
                    required property var modelData
                    Layout.fillWidth: true
                    Text {
                        Layout.fillWidth: true
                        text: wellbeingRow.modelData.name
                        color: Session.muted
                        font.family: Session.fontFamily
                        font.pixelSize: 11
                        elide: Text.ElideRight
                    }
                    Text {
                        text: wellbeingRow.modelData.minutes + " m"
                        color: Session.accent
                        font.family: Session.fontFamily
                        font.pixelSize: 11
                    }
                }
            }

            Text {
                visible: !!(DayState.error || syncPage.localStatus)
                Layout.fillWidth: true
                text: DayState.error || syncPage.localStatus
                color: DayState.error ? Session.accent : Session.muted
                font.family: Session.fontFamily
                font.pixelSize: 11
                wrapMode: Text.Wrap
            }
        }
    }
}
