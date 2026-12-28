// Снег новогодней темы (28.12: «новогоднюю со снежинками»). Кладётся в карточку под содержимое.
// Хлопья редкие и мелкие: это настроение, а не метель поверх текста. Анимации выключены — снег
// просто лежит точками на своих местах, без движения.
pragma ComponentBehavior: Bound
import QtQuick

Item {
    id: snow
    visible: JD.theme === "winter"
    clip: true
    anchors.fill: parent

    Repeater {
        model: snow.visible ? 26 : 0
        Rectangle {
            id: flake
            required property int index
            // Детерминированный «случай»: на перезапуске хлопья встают туда же, без мельтешения.
            readonly property real seed: ((index * 7919) % 1000) / 1000
            readonly property real size: 2 + (index % 3)
            width: size; height: size; radius: size / 2
            color: "#ffffff"
            opacity: 0.18 + 0.22 * seed
            x: seed * snow.width
            y: ((index * 3571) % 1000) / 1000 * snow.height

            NumberAnimation on y {
                running: JD.animOn && snow.visible
                loops: Animation.Infinite
                from: -flake.size
                to: snow.height + flake.size
                duration: 9000 + flake.seed * 9000
            }
            SequentialAnimation on x {
                running: JD.animOn && snow.visible
                loops: Animation.Infinite
                NumberAnimation { to: flake.seed * snow.width + 14; duration: 2600 + flake.seed * 1800; easing.type: Easing.InOutSine }
                NumberAnimation { to: flake.seed * snow.width - 14; duration: 2600 + flake.seed * 1800; easing.type: Easing.InOutSine }
            }
        }
    }
}
