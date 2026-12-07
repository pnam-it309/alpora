pragma ComponentBehavior: Bound
import QtQuick
import ".."
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: root
    property var installedWidgets: []
    property bool busy: false
    property string statusText: ""
    spacing: 8

    function refreshList(): void {
        IpcClient.request("widget.list", {}, (res, err) => {
            if (!err && Array.isArray(res)) {
                root.installedWidgets = res;
            }
        });
    }

    function runAction(action: string, params: var, okMsg: string): void {
        if (root.busy) return;
        root.busy = true;
        root.statusText = "";
        IpcClient.request(action, params, (res, err) => {
            root.busy = false;
            if (err || (res && res.success === false)) {
                root.statusText = err || (res && res.error) || I18n.tr("common.failed");
                return;
            }
            root.statusText = okMsg;
            root.refreshList();
        });
    }

    Component.onCompleted: refreshList()

    Rectangle { Layout.fillWidth: true; Layout.preferredHeight: 1; color: Session.accent; opacity: 0.2 }

    RowLayout {
        Layout.fillWidth: true
        Text {
            Layout.fillWidth: true
            text: I18n.tr("widgets.sdk_title")
            color: Session.foreground
            font.family: Session.fontFamily
            font.pixelSize: 13
            font.weight: Font.DemiBold
        }
        AppearanceButton {
            text: I18n.tr("common.refresh")
            symbol: "refresh"
            enabled: !root.busy
            onClicked: root.refreshList()
        }
    }

    RowLayout {
        Layout.fillWidth: true
        spacing: 8
        TextField {
            id: installPathField
            Layout.fillWidth: true
            placeholderText: I18n.tr("widgets.sdk_install_placeholder")
            color: Session.foreground
            background: Rectangle { radius: 8; color: Session.surface; border.width: 1; border.color: installPathField.activeFocus ? Session.accent : Glass.tint(Session.foreground, 0.2) }
        }
        AppearanceButton {
            text: I18n.tr("widgets.sdk_install_btn")
            symbol: "download"
            primary: true
            enabled: !root.busy && installPathField.text.trim().length > 0
            onClicked: root.runAction("widget.install", { path: installPathField.text.trim(), force: true }, I18n.tr("common.done"))
        }
    }

    RowLayout {
        Layout.fillWidth: true
        spacing: 8
        TextField {
            id: createIdField
            Layout.preferredWidth: 150
            placeholderText: "my-widget"
            color: Session.foreground
            background: Rectangle { radius: 8; color: Session.surface; border.width: 1; border.color: createIdField.activeFocus ? Session.accent : Glass.tint(Session.foreground, 0.2) }
        }
        TextField {
            id: createNameField
            Layout.fillWidth: true
            placeholderText: I18n.tr("widgets.sdk_name_placeholder")
            color: Session.foreground
            background: Rectangle { radius: 8; color: Session.surface; border.width: 1; border.color: createNameField.activeFocus ? Session.accent : Glass.tint(Session.foreground, 0.2) }
        }
        AppearanceButton {
            text: I18n.tr("widgets.sdk_create_btn")
            symbol: "plus"
            enabled: !root.busy && createIdField.text.trim().length > 0
            onClicked: root.runAction("widget.create", { id: createIdField.text.trim(), name: createNameField.text.trim() }, I18n.tr("common.done"))
        }
    }

    Repeater {
        model: root.installedWidgets
        RowLayout {
            id: wRow
            required property var modelData
            Layout.fillWidth: true
            spacing: 8
            Text {
                Layout.fillWidth: true
                text: wRow.modelData.name + " (" + wRow.modelData.id + " · v" + (wRow.modelData.version || "1.0") + ")"
                color: Session.foreground
                font.family: Session.fontFamily
                font.pixelSize: 12
                elide: Text.ElideRight
            }
            AppearanceButton {
                visible: !wRow.modelData.is_system
                text: I18n.tr("widgets.sdk_remove_btn")
                symbol: "delete"
                enabled: !root.busy
                onClicked: root.runAction("widget.remove", { id: wRow.modelData.id }, I18n.tr("common.done"))
            }
        }
    }

    Text {
        visible: root.statusText.length > 0
        Layout.fillWidth: true
        text: root.statusText
        color: Session.muted
        font.family: Session.fontFamily
        font.pixelSize: 11
        wrapMode: Text.Wrap
    }
}
