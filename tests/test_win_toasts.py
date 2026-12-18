"""На Windows уведомления чужих программ не доходили до островка: слушать их можно только из
упакованного приложения. Теперь читаем базу уведомлений Windows — проверяем разбор её записей."""
import sqlite3

from justday import notifications as n

TOAST = b'<toast launch="x"><visual><binding template="ToastGeneric"><text>Mama</text><text>Kupi hleb</text></binding></visual></toast>'


def test_toast_from_telegram_reads_as_message():
    got = n.parse_toast("Telegram.TelegramDesktop", TOAST)
    assert got == {"app": "TelegramDesktop", "icon": "", "desktop": "", "summary": "Mama", "body": "Kupi hleb"}


def test_app_names_from_aumid_and_exe():
    assert n.toast_app("Microsoft.WindowsTerminal_8wekyb3d8bbwe!App") == "WindowsTerminal"
    assert n.toast_app(r"C:\Program Files\Google\Chrome\Application\chrome.exe") == "chrome"


def test_tiles_and_garbage_are_not_notifications():
    assert n.parse_toast("x", b"<tile><visual><binding><text>23C</text></binding></visual></tile>") is None
    assert n.parse_toast("x", b"not xml") is None


def test_old_toasts_are_not_replayed_and_new_ones_come(tmp_path, monkeypatch):
    db = tmp_path / "Microsoft/Windows/Notifications/wpndatabase.db"
    db.parent.mkdir(parents=True)
    c = sqlite3.connect(db)
    c.execute("create table NotificationHandler(RecordId integer primary key, PrimaryId text)")
    c.execute("create table Notification([Order] integer primary key, HandlerId int, Type text, Payload blob)")
    c.execute("insert into NotificationHandler values (1, 'Telegram.TelegramDesktop'), (2, 'JustDay')")
    c.execute("insert into Notification values (1, 1, 'toast', ?)", (TOAST,))
    c.commit()
    monkeypatch.setattr(n.os.path, "expandvars", lambda p: str(tmp_path / p.split("%\\", 1)[1].replace("\\", "/")))
    last, got = n.windows_toasts(-1)
    assert (last, got) == (1, [])
    c.execute("insert into Notification values (2, 1, 'toast', ?), (3, 2, 'toast', ?)", (TOAST, TOAST))
    c.commit()
    last, got = n.windows_toasts(last)
    assert last == 3 and [x["summary"] for x in got] == ["Mama"]
