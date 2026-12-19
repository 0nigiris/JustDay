"""Файлы копировались, плазма показывала проценты в своём лотке, а наш лоток молчал. Сообщения ниже сняты
с настоящей шины (`busctl --user monitor --json=short`)."""
from justday import filejobs

VIEW = filejobs.PATHS + "/JobView_3"


def msg(member: str, data: list, sender: str = ":1.7", path: str = VIEW) -> dict:
    return {"sender": sender, "path": path, "member": member, "payload": {"data": data}}


def update(**kw) -> dict:
    return msg("update", [{k: {"type": "x", "data": v} for k, v in kw.items()}])


def test_copy_is_visible_from_start_to_finish() -> None:
    now = [0.0]
    jobs = filejobs.FileJobs(clock=lambda: now[0])
    jobs.feed(msg("requestView", ["org.kde.dolphin", 3, {}], path="/JobViewServer"))
    assert jobs.state() == []
    assert jobs.feed(update(title="Копирование", descriptionValue1="/mnt/Кино/фильм.mkv",
                            destUrl="file:///home/a/%D0%92%D0%B8%D0%B4%D0%B5%D0%BE", totalBytes=4000, processedBytes=0))
    jobs.feed(update(processedBytes=1000, speed=100))
    got = jobs.state()[0]
    assert (got["what"], got["to"], got["percent"], got["left"], got["state"]) == ("фильм.mkv", "Видео", 25, 30, "run")
    assert got["app"] == "org.kde.dolphin"
    jobs.feed(msg("terminate", [0, "", {}]))
    assert (jobs.state()[0]["state"], jobs.state()[0]["percent"]) == ("done", 100)
    assert not jobs.expire()
    now[0] = filejobs.DONE_FOR
    assert jobs.expire() and jobs.state() == []


def test_failure_is_not_shown_as_done_and_cancel_is_not_a_failure() -> None:
    jobs = filejobs.FileJobs()
    jobs.feed(update(percent=40))
    jobs.feed(msg("terminate", [111, "Нет места", {}]))
    assert (jobs.state()[0]["state"], jobs.state()[0]["error"]) == ("error", "Нет места")
    jobs.feed(update(percent=10))   # тот же путь занят новой задачей
    assert jobs.state()[0]["state"] == "run"
    jobs.feed(msg("terminate", [filejobs.CANCELLED, "", {}]))
    assert jobs.state() == []


def test_crashed_program_does_not_leave_a_ring_forever() -> None:
    jobs = filejobs.FileJobs()
    jobs.feed(update(percent=40))
    assert not jobs.drop_senders({":1.99"})
    assert jobs.drop_senders({":1.7"}) and jobs.state() == []


def test_old_programs_speak_one_field_at_a_time() -> None:
    jobs = filejobs.FileJobs()
    jobs.feed(msg("setTotalAmount", [2000, "bytes"]))
    jobs.feed(msg("setProcessedAmount", [500, "bytes"]))
    assert jobs.state()[0]["percent"] == 25
    jobs.feed(msg("terminate", [""]))
    assert jobs.state()[0]["state"] == "done"


def test_click_opens_only_a_folder(tmp_path) -> None:
    """Адрес присылает чужая программа: открыть по нему файл значило бы запустить его."""
    script = tmp_path / "x.desktop"
    script.write_text("")
    assert filejobs.folder_of(script.as_uri()) == str(tmp_path)
    assert filejobs.folder_of(tmp_path.as_uri()) == str(tmp_path)
    assert filejobs.folder_of("https://example.com/a") == "" == filejobs.folder_of("")
