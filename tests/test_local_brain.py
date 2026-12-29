"""«Запусти локальную нейросеть» (29 дек.): своя нецензурная модель на видеокарте. Без отдельной
фразы просьба уходила облачной модели, а роутер на следующей реплике сажал обратно на Claude."""
import asyncio
from pathlib import Path

from test_ask_smarter import _D

from justday import dispatch, manage


def test_his_words_switch_local_on_and_off_and_nothing_else_does():
    assert dispatch.asked_local("Джарвис, запусти локальную нейросеть") is True
    assert dispatch.asked_local("включи нецензурную нейросеть") is True
    assert dispatch.asked_local("выключи локальную нейросеть") is False
    assert dispatch.asked_local("вернись на клод") is False
    for other in ("включи музыку", "какая локальная модель лучше?", "запусти дискорд"):
        assert dispatch.asked_local(other) is None, other


def test_local_model_holds_until_he_says_back(monkeypatch):
    monkeypatch.setattr(manage, "local_models", lambda: ["qwen3:0.6b", "my-ai"])
    monkeypatch.setattr(manage, "ready_local", lambda m: m)
    d = _D()
    d.cfg["brain"]["tiny_model"] = "qwen3:0.6b"
    d._fell_back_at = 0.0
    assert "my-ai" in asyncio.run(d.local_mode(True))      # крошечная — не «своя нейросеть»
    asyncio.run(d._pick_model("а теперь открой браузер"))
    assert (d.cfg["brain"]["provider"], d.cfg["brain"]["model"]) == ("ollama", "my-ai")
    asyncio.run(d.local_mode(False))
    assert (d.cfg["brain"]["provider"], d.cfg["brain"]["model"]) == ("claude", "haiku")


def test_hugging_face_qwen35_gets_the_builtin_renderer(monkeypatch):
    """Своя модель с Hugging Face падала у Claude Code: «System message must be at the beginning»."""
    import io
    import json

    made = []

    def urlopen(req, timeout=0):
        name = json.loads(req.data)["model"]
        if name.endswith("-justday"):
            raise OSError("нет такой")
        return io.StringIO(json.dumps({"details": {"family": "qwen35"},
                                       "modelfile": "FROM /blobs/a\nTEMPLATE {{ x }}\nPARAMETER num_ctx 32768\n"}))

    def run(cmd, **kw):
        made.append((cmd[2], Path(cmd[4]).read_text()))
        return type("P", (), {"returncode": 0})()

    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    monkeypatch.setattr(manage.subprocess, "run", run)
    assert manage.ready_local("hf.co/x/Qwen3.5-9B-GGUF:Q4_K_M") == "qwen3.5-9b-gguf-q4_k_m-justday"
    assert "RENDERER qwen3.5" in made[0][1] and "num_ctx 32768" in made[0][1] and "{{ x }}" not in made[0][1]
