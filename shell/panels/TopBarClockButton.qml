pragma ComponentBehavior: Bound
import QtQuick
import ".."
import "../theme" as PolyTheme
import QtQuick.Controls
import QtQuick.Shapes
import QtQuick.Effects

Button {
    id: root
    required property string screenName
    readonly property alias transitHovered: clockTransit.hovered

    HoverHandler { id: clockTransit; margin: 10 }
    onHoveredChanged: if (hovered) BarState.previewCenter(root.screenName)
    padding: 0
    hoverEnabled: true
    focusPolicy: Qt.StrongFocus
    Accessible.name: I18n.trWith("bar.calendar_a11y", {time: Qt.formatDateTime(ClockState.date, "HH:mm, d MMMM")})

    background: Item {
        id: clockBackground
        // One outline drives both the frame and the landscape mask.
        readonly property string outline: "M4 .5 H" + (width - 4)
            + " Q" + width + " .5 " + (width - 1) + " 4"
            + " L" + (width - 24) + " " + (height - 3)
            + " Q" + (width - 26) + " " + (height - .5) + " " + (width - 29) + " " + (height - .5)
            + " H29 Q26 " + (height - .5) + " 24 " + (height - 3)
            + " L1 4 Q0 .5 4 .5 Z"
        Shape {
            preferredRendererType: Shape.CurveRenderer
            id: clockShape
            anchors.fill: parent
            property color surfaceColor: root.down ? PolyTheme.Theme.color("#53634f") : (root.hovered || root.visualFocus || (BarState.popup === "calendar" && BarState.popupScreen === root.screenName) ? PolyTheme.Theme.color("#35443c") : PolyTheme.Theme.color("#293431"))
            Behavior on surfaceColor { ColorAnimation { duration: Motion.responseMs } }
            ShapePath {
                strokeWidth: root.hovered || root.visualFocus ? 1.1 : 0.7
                strokeColor: root.hovered || root.visualFocus ? PolyTheme.Theme.color("#9fb58f") : PolyTheme.Theme.color("#526158")
                fillColor: Glass.tint(clockShape.surfaceColor, 0.5)
                PathSvg { path: clockBackground.outline }
            }
        }
        Item {
            anchors.fill: parent
            visible: root.width > 390
            layer.enabled: visible
            layer.effect: MultiEffect { maskEnabled: true; maskSource: landscapeMask }
            // Full landscapes taper naturally at both ends; the frame
            // clips only the outer foothills, never a rectangular crop.
            ClockRidge {
                x: 0; anchors.bottom: parent.bottom
                width: Math.min(158, (parent.width - 124) / 2)
                height: Math.min(34, parent.height - 4)
                opacity: 0.9
            }
            ClockRidge {
                anchors.right: parent.right; anchors.bottom: parent.bottom
                width: Math.min(158, (parent.width - 124) / 2)
                height: Math.min(34, parent.height - 4)
                mirrored: true; opacity: 0.9
            }
        }
        Shape {
            preferredRendererType: Shape.CurveRenderer
            id: landscapeMask
            anchors.fill: parent
            visible: false; layer.enabled: true
            ShapePath {
                strokeWidth: 0; fillColor: "white"
                PathSvg { path: clockBackground.outline }
            }
        }
    }

    contentItem: Column {
        anchors.centerIn: parent
        spacing: 0
        Text {
            width: root.width
            text: Qt.formatDateTime(ClockState.date, "HH:mm")
            color: PolyTheme.Theme.color("#f5f7f0")
            font.family: Session.fontFamily
            font.pixelSize: 21
            font.weight: Font.DemiBold
            font.letterSpacing: 1.8
            horizontalAlignment: Text.AlignHCenter
        }
        Text {
            width: root.width
            text: ClockState.date.toLocaleDateString(I18n.qtLocale, "ddd  ·  d MMMM").toUpperCase()
            color: PolyTheme.Theme.color("#b8c7b0")
            font.family: Session.fontFamily
            font.pixelSize: 8
            font.weight: Font.DemiBold
            font.letterSpacing: 0.8
            horizontalAlignment: Text.AlignHCenter
        }
    }
}
