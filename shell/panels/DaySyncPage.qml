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

    spacing: 10

    function openPicker(mode: string): void {
        if (filePicker.running) return;
        pickerMode = mode;
        const script = mode === "export"
            ? 'if command -v zenity >/dev/null 2>&1; then zenity --file-selection --save --filename="$HOME/alpora-planner.ics"; elif command -v kdialog >/dev/null 2>&1; then kdialog --getsavefilename "$HOME/alpora-planner.ics" "*.ics"; fi'
            : 'if command -v zenity >/dev/null 2>&1; then zenity --file-selection --file-filter="*.ics"; elif command -v kdialog >/dev/null 2>&1; then kdialog --getopenfilename "$HOME" "*.ics"; fi';
        filePicker.command = ["sh", "-c", script];
        filePicker.running = true;
    }

    Process {
        id: filePicker
        stdout: StdioCollector {
            onStreamFinished: {
                const chosen = text.trim();
                if (!chosen) return;
                syncPage.icsPath = chosen;
                if (syncPage.pickerMode === "import") {
                    DayState.importIcs(chosen);
                    syncPage.localStatus = I18n.tr("day.ics_imported");
                } else if (syncPage.pickerMode === "export") {
                    DayState.exportIcs(chosen);
                    syncPage.localStatus = I18n.tr("day.ics_exported");
                }
            }
        }
    }

    onVisibleChanged: {
        if (visible) {
            DayState.refreshCaldavStatus();
            DayState.refreshWellbeing();
            if (DayState.caldavStatus.url) caldavUrl.text = DayState.caldavStatus.url;
            if (DayState.caldavStatus.username) caldavUser.text = DayState.caldavStatus.username;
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
            RowLayout {
                Layout.fillWidth: true
                spacing: 8
                DayAction {
                    text: I18n.tr("common.save")
                    primary: true
                    onClicked: {
                        DayState.saveCaldavConfig(caldavUrl.text, caldavUser.text, caldavPass.text);
                        syncPage.localStatus = I18n.tr("day.caldav_saved");
                    }
                }
                DayAction {
                    text: I18n.tr("day.sync_caldav")
                    onClicked: DayState.syncCaldav()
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
