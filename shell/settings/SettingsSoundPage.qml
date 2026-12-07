pragma ComponentBehavior: Bound
import QtQuick
import ".."
import "../theme" as PolyTheme
import QtQuick.Layouts

SettingsCard {
    id: root
    property var audioCards: []
    property string profileFeedback: ""
    function refreshAudioCards() {
        IpcClient.request("audio.cards", {}, function(res, err) {
            if (!err && res && Array.isArray(res.cards)) root.audioCards = res.cards;
        });
    }
    Component.onCompleted: refreshAudioCards()
    Layout.fillWidth: true
    Text {
        text: I18n.tr("settings.sound_output")
        color: PolyTheme.Theme.color("#eff1f4")
        font.family: Session.fontFamily
        font.pixelSize: 17
    }
    RowLayout {
        Layout.fillWidth: true
        IconButton {
            symbol: Session.audio && Session.audio.muted ? "muted" : "volume"
            hint: I18n.tr("settings.toggle_sound")
            enabled: !!Session.audio
            onClicked: Session.audio.muted = !Session.audio.muted
        }
        ControlSlider {
            Layout.fillWidth: true
            wheelEnabled: false
            enabled: !!Session.audio
            value: Session.audio ? Session.audio.volume : 0
            Accessible.name: I18n.tr("osd.volume")
            onMoved: if (Session.audio)
                Session.audio.volume = value
        }
    }
    Repeater {
        model: Session.outputs
        SettingsRow {
            required property var modelData
            Layout.fillWidth: true
            text: modelData.nickname || modelData.description || modelData.name
            symbol: "volume"
            selected: modelData === Session.sink
            enabled: modelData.ready
            onClicked: Session.selectOutput(modelData)
        }
    }
    Text {
        text: I18n.tr("settings.microphone")
        color: PolyTheme.Theme.color("#eff1f4")
        font.family: Session.fontFamily
        font.pixelSize: 17
    }
    RowLayout {
        Layout.fillWidth: true
        IconButton {
            symbol: Session.microphone && Session.microphone.muted ? "microphone-muted" : "microphone"
            hint: I18n.tr("settings.toggle_mic")
            enabled: !!Session.microphone
            onClicked: Session.microphone.muted = !Session.microphone.muted
        }
        ControlSlider {
            Layout.fillWidth: true
            wheelEnabled: false
            enabled: !!Session.microphone
            value: Session.microphone ? Session.microphone.volume : 0
            Accessible.name: I18n.tr("settings.mic_volume")
            onMoved: if (Session.microphone)
                Session.microphone.volume = value
        }
    }
    Repeater {
        model: Session.inputs
        SettingsRow {
            required property var modelData
            Layout.fillWidth: true
            text: modelData.nickname || modelData.description || modelData.name
            symbol: "microphone"
            selected: modelData === Session.source
            enabled: modelData.ready
            onClicked: Session.selectInput(modelData)
        }
    }
    RowLayout {
        Layout.fillWidth: true
        Layout.topMargin: 8
        Text {
            Layout.fillWidth: true
            text: I18n.tr("sound.card_profiles_title")
            color: Session.foreground
            font.family: Session.fontFamily
            font.pixelSize: 16
            font.weight: Font.Medium
        }
        SettingsRow {
            Layout.preferredWidth: 110
            text: I18n.tr("common.refresh")
            symbol: "refresh"
            onClicked: root.refreshAudioCards()
        }
    }
    Text {
        visible: root.audioCards.length === 0
        text: I18n.tr("sound.no_audio_cards")
        color: Session.muted
        font.family: Session.fontFamily
        font.pixelSize: 12
    }
    Text {
        visible: root.profileFeedback.length > 0
        text: root.profileFeedback
        color: Session.accent
        font.family: Session.fontFamily
        font.pixelSize: 11
    }
    Repeater {
        model: root.audioCards
        ColumnLayout {
            id: cardBlock
            required property var modelData
            property var cardInfo: modelData
            Layout.fillWidth: true
            spacing: 4
            Text {
                Layout.fillWidth: true
                text: (cardBlock.cardInfo.is_bluetooth ? "Bluetooth · " : "") + (cardBlock.cardInfo.description || cardBlock.cardInfo.name)
                color: Session.foreground
                font.family: Session.fontFamily
                font.pixelSize: 13
                font.weight: Font.Medium
                elide: Text.ElideRight
            }
            Flow {
                Layout.fillWidth: true
                spacing: 6
                Repeater {
                    model: cardBlock.cardInfo.profiles || []
                    Rectangle {
                        id: profileChip
                        required property var modelData
                        implicitWidth: Math.min(240, profileChipLabel.implicitWidth + 16)
                        implicitHeight: 26
                        radius: 6
                        color: profileChip.modelData.active ? Session.accent : Glass.tint(Session.surface, 0.45)
                        border.width: 1
                        border.color: Glass.tint(Session.accent, profileChip.modelData.active ? 0.6 : 0.2)
                        Text {
                            id: profileChipLabel
                            anchors.centerIn: parent
                            width: Math.min(220, implicitWidth)
                            text: profileChip.modelData.description || profileChip.modelData.name
                            color: profileChip.modelData.active ? Session.background : Session.foreground
                            font.family: Session.fontFamily
                            font.pixelSize: 11
                            elide: Text.ElideRight
                        }
                        MouseArea {
                            anchors.fill: parent
                            cursorShape: Qt.PointingHandCursor
                            onClicked: IpcClient.request("audio.set_card_profile", {
                                card: cardBlock.cardInfo.name,
                                profile: profileChip.modelData.name
                            }, function(res, err) {
                                root.profileFeedback = err ? err : (profileChip.modelData.description || profileChip.modelData.name);
                                if (!err) root.refreshAudioCards();
                            })
                        }
                    }
                }
            }
        }
    }
}
