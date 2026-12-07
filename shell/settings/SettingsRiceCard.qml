pragma ComponentBehavior: Bound
import QtQuick
import ".."
import QtQuick.Controls
import QtQuick.Layouts
import Quickshell

SettingsCard {
    id: root
    property bool busy: false
    property string statusText: ""
    property bool isError: false

    function runRice(action: string, params: var): void {
        if (root.busy) return;
        root.busy = true;
        root.statusText = "";
        root.isError = false;
        IpcClient.request(action, params, (res, err) => {
            root.busy = false;
            if (err || (res && res.success === false)) {
                root.isError = true;
                root.statusText = err || (res && res.error) || I18n.tr("common.failed");
                return;
            }
            root.isError = false;
            if (action === "rice.export" && res && res.path) {
                root.statusText = I18n.trWith("theme.rice_exported", { path: res.path });
            } else {
                const name = res && res.manifest ? (res.manifest.name || "") : "";
                root.statusText = I18n.trWith("theme.rice_imported", { name: name });
                ThemeState.refresh();
            }
        });
    }

    RowLayout {
        Layout.fillWidth: true
        spacing: 9
        Icon { name: "palette"; Layout.preferredWidth: 20; Layout.preferredHeight: 20 }
        ColumnLayout {
            Layout.fillWidth: true
            spacing: 2
            Text {
                text: I18n.tr("theme.rice_title")
                color: Session.foreground
                font.family: Session.fontFamily
                font.pixelSize: 14
                font.weight: Font.DemiBold
            }
            Text {
                Layout.fillWidth: true
                text: I18n.tr("theme.rice_desc")
                color: Session.muted
                font.family: Session.fontFamily
                font.pixelSize: 11
                wrapMode: Text.Wrap
            }
        }
    }

    RowLayout {
        Layout.fillWidth: true
        spacing: 8
        TextField {
            id: ricePathField
            Layout.fillWidth: true
            text: (Quickshell.env("HOME") || "") + "/my-desktop.alpora-rice"
            placeholderText: "~/my-desktop.alpora-rice"
            color: Session.foreground
            font.family: Session.fontFamily
            font.pixelSize: 12
            background: Rectangle {
                radius: 8
                color: Session.surface
                border.width: 1
                border.color: ricePathField.activeFocus ? Session.accent : Glass.tint(Session.foreground, 0.2)
            }
        }
        AppearanceButton {
            text: I18n.tr("theme.rice_export_btn")
            symbol: "share"
            enabled: !root.busy && ricePathField.text.trim().length > 0
            onClicked: root.runRice("rice.export", { output: ricePathField.text.trim(), name: riceNameField.text.trim() || "ALPORA Rice" })
        }
        AppearanceButton {
            text: I18n.tr("theme.rice_import_btn")
            symbol: "download"
            primary: true
            enabled: !root.busy && ricePathField.text.trim().length > 0
            onClicked: root.runRice("rice.import", { file: ricePathField.text.trim(), apply: true })
        }
    }

    TextField {
        id: riceNameField
        Layout.fillWidth: true
        placeholderText: I18n.tr("theme.rice_name_placeholder")
        color: Session.foreground
        font.family: Session.fontFamily
        font.pixelSize: 12
        background: Rectangle {
            radius: 8
            color: Session.surface
            border.width: 1
            border.color: riceNameField.activeFocus ? Session.accent : Glass.tint(Session.foreground, 0.2)
        }
    }

    Text {
        visible: root.statusText.length > 0
        Layout.fillWidth: true
        text: root.statusText
        color: root.isError ? Session.accent : Session.muted
        font.family: Session.fontFamily
        font.pixelSize: 11
        wrapMode: Text.Wrap
    }
}
