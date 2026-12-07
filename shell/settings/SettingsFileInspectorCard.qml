pragma ComponentBehavior: Bound
import QtQuick
import ".."
import QtQuick.Controls
import QtQuick.Layouts

SettingsCard {
    id: root
    property bool busy: false
    signal reportGenerated(string text)

    RowLayout {
        Layout.fillWidth: true
        spacing: 12
        SettingsBadge {
            symbol: "search"
            tint: Session.accent
        }
        ColumnLayout {
            Layout.fillWidth: true
            Text {
                text: I18n.tr("settings.file_inspector_title")
                color: Session.foreground
                font.family: Session.fontFamily
                font.pixelSize: 18
                font.weight: Font.DemiBold
            }
            Text {
                Layout.fillWidth: true
                text: I18n.tr("settings.file_inspector_desc")
                color: Session.muted
                font.family: Session.fontFamily
                font.pixelSize: 12
                wrapMode: Text.Wrap
            }
        }
    }

    RowLayout {
        Layout.fillWidth: true
        spacing: 8
        TextField {
            id: pathField
            Layout.fillWidth: true
            placeholderText: I18n.tr("settings.file_inspector_placeholder")
            color: Session.foreground
            background: Rectangle { radius: 8; color: Session.surface; border.width: 1; border.color: pathField.activeFocus ? Session.accent : Glass.tint(Session.foreground, 0.2) }
            onAccepted: inspectBtn.clicked()
        }
        AppearanceButton {
            id: inspectBtn
            text: I18n.tr("settings.file_inspector_btn")
            symbol: "search"
            primary: true
            enabled: !root.busy && pathField.text.trim().length > 0
            onClicked: {
                root.busy = true;
                IpcClient.request("files.inspect", { path: pathField.text.trim(), compute_hashes: true }, (res, err) => {
                    root.busy = false;
                    root.reportGenerated(err || JSON.stringify(res, null, 2));
                });
            }
        }
    }
}
