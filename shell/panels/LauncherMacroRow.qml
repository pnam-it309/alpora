pragma ComponentBehavior: Bound
import QtQuick
import ".."
import QtQuick.Layouts

RowLayout {
    id: root
    signal activated
    spacing: 8

    MacroActionTile {
        Layout.fillWidth: true
        title: "Terminal"
        subtitle: "Super+Enter"
        symbol: "terminal"
        onActivated: {
            Session.launch("terminal");
            root.activated();
        }
    }

    MacroActionTile {
        Layout.fillWidth: true
        title: "Task Mgr"
        subtitle: "Ctrl+Esc"
        symbol: "developer"
        execCommand: "poly-shell task-manager || btop"
        onActivated: root.activated()
    }

    MacroActionTile {
        Layout.fillWidth: true
        title: "Lock"
        subtitle: "Super+L"
        symbol: "lock"
        onActivated: {
            Session.launch("lock");
            root.activated();
        }
    }
}
