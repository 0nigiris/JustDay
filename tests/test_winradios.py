"""На Windows кнопка Bluetooth и Wi‑Fi открывала Параметры вместо меню в островке (30 нояб.).

Список сетей берётся из netsh, а его подписи переведены на язык системы — у друга Windows русская."""
from justday import winradios

NETSH_RU = """
Имя интерфейса : Беспроводная сеть
Сейчас видно 3 сетей.

SSID 1 : Дом
    Тип сети                : Инфраструктура
    Проверка подлинности    : WPA2-Personal
    Шифрование              : CCMP
    BSSID 1                 : aa:bb:cc:dd:ee:01
         Сигнал             : 91%

SSID 2 : Кафе
    Тип сети                : Инфраструктура
    Проверка подлинности    : Открытая
    Шифрование              : Нет
    BSSID 1                 : aa:bb:cc:dd:ee:02
         Сигнал             : 40%

SSID 3 : {}
    Тип сети                : Инфраструктура
    Проверка подлинности    : WPA2-Personal
""".format("")


def test_russian_netsh_gives_networks_with_lock_and_signal():
    nets = winradios.parse_networks(NETSH_RU)
    assert nets == [{"name": "Дом", "signal": 91, "lock": True}, {"name": "Кафе", "signal": 40, "lock": False}]


def test_bluetooth_device_tap_sends_to_settings_not_fails():
    """Подключить сопряжённое устройство Windows не даёт: лист должен открыть Параметры, а не «не получилось»."""
    assert winradios.main(["bt-up", "X"]) == {"ok": False, "need_settings": True}
