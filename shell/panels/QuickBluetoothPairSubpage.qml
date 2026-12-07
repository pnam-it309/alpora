pragma ComponentBehavior: Bound
import QtQuick
import ".."
import QtQuick.Layouts

ColumnLayout {
    id: root
    required property var popup
    property var devices: []
    property bool scanning: false
    property var selectedDevice: null
    property bool pairingInProgress: false
    property string pendingPairMac: ""
    property string errorMessage: ""

    Layout.fillWidth: true
    Layout.fillHeight: true
    spacing: 10

    function refreshDevices(): void {
        IpcClient.request("bluetooth.devices", {}, function(res, err) {
            if (!err && Array.isArray(res)) {
                root.devices = res;
            }
        });
    }

    function startScan(): void {
        if (root.scanning)
            return;
        root.scanning = true;
        root.errorMessage = "";
        IpcClient.request("bluetooth.scan", { enable: true }, function(res, err) {
            if (err || (res && res.started === false)) {
                root.scanning = false;
                root.errorMessage = (res && res.error) || err || I18n.tr("common.failed");
                return;
            }
            root.refreshDevices();
            scanCooldown.restart();
        });
    }

    onVisibleChanged: {
        if (visible) {
            root.selectedDevice = null;
            root.errorMessage = "";
            root.refreshDevices();
            root.startScan();
        }
    }

    function completePairResult(res: var, err: string): void {
        root.pairingInProgress = false;
        pairTimeout.stop();
        const targetMac = root.pendingPairMac;
        root.pendingPairMac = "";
        if (!err && res && res.success) {
            IpcClient.request("bluetooth.trust", { mac: targetMac }, function() {
                IpcClient.request("bluetooth.connect", { mac: targetMac }, function() {
                    root.selectedDevice = null;
                    root.popup.page = "bluetooth";
                });
            });
        } else {
            root.errorMessage = (res && res.error) || err || I18n.tr("common.failed");
        }
    }

    Connections {
        target: IpcClient
        function onEventReceived(eventName: string, eventData: var): void {
            if (eventName === "bluetooth.scan_finished" && eventData && Array.isArray(eventData.devices)) {
                root.devices = eventData.devices;
                root.scanning = false;
                scanCooldown.stop();
            } else if (eventName === "bluetooth.pair_result" && root.pairingInProgress && eventData && eventData.mac === root.pendingPairMac) {
                root.completePairResult(eventData, eventData.error || "");
            }
        }
    }

    Timer {
        id: pairTimeout
        interval: 15000
        repeat: false
        onTriggered: {
            if (root.pairingInProgress) {
                root.pairingInProgress = false;
                root.pendingPairMac = "";
                root.errorMessage = I18n.tr("common.failed");
            }
        }
    }

    Timer {
        id: scanCooldown
        interval: 9000
        repeat: false
        onTriggered: {
            root.scanning = false;
            root.refreshDevices();
        }
    }

    SettingsRow {
        Layout.fillWidth: true
        text: root.scanning ? I18n.tr("bluetooth.scanning") : I18n.tr("bluetooth.scan")
        subtitle: I18n.tr("bluetooth.pair_device")
        symbol: "bluetooth"
        enabled: !root.scanning && Session.bluetoothEnabled
        onClicked: root.startScan()
    }

    BluetoothPairingDialog {
        visible: root.selectedDevice !== null
        Layout.fillWidth: true
        deviceMac: root.selectedDevice ? root.selectedDevice.mac : ""
        deviceName: root.selectedDevice ? (root.selectedDevice.name || "") : ""
        pairing: root.pairingInProgress
        errorMessage: root.errorMessage
        onCancelled: {
            root.selectedDevice = null;
            root.pairingInProgress = false;
            root.pendingPairMac = "";
            pairTimeout.stop();
            root.errorMessage = "";
        }
        onConfirmed: function(pin) {
            if (!root.selectedDevice)
                return;
            const targetMac = root.selectedDevice.mac;
            root.pairingInProgress = true;
            root.pendingPairMac = targetMac;
            root.errorMessage = "";
            pairTimeout.restart();
            IpcClient.request("bluetooth.pair", { mac: targetMac, pin: pin }, function(res, err) {
                if (!err && res && res.pending) {
                    return;
                }
                root.completePairResult(res, err || "");
            });
        }
    }

    Repeater {
        model: root.selectedDevice === null ? root.devices : []
        delegate: SettingsRow {
            id: discoveredRow
            required property var modelData
            Layout.fillWidth: true
            text: discoveredRow.modelData.name || discoveredRow.modelData.mac
            subtitle: discoveredRow.modelData.mac
            symbol: "bluetooth"
            onClicked: {
                root.errorMessage = "";
                root.selectedDevice = discoveredRow.modelData;
            }
        }
    }

    Text {
        visible: root.selectedDevice === null && root.devices.length === 0
        Layout.fillWidth: true
        text: root.scanning ? I18n.tr("bluetooth.scanning") : I18n.tr("bluetooth.no_discovered")
        color: Session.muted
        font.family: Session.fontFamily
        font.pixelSize: 12
        wrapMode: Text.WordWrap
    }

    Item { Layout.fillHeight: true }
}
