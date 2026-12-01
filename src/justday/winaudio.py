"""Звук, плеер, ссылки и блокировка на Windows теми же командами, что на Linux.

Голосовые команды и демон говорят `wpctl set-volume …` и `playerctl next`; на Windows этих программ
нет, и «громче» молча не работало. Вместо того чтобы учить каждый вызов двум системам, здесь
переводятся сами команды: громкость — через pycaw (Core Audio), плеер — мультимедийными клавишами,
которые слушает любой плеер Windows (Spotify, браузер, «Медиаплеер»)."""
from __future__ import annotations

import subprocess

# Виртуальные мультимедийные клавиши Windows.
# ponytail: play и pause обе жмут «играть/пауза» — без SMTC не узнать, играет ли сейчас; SMTC, если
# «пауза» начнёт включать музыку.
KEYS = {"play-pause": 0xB3, "play": 0xB3, "pause": 0xB3, "next": 0xB0, "previous": 0xB1, "stop": 0xB2}


def _endpoint():
    from pycaw.pycaw import AudioUtilities

    return AudioUtilities.GetSpeakers().EndpointVolume


def outputs() -> list[dict]:
    """Куда можно вывести звук: [{id, name, on}] — только подключённые устройства."""
    from pycaw.pycaw import AudioUtilities

    devs = AudioUtilities.GetAllDevices(0, 1)  # 0 = eRender (вывод), 1 = DEVICE_STATE_ACTIVE
    if not devs:
        return []
    now = AudioUtilities.GetDeviceEnumerator().GetDefaultAudioEndpoint(0, 1).GetId()
    return [{"id": d.id, "name": d.FriendlyName or "Выход", "on": d.id == now} for d in devs]


def set_output(dev: str) -> None:
    """Все три роли сразу: иначе музыка уходила бы в наушники, а звонок оставался в колонках."""
    from pycaw.constants import ERole
    from pycaw.pycaw import AudioUtilities

    AudioUtilities.SetDefaultDevice(dev, [ERole.eConsole, ERole.eMultimedia, ERole.eCommunications])


def volume_value(cur: float, arg: str) -> float:
    """`50%`, `10%+`, `10%-` (как у wpctl) → новая громкость 0..1."""
    if arg.endswith(("%+", "%-")):
        step = float(arg[:-2]) / 100
        new = cur + step if arg[-1] == "+" else cur - step
    else:
        new = float(arg.rstrip("%")) / 100
    return max(0.0, min(1.0, new))


def run(cmd: tuple[str, ...] | list[str]) -> bool:
    """Выполнить `wpctl`/`playerctl`/`xdg-open`/`loginctl lock-session` по-виндовски. False — не вышло или такой команды нет."""
    try:
        if cmd[0] == "wpctl":  # COM живёт по потокам, а демон зовёт нас и из исполнителя
            import contextlib

            import comtypes

            with contextlib.suppress(OSError):
                comtypes.CoInitialize()
        if cmd[0] == "xdg-open":  # «открой ютуб» из быстрого пути
            import os

            # .md и .toml на чистой Windows открыть нечем — вместо файла выскакивало «Чем открыть?».
            if "://" not in cmd[1] and cmd[1].lower().endswith((".md", ".toml", ".log", ".jsonl")):
                subprocess.Popen(["notepad.exe", cmd[1]])
            else:
                os.startfile(cmd[1])
            return True
        if tuple(cmd) == ("loginctl", "lock-session"):  # «заблокируй экран»
            import ctypes

            return bool(ctypes.windll.user32.LockWorkStation())
        if cmd[0] == "playerctl" and cmd[-1] in KEYS:
            import ctypes

            vk = KEYS[cmd[-1]]
            ctypes.windll.user32.keybd_event(vk, 0, 0, 0)
            ctypes.windll.user32.keybd_event(vk, 0, 2, 0)  # 2 = KEYEVENTF_KEYUP
            return True
        if cmd[0] == "wpctl":
            args = list(cmd[1:])
            if "-l" in args:  # предел громкости и его значение: на Windows выше 100% и так нельзя
                del args[args.index("-l"):args.index("-l") + 2]
            args = [a for a in args if not a.startswith("@")]
            if args[0] == "set-default":
                set_output(args[1])
                return True
            ep = _endpoint()
            if args[0] == "set-volume":
                ep.SetMasterVolumeLevelScalar(volume_value(ep.GetMasterVolumeLevelScalar(), args[-1]), None)
                return True
            if args[0] == "set-mute":
                on = not ep.GetMute() if args[-1] == "toggle" else args[-1] == "1"
                ep.SetMute(int(on), None)
                return True
    except Exception:
        return False
    return False


if __name__ == "__main__":
    assert volume_value(0.5, "10%+") == 0.6
    assert volume_value(0.95, "10%+") == 1.0
    assert volume_value(0.05, "10%-") == 0.0
    assert volume_value(0.3, "40%") == 0.4
    print("ok")
