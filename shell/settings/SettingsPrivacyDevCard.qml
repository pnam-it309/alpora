pragma ComponentBehavior: Bound
import QtQuick
import ".."
import QtQuick.Layouts

ColumnLayout {
    id: root
    property var flatpakApps: []
    property var devTools: []
    property bool busy: false
    signal reportGenerated(string text)

    spacing: 12

    function refreshPrivacy(): void {
        IpcClient.request("privacy.audit", {}, (res, err) => {
            if (!err && res && Array.isArray(res.apps)) {
                root.flatpakApps = res.apps;
            }
        });
    }

    function refreshDevTools(): void {
        IpcClient.request("dev.status", {}, (res, err) => {
            if (!err && res && Array.isArray(res.tools)) {
                root.devTools = res.tools;
            }
        });
    }

    function runRpc(action: string, params: var, afterFn: var): void {
        if (root.busy) return;
        root.busy = true;
        IpcClient.request(action, params, (res, err) => {
            root.busy = false;
            if (err) {
                root.reportGenerated(err);
            } else {
                root.reportGenerated(typeof res === "string" ? res : JSON.stringify(res, null, 2));
                if (typeof afterFn === "function") afterFn();
            }
        });
    }

    Component.onCompleted: {
        refreshPrivacy();
        refreshDevTools();
    }

    SettingsCard {
        Layout.fillWidth: true
        RowLayout {
            Layout.fillWidth: true
            Text {
                Layout.fillWidth: true
                text: I18n.tr("settings.privacy_apps_title")
                color: Session.foreground
                font.family: Session.fontFamily
                font.pixelSize: 15
                font.weight: Font.DemiBold
            }
            AppearanceButton {
                text: I18n.tr("common.refresh")
                symbol: "refresh"
                enabled: !root.busy
                onClicked: root.refreshPrivacy()
            }
        }
        Text {
            visible: root.flatpakApps.length === 0
            Layout.fillWidth: true
            text: I18n.tr("settings.privacy_no_apps")
            color: Session.muted
            font.family: Session.fontFamily
            font.pixelSize: 12
        }
        Repeater {
            model: root.flatpakApps
            RowLayout {
                id: appRow
                required property var modelData
                Layout.fillWidth: true
                spacing: 8
                Text {
                    Layout.fillWidth: true
                    text: (appRow.modelData.app_name || appRow.modelData.name || appRow.modelData.app_id) + (appRow.modelData.has_network ? " [net]" : "")
                    color: Session.foreground
                    font.family: Session.fontFamily
                    font.pixelSize: 12
                    elide: Text.ElideRight
                }
                AppearanceButton {
                    text: I18n.tr("settings.privacy_isolate_btn")
                    symbol: "shield"
                    enabled: !root.busy
                    onClicked: root.runRpc("privacy.isolate", { app: appRow.modelData.app_id }, root.refreshPrivacy)
                }
                AppearanceButton {
                    text: appRow.modelData.has_network ? I18n.tr("settings.privacy_revoke_net") : I18n.tr("settings.privacy_allow_net")
                    symbol: appRow.modelData.has_network ? "lock" : "wifi"
                    enabled: !root.busy
                    onClicked: root.runRpc("privacy.set_permission", { app: appRow.modelData.app_id, permission: "network", allowed: !appRow.modelData.has_network }, root.refreshPrivacy)
                }
            }
        }
    }

    SettingsCard {
        Layout.fillWidth: true
        RowLayout {
            Layout.fillWidth: true
            Text {
                Layout.fillWidth: true
                text: I18n.tr("settings.dev_hub_title")
                color: Session.foreground
                font.family: Session.fontFamily
                font.pixelSize: 15
                font.weight: Font.DemiBold
            }
            AppearanceButton {
                text: I18n.tr("settings.dev_doctor_btn")
                symbol: "check"
                enabled: !root.busy
                onClicked: root.runRpc("dev.doctor", {}, null)
            }
        }
        Repeater {
            model: root.devTools
            RowLayout {
                id: toolRow
                required property var modelData
                Layout.fillWidth: true
                spacing: 8
                Text {
                    Layout.fillWidth: true
                    text: toolRow.modelData.name + (toolRow.modelData.installed ? " (" + (toolRow.modelData.version || "installed") + ")" : "")
                    color: Session.foreground
                    font.family: Session.fontFamily
                    font.pixelSize: 12
                    elide: Text.ElideRight
                }
                AppearanceButton {
                    text: toolRow.modelData.installed ? I18n.tr("widgets.sdk_remove_btn") : I18n.tr("widgets.sdk_install_btn")
                    symbol: toolRow.modelData.installed ? "delete" : "download"
                    enabled: !root.busy
                    onClicked: root.runRpc(toolRow.modelData.installed ? "dev.remove" : "dev.install", { tool: toolRow.modelData.name }, root.refreshDevTools)
                }
            }
        }
    }
}
