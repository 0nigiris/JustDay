"""Распорядок дня: очередь дел, которая сдвигается, а не ломается. И прокачка персонажа.

Он заказал план на каждый день (2 янв.) и сразу предупредил: «я человек непредсказуемый» — мама
попросит, надо поесть, съездить что-то отправить. Расписание по минутам от первого такого дела
превращается в список опозданий, и его бросают. Поэтому здесь время твёрдое только у того, что от
него не зависит: школа, кикбоксинг, сон. Остальное — очередь: каждое дело начинается, когда
закончилось прошлое, вставка («мама, 30 минут») сдвигает всё за ней, а то, что к отбою не влезло,
выпадает по важности, и видно, что именно выпало. День начинается, когда он проснулся, а не в 6:30.

Прокачка — тоже его просьба: минуты дела идут в опыт навыка, навыки растут уровнями.
"""
from __future__ import annotations

import datetime as dt
import json
import time
import tomllib
from pathlib import Path

from . import config

STATE = config.STATE_DIR / "day.json"
# Сутки начинаются не в полночь: в час ночи он ещё во вчерашнем дне.
CUTOFF_H = 5

SKILLS = {"sport": "Сила", "jp": "Японский", "en": "Английский", "de": "Немецкий", "draw": "Рисование",
          "money": "Заработок", "proj": "Проекты", "home": "Учёба", "read": "Чтение"}
# Что выпадает первым, если не влезло: 3 — раньше всех. Еда и сон не выпадают никогда.
PRIO = {"life": 1, "home": 1, "jp": 1, "sport": 1, "read": 2, "money": 2, "draw": 2, "en": 2, "rest": 2,
        "proj": 3, "de": 3}


def _p(text: str) -> list[dict]:
    """Строки «мин|вид|дело|заметка»; «!ЧЧ:ММ-ЧЧ:ММ|…» — твёрдое время, «=ЧЧ:ММ» — отбой."""
    out = []
    for ln in text.strip().splitlines():
        head, kind, name, *note = [x.strip() for x in ln.split("|")] + [""]
        b = {"kind": kind, "name": name, "note": note[0] if note else ""}
        if head.startswith("!"):
            a, z = head[1:].split("-")
            b |= {"fixed": a, "until": z}
        elif head.startswith("="):
            b |= {"bed": head[1:]}
        else:
            b |= {"min": int(head)}
        out.append(b)
    return out


# Сам распорядок — его, а не проекта: в нём школа и тренировки, поэтому он лежит у него в
# настройках, а не в репозитории. Нет файла — нет и распорядка: никому чужой день не навязывается.
FILE = config.CONFIG_DIR / "распорядок.txt"
DAYS = ["пн", "вт", "ср", "чт", "пт", "сб", "вс"]


def plans(path: Path | None = None) -> dict[str, list[dict]]:
    """Разделы «[пн]»…«[вс]» и «[ГГГГ-ММ-ДД]» — особые дни вроде каникул."""
    try:
        text = (path or FILE).read_text(encoding="utf-8")
    except OSError:
        return {}
    out, name, buf = {}, "", []
    for ln in [*text.splitlines(), "[]"]:
        ln = ln.strip()
        if ln.startswith("[") and ln.endswith("]"):
            if name and buf:
                out[name] = _p("\n".join(buf))
            name, buf = ln[1:-1].strip().lower(), []
        elif ln and not ln.startswith("#") and name:
            buf.append(ln)
    return out


def today(now: float | None = None) -> str:
    return (dt.datetime.fromtimestamp(now or time.time()) - dt.timedelta(hours=CUTOFF_H)).date().isoformat()


def template(day: str) -> list[dict]:
    got = plans()
    tpl = got.get(day) or got.get(DAYS[dt.date.fromisoformat(day).weekday()]) or []
    # Без отбоя раскладывать не до чего: считаем, что день кончается в 23:00.
    return tpl if any("bed" in b for b in tpl) else [*tpl, {"kind": "sleep", "name": "Сон", "note": "", "bed": "23:00"}]


def load(path: Path = STATE) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save(st: dict, path: Path = STATE) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(st, ensure_ascii=False), encoding="utf-8")


def _at(day: str, hhmm: str) -> float:
    """Время дня как отметка; то, что раньше CUTOFF_H, — уже следующие сутки (отбой в 00:30)."""
    h, m = map(int, hhmm.split(":"))
    d = dt.datetime.combine(dt.date.fromisoformat(day), dt.time(h, m))
    if h < CUTOFF_H:
        d += dt.timedelta(days=1)
    return d.timestamp()


def _hm(ts: float) -> str:
    return dt.datetime.fromtimestamp(ts).strftime("%H:%M")


def _today_state(st: dict, now: float) -> dict:
    day = today(now)
    if st.get("day") != day:
        _close_day(st)
        st.update(day=day, wake=0, anchor=0, done=[], skip=[], extra=[], told=[])
    return st


def _close_day(st: dict) -> None:
    """Вчерашний день закрыт: серия растёт, если сделано хотя бы 70% главного."""
    if not st.get("day"):
        return
    main = [i for i, b in enumerate(template(st["day"])) if "min" in b and PRIO.get(b["kind"]) == 1]
    got = [i for i in main if i in st.get("done", [])]
    st["streak"] = st.get("streak", 0) + 1 if main and len(got) >= 0.7 * len(main) else 0


def layout(st: dict, now: float) -> dict:
    """Разложить оставшееся от «сейчас»: твёрдое стоит, гибкое течёт вокруг, лишнее выпадает."""
    day, tpl = st["day"], template(st["day"])
    bed = next(_at(day, b["bed"]) for b in tpl if "bed" in b)
    gone = set(st["done"]) | set(st["skip"])
    # Пропущенная тренировка время больше не держит: в каникулы он на неё не пошёл, а японский
    # всё равно ждал окончания зала.
    fixed = [(i, _at(day, b["fixed"]), _at(day, b["until"])) for i, b in enumerate(tpl)
             if "fixed" in b and i not in gone]
    flex = [i for i, b in enumerate(tpl) if "min" in b and i not in gone]
    start = max(st["anchor"] or now, st["wake"] or 0)
    dropped: list[int] = []
    while True:
        rows, t = [], start
        cur_late = False
        for j, i in enumerate(flex):
            m = tpl[i]["min"] * 60
            for _, a, z in fixed:
                if t < z and t + m > a:
                    t = max(t, z)
            if j == 0 and t + m < now:   # первое дело просрочено: идёт, пока не отметит
                cur_late, m = True, now - t + 60
            rows.append({"i": i, "at": t, "end": t + m})
            t += m
        if t <= bed or not flex:
            break
        # Не влезло — выпадает самое неважное, из него самое позднее.
        worst = max(flex[1:] or flex, key=lambda i: (PRIO.get(tpl[i]["kind"], 2), i))
        if PRIO.get(tpl[worst]["kind"], 2) == 1:
            break
        flex.remove(worst)
        dropped.append(worst)
    for i, a, z in fixed:
        if i not in gone and z > now:
            rows.append({"i": i, "at": a, "end": z})
    rows.sort(key=lambda r: r["at"])
    return {"rows": rows, "bed": bed, "dropped": sorted(dropped), "late": cur_late}


GUIDES = Path(__file__).with_name("guides.toml")
MY_GUIDES = config.CONFIG_DIR / "подсказки.toml"


def guide(name: str, kind: str = "") -> dict | None:
    """Что именно делать в этом деле: шаги, советы, ссылки. «Немецкий, 45 минут» — не ответ в
    16:00: без первого шага дело не начинается. Его файл проверяется раньше нашего."""
    items: list[dict] = []
    for f in (MY_GUIDES, GUIDES):
        try:
            items += tomllib.loads(f.read_text(encoding="utf-8")).get("guide", [])
        except (OSError, tomllib.TOMLDecodeError):
            pass
    low = name.lower()
    hit = next((g for g in items if any(m.lower() in low for m in g.get("match", []))), None)
    hit = hit or next((g for g in items if not g.get("match") and g.get("kind") == kind), None)
    if not hit:
        return None
    return {k: hit[k] for k in ("what", "steps", "tips", "links") if hit.get(k)}


def _row(tpl: list[dict], r: dict) -> dict:
    b = tpl[r["i"]]
    return {"at": _hm(r["at"]), "end": _hm(r["end"]), "what": b["name"], "note": b["note"],
            "kind": b["kind"], "fixed": "fixed" in b}


def _find(tpl: list[dict], lay: dict, name: str) -> int | None:
    name = name.strip().lower()
    if name:
        for r in lay["rows"]:
            if name in tpl[r["i"]]["name"].lower():
                return r["i"]
        return None
    return lay["rows"][0]["i"] if lay["rows"] else None    # без имени — то, что идёт сейчас


def level(minutes: float) -> tuple[int, float]:
    """Уровень и доля пути до следующего. Каждый следующий дольше: 1→2 за 5 часов, 2→3 ещё за 10."""
    h, lv = minutes / 60, 1
    while h >= 5 * lv:
        h -= 5 * lv
        lv += 1
    return lv, h / (5 * lv)


def hero(st: dict) -> dict:
    xp = st.get("xp", {})
    skills = [{"skill": SKILLS[k], "level": level(xp.get(k, 0))[0],
               "hours": round(xp.get(k, 0) / 60, 1),
               "to_next": f"{round(level(xp.get(k, 0))[1] * 100)}%"} for k in SKILLS]
    total = sum(s["level"] for s in skills) - len(skills) + 1
    return {"level": total, "streak_days": st.get("streak", 0), "skills": skills}


def act(action: str = "", what: str = "", minutes: int = 0, now: float | None = None,
        path: Path = STATE, full: bool = False) -> dict:
    """now | woke | done | skip | add | hero. full — весь остаток дня с подсказками, для экранов:
    голосу и CLI хватает пяти дел, а подсказки раздули бы ответ Джарвиса в разы."""
    now = now or time.time()
    if not FILE.exists():
        return {"ok": False, "error": f"распорядка нет: напиши его в {FILE}"}
    st = _today_state(load(path), now)
    tpl = template(st["day"])
    # Посмотреть план — ещё не проснуться: Джарвис заглядывает в него и ночью. Подъём — это
    # «проснулся» или первое отмеченное дело.
    if action == "woke" or (not st["wake"] and action in ("done", "skip", "add")):
        st["wake"] = st["anchor"] = now
    out: dict = {"ok": True}
    lay = layout(st, now)
    if action in ("done", "skip"):
        i = _find(tpl, lay, what)
        if i is None:
            return {"ok": False, "error": f"в плане на сегодня нет «{what}»"}
        st[action].append(i)
        st["anchor"] = now
        b = tpl[i]
        out["marked"] = b["name"]
        if action == "done" and b["kind"] in SKILLS:
            xp = st.setdefault("xp", {})
            before = level(xp.get(b["kind"], 0))[0]
            xp[b["kind"]] = xp.get(b["kind"], 0) + (b.get("min") or 60)
            after = level(xp[b["kind"]])[0]
            out["xp"] = f"+{b.get('min') or 60} {SKILLS[b['kind']]}"
            if after > before:
                out["level_up"] = f"{SKILLS[b['kind']]}: уровень {after}"
    elif action == "add":
        mins = max(5, int(minutes or 30))
        st["extra"].append({"what": what or "дело вне плана", "min": mins, "at": now})
        st["anchor"] = max(st["anchor"] or now, now) + mins * 60
        out["added"] = f"{what or 'дело вне плана'}, {mins} мин: всё сдвинулось, продолжишь в {_hm(st['anchor'])}"
    save(st, path)
    if action == "hero":
        return {"ok": True, **hero(st)}
    lay = layout(st, now)
    rows = [_row(tpl, r) for r in lay["rows"]]
    if full:
        for r in rows:
            if g := guide(r["what"], r["kind"]):
                r["guide"] = g
    out.update(day=st["day"], now=rows[0] if rows else None, late=lay["late"], next=rows[1:] if full else rows[1:6],
               bed=_hm(lay["bed"]), dropped=[tpl[i]["name"] for i in lay["dropped"]],
               done=len(st["done"]), streak_days=st.get("streak", 0))
    return out


def tick(now: float | None = None, path: Path = STATE) -> list[str]:
    """Раз в минуту из демона: что сказать ему сейчас. Каждое дело объявляется один раз."""
    now = now or time.time()
    if not FILE.exists():
        return []
    st = _today_state(load(path), now)
    tpl = template(st["day"])
    if not st["wake"]:
        # Не сказал «проснулся» — считаем, что встал по будильнику. В особый день (каникулы)
        # будильника нет, но он просил гнать его с утра: с 7:00 напоминания идут всё равно.
        first = _at(st["day"], "07:00" if st["day"] in plans() else "06:30")
        if now < first:
            return []
        st["wake"] = st["anchor"] = first
    lay = layout(st, now)
    say = []
    for r in lay["rows"]:
        b, key = tpl[r["i"]], str(r["i"])
        lead = 15 * 60 if "fixed" in b and b["kind"] == "sport" else 0
        if lay["late"] and r is lay["rows"][0]:
            continue     # о просроченном скажет строка ниже, а не «пора»
        if r["at"] - lead <= now < r["end"] and key not in st["told"]:
            st["told"].append(key)
            mins = round((r["end"] - r["at"]) / 60)
            head = f"Через 15 минут выходить: {b['name']}." if lead and now < r["at"] else f"Пора: {b['name']}, {mins} мин."
            say.append(head + (f" {b['note'].capitalize()}." if b["note"] else ""))
            break
    if lay["rows"] and lay["late"]:
        b, key = tpl[lay["rows"][0]["i"]], f"late{lay['rows'][0]['i']}"
        if key not in st["told"] and b["kind"] not in ("life", "rest"):
            st["told"].append(key)
            say.append(f"«{b['name']}» уже должно было закончиться. Сделал? Скажи «сделал» или «пропусти».")
    if now >= lay["bed"] - 15 * 60 and "bed" not in st["told"]:
        st["told"].append("bed")
        say.append(f"Через 15 минут сон ({_hm(lay['bed'])}). Экран гаси.")
    save(st, path)
    return say
