"""Профили: несколько человек под одним пользователем системы."""
import os
import subprocess
import sys


def _dirs(tmp_path, profile=None):
    env = {**os.environ, "XDG_CONFIG_HOME": str(tmp_path / "c"), "XDG_DATA_HOME": str(tmp_path / "d"),
           "XDG_STATE_HOME": str(tmp_path / "s")}
    env.pop("JUSTDAY_PROFILE", None)
    if profile is not None:
        env["JUSTDAY_PROFILE"] = profile
    out = subprocess.run([sys.executable, "-c", "from justday import config as c; print(c.CONFIG_DIR, c.STATE_DIR, "
                          "c.DATA_DIR, c.MODELS_DIR, c.SHARED_STATE, sep='|')"],
                         env=env, capture_output=True, text=True, check=True).stdout.strip().split("|")
    return dict(zip(["config", "state", "data", "models", "shared_state"], out))


def test_его_данные_остались_на_месте_а_второй_человек_их_не_видит(tmp_path):
    """Основной профиль — прежние папки: после обновления его память, вкус и настройки не должны
    «пропасть» из-за переезда. Профиль «проверка» начинает с нуля (чистая установка), но модели
    общие: качать их на каждого человека заново — гигабайты впустую."""
    main = _dirs(tmp_path)
    assert main["config"].endswith("c/justday") and main["state"].endswith("s/justday")
    test = _dirs(tmp_path, "проверка")
    for k in ("config", "state", "data"):
        assert test[k] != main[k] and test[k].endswith("justday-profiles/проверка"), k
    assert test["models"] == main["models"] and test["shared_state"] == main["state"]
    assert _dirs(tmp_path, "основной")["config"] == main["config"]
    (tmp_path / "c").mkdir(exist_ok=True)
    (tmp_path / "c" / "justday-profile").write_text("проверка\n")  # файл вне папок — переживает удаление программы
    assert _dirs(tmp_path)["config"] == test["config"]
