"""Speech-to-text with faster-whisper (CTranslate2). GPU if available, CPU fallback."""
from __future__ import annotations

import ctypes
import glob
import logging
import os
import re
import threading
import time

import numpy as np

from . import config, parts

# На Windows речь едет внутри JustDay.exe; облачный Whisper (Groq) — только если её там нет:
# иначе каждое слово в комнате уходило бы наружу, а без ключа микрофон молчал бы вовсе.
CLOUD = config.WINDOWS and not parts.have("speech")

log = logging.getLogger("justday.stt")


def _preload_cuda_libs() -> None:
    """CTranslate2 needs cuBLAS/cuDNN 12; we ship them as pip wheels, so load them explicitly."""
    try:
        import nvidia.cublas
        import nvidia.cudnn
    except ImportError:
        return
    for mod in (nvidia.cublas, nvidia.cudnn):
        for so in sorted(glob.glob(os.path.join(next(iter(mod.__path__)), "lib", "*.so*"))):
            try:
                ctypes.CDLL(so, mode=ctypes.RTLD_GLOBAL)
            except OSError:
                pass


# Видеокарта ушла из-под модели: сон машины, сброс драйвера, нехватка памяти. Модель после этого
# мертва, но держится в self._model, и каждая следующая фраза падала той же ошибкой до рестарта (Р-13).
GPU_GONE = re.compile(r"cuda|cublas|cudnn|out of memory|invalid device|device-side", re.I)

HALLUCINATION = re.compile(
    r"субтитры\s+(сделал|создавал|подготовил|делал|созданы)|dimatorzok|диматорзок|редактор субтитров|корректор субтитров|"
    r"^\W*(продолжение следует|спасибо за просмотр|подписывайтесь на канал)\W*$|amara\.org", re.I)


def trim() -> None:
    """Вернуть системе страницы, которые питон уже отдал, а распределитель придержал.

    Без этого в `ps` ничего не меняется: память «освобождена» внутри процесса и снаружи не видна.
    """
    import ctypes

    try:
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except (OSError, AttributeError):
        pass


class STT:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self._model = None
        self._lock = threading.Lock()  # the startup preload and the first phrase must not load it twice
        self.last_use = time.monotonic()

    def load(self):
        self.last_use = time.monotonic()
        if CLOUD:  # распознаёт облако (freellm.transcribe), грузить нечего
            return None
        if self._model is not None:
            return self._model
        with self._lock:
            if self._model is None:
                self._model = self._load()
                # Пока модель ехала с диска на видеокарту, она успела побывать в оперативной
                # памяти целиком. На видеокарте она уже есть, а распределитель держит освободившиеся
                # страницы за собой — и в `ps` у демона стоит лишний гигабайт, которым никто не
                # пользуется. Один вызов после загрузки, не в горячем пути.
                trim()
        return self._model

    def unload(self) -> bool:
        """Отпустить модель и видеопамять под ней. True — было что отпускать.

        Слушать всё время и держать под это гигабайт видеопамяти — разные вещи. Пока в комнате
        молчат, распознавать нечего, а память нужна игре или монтажу. Возврат стоит около трёх
        секунд, и демон прячет их: модель поднимается, как только нажали «говорить», — то есть
        пока человек ещё договаривает фразу.
        """
        import gc

        # На Windows деструктор модели CTranslate2 виснет, держа GIL, и с ним вставал весь демон:
        # через 15 минут тишины не отвечали ни островок, ни `justday status` (faster-whisper#71).
        # Там модель живёт на процессоре и стоит полгигабайта памяти, а не видеопамять игры, — держим.
        if config.WINDOWS:
            return False
        with self._lock:
            if self._model is None:
                return False
            self._model = None
        gc.collect()
        trim()
        return True

    def idle_unload(self, minutes: float) -> bool:
        """Отпустить, если молчали дольше положенного. 0 — держать всегда."""
        if minutes <= 0 or self._model is None or time.monotonic() - self.last_use < minutes * 60:
            return False
        return self.unload()

    def warm(self) -> None:
        """Поднять модель заранее, в стороне от разговора."""
        if self._model is None:
            threading.Thread(target=self.load, daemon=True).start()

    def _load(self):
        from faster_whisper import WhisperModel
        from faster_whisper.utils import download_model

        t = time.monotonic()
        name = self.cfg["model"]
        if not os.path.isdir(name):
            try:  # once downloaded, no round trip to Hugging Face on every start (and it works offline)
                name = download_model(name, local_files_only=True)
            except Exception:
                name = download_model(name)

        def make(device: str, compute_type: str):
            return WhisperModel(name, device=device, compute_type=compute_type)

        model = None
        if self.cfg["device"] == "cuda":
            _preload_cuda_libs()
            try:
                model = make("cuda", self.cfg["compute_type"])
            except Exception as e:  # no GPU / driver problem → CPU
                log.warning("CUDA whisper failed (%s), falling back to CPU", e)
        if model is None:
            model = make("cpu", "int8")
        log.info("whisper %s loaded in %.1fs", self.cfg["model"], time.monotonic() - t)
        return model

    vocabulary = ""  # set by the daemon: base prompt + names the user actually says (contacts, apps, assistant)

    def _run(self, audio: np.ndarray, **kw) -> list:
        """Распознать, а если видеокарта пропала — отпустить мёртвую модель и попробовать ещё раз.

        Сегменты отдаются лениво, и ошибка CUDA вылетает при их чтении, поэтому читаем здесь же."""
        try:
            return list(self.load().transcribe(audio, **kw)[0])
        except RuntimeError as e:
            if not GPU_GONE.search(str(e)):
                raise
            log.warning("whisper lost the GPU (%s): reloading", e)
            self.unload()
            return list(self.load().transcribe(audio, **kw)[0])

    def transcribe_head(self, pcm16: np.ndarray) -> tuple[str, list[tuple[str, float]], float]:
        """The first second or two of a phrase, to hear whether it starts with the assistant's name.
        No prompt on purpose: with the names as a prompt Whisper "hears" them in any unclear speech.
        Returns (text, [(word, probability)…], highest no-speech probability)."""
        if CLOUD:
            return self.transcribe(pcm16), [], 0.0
        segments = self._run(pcm16.astype(np.float32) / 32768.0, language=self.cfg["language"] or None,
                             beam_size=1, condition_on_previous_text=False, word_timestamps=True)
        words = [(w.word.strip(), float(w.probability)) for seg in segments for w in (seg.words or [])]
        no_speech = max((float(seg.no_speech_prob) for seg in segments), default=1.0)
        return " ".join(seg.text.strip() for seg in segments).strip(), words, no_speech

    def transcribe(self, pcm16: np.ndarray) -> str:
        if CLOUD:
            from . import freellm

            text = freellm.transcribe(pcm16, language=self.cfg["language"] or "ru")
            return "" if not text.strip(" .!?") or HALLUCINATION.search(text) else text
        audio = pcm16.astype(np.float32) / 32768.0
        segments = self._run(
            audio,
            language=self.cfg["language"] or None,
            # Жадный поиск (1) ошибается на редких словах и именах; луч в 5 на видеокарте стоит доли
            # секунды на короткой фразе. Голова фразы (transcribe_head) остаётся жадной: ей важна скорость.
            beam_size=int(self.cfg.get("beam_size") or 5),
            vad_filter=True,
            initial_prompt=self.vocabulary or self.cfg.get("initial_prompt") or None,
            condition_on_previous_text=False,
        )
        text = " ".join(s.text.strip() for s in segments).strip()
        # Whisper hallucinates YouTube-subtitle credits and outros on near-silence
        if not text.strip(" .!?") or HALLUCINATION.search(text):
            return ""
        return text
