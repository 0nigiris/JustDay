"""Копирование и перенос файлов — для лотка.

Dolphin, браузеры и прочие программы KDE рассказывают о долгой работе плазме: заводят у неё «вид задачи»
(`org.kde.JobViewServerV2.requestView`) и шлют в него проценты. Имя на шине занято плазмой, и забирать его
нельзя — её собственные уведомления умерли бы. Поэтому слушаем со стороны, как и уведомления: `busctl monitor`
отдаёт каждое сообщение строкой JSON, а этот разборщик складывает из них список.

Отменить копирование отсюда нельзя: сигнал отмены программа принимает только от хозяина имени, то есть плазмы.
"""
from __future__ import annotations

import os
import time
from urllib.parse import unquote, urlparse

PATHS = "/org/kde/notificationmanager/jobs"
MATCHES = (f"type='method_call',path_namespace='{PATHS}'",
           "type='method_call',interface='org.kde.JobViewServerV2',member='requestView'",
           "type='method_call',interface='org.kde.JobViewServer',member='requestView'")
COMMAND = ("busctl", "--user", "monitor", "--json=short", *(f"--match={m}" for m in MATCHES))

# Ошибка 1 у KIO — «человек отменил сам» (KIO::ERR_USER_CANCELED): это не сбой, и красным её не красим.
CANCELLED = 1
DONE_FOR = 4.0   # столько секунд законченное видно в лотке: галочку надо успеть заметить


def _name(text: object) -> str:
    """Последняя часть пути или адреса: в подсказку лотка путь целиком не влезает."""
    s = str(text or "").strip()
    if s.startswith("file:") or "://" in s:
        s = unquote(urlparse(s).path) or s
    return os.path.basename(s.rstrip("/")) or s


def folder_of(dest: str) -> str:
    """Папка, в которую идёт перенос. Только папка: адрес прислала чужая программа, и открыть по нему файл
    значило бы запустить его."""
    url = urlparse(dest)
    if url.scheme not in ("", "file") or not url.path.startswith("/"):
        return ""
    path = unquote(url.path)
    folder = path if os.path.isdir(path) else os.path.dirname(path)
    return folder if os.path.isdir(folder) else ""


class FileJobs:
    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._apps: dict[str, str] = {}     # отправитель → программа, по последнему requestView
        self.items: dict[str, dict] = {}    # путь вида задачи → что о ней известно

    def feed(self, msg: dict) -> bool:
        """Одно сообщение шины. True — в списке что-то поменялось."""
        member, path, sender = msg.get("member"), str(msg.get("path") or ""), str(msg.get("sender") or "")
        data = (msg.get("payload") or {}).get("data") or []
        if member == "requestView":
            self._apps[sender] = str(data[0]) if data else ""
            return False
        if not path.startswith(PATHS + "/"):
            return False
        if member == "terminate":
            return self._finish(path, data)
        if member == "update":
            got = {k: v.get("data") for k, v in data[0].items() if isinstance(v, dict)} if data else {}
        else:
            got = self._old(str(member), data)
        if not got:
            return False
        job = self.items.get(path)
        if job is None or job["sender"] != sender or "ended" in job:
            # Плазму перезапустили — нумерация видов пошла сначала, и по старому пути пришла новая задача.
            job = self.items[path] = {"sender": sender, "app": self._apps.get(sender, ""), "started": time.time()}
        job.update({k: v for k, v in got.items() if k not in ("sender", "app", "started", "ended")})
        return True

    @staticmethod
    def _old(member: str, data: list) -> dict:
        """Прежний вид протокола (JobViewV2): по одному полю на вызов. Им говорят программы на KF5."""
        if not data:
            return {}
        if member in ("setTotalAmount", "setProcessedAmount") and len(data) > 1:
            return {("total" if member == "setTotalAmount" else "processed") + str(data[1]).capitalize(): data[0]}
        if member == "setDescriptionField" and len(data) > 2:
            return {f"descriptionValue{int(data[0]) + 1}": data[2]}
        if member == "setDestUrl":
            return {"destUrl": data[0].get("data") if isinstance(data[0], dict) else data[0]}
        key = {"setPercent": "percent", "setSpeed": "speed", "setInfoMessage": "title",
               "setSuspended": "suspended"}.get(member)
        return {key: data[0]} if key else {}

    def _finish(self, path: str, data: list) -> bool:
        job = self.items.get(path)
        if job is None or "ended" in job:
            return False
        code = data[0] if data and isinstance(data[0], int) else 0
        error = str(data[1] if len(data) > 1 else data[0] if data and isinstance(data[0], str) else "")
        if code == CANCELLED:
            del self.items[path]
            return True
        job.update(ended=self._clock(), failed=bool(code or error), error=error)
        return True

    def drop_senders(self, gone: set[str]) -> bool:
        """Программа упала посреди копирования и `terminate` не прислала: её задачи больше нет."""
        dead = [p for p, j in self.items.items() if j["sender"] in gone and "ended" not in j]
        for p in dead:
            del self.items[p]
        return bool(dead)

    def expire(self) -> bool:
        now = self._clock()
        old = [p for p, j in self.items.items() if "ended" in j and now - j["ended"] >= DONE_FOR]
        for p in old:
            del self.items[p]
        return bool(old)

    def senders(self) -> set[str]:
        return {j["sender"] for j in self.items.values() if "ended" not in j}

    def state(self) -> list[dict]:
        out = []
        for path, j in self.items.items():
            total, done = int(j.get("totalBytes") or 0), int(j.get("processedBytes") or 0)
            speed = int(j.get("speed") or 0)
            percent = int(j.get("percent") or (done * 100 // total if total else 0))
            finished = "ended" in j
            out.append({
                "id": path.rsplit("/", 1)[-1], "title": str(j.get("title") or ""), "app": j["app"],
                "what": _name(j.get("descriptionValue1")), "to": _name(j.get("destUrl") or j.get("descriptionValue2")),
                "dest": str(j.get("destUrl") or ""),
                "percent": 100 if finished and not j["failed"] else max(0, min(100, percent)),
                "known": bool(j.get("percent") or total),   # без размера кольцо не врёт нулём, а бежит
                "done": done, "total": total, "speed": speed,
                "left": max(0, total - done) // speed if speed and total else 0,
                "files": int(j.get("totalFiles") or 0), "files_done": int(j.get("processedFiles") or 0),
                "state": ("error" if j["failed"] else "done") if finished else "paused" if j.get("suspended") else "run",
                "error": str(j.get("error") or "") if finished else "",
            })
        return out
