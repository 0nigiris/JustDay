"""Управление ПК."""

from __future__ import annotations

import time
from collections.abc import AsyncIterator
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query, Request, Response
from fastapi import Path as PathParam
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from remo32_controller.auth.dependencies import Session
from remo32_controller.devices import DeviceRegistry
from remo32_core.errors import ActionInvalidError
from remo32_core.http import RequestId
from remo32_core.log import get_logger
from remo32_core.models import (
    ActionDescriptor,
    ActionEditorState,
    ActionResult,
    ApiResponse,
    ApprovalInfo,
    ApprovalList,
    FileListing,
    PcSummary,
    SystemStats,
)

log = get_logger("controller.api.pcs")

router = APIRouter(prefix="/api/pcs", tags=["ПК"])


class WakeResult(BaseModel):
    mac_address: str
    attempts: list[dict[str, Any]]


def _registry(request: Request) -> DeviceRegistry:
    registry: DeviceRegistry = request.app.state.devices
    return registry


@router.get("", response_model=ApiResponse[list[PcSummary]])
async def list_pcs(
    request: Request, _session: Session, request_id: RequestId
) -> ApiResponse[list[PcSummary]]:
    """Все зарегистрированные ПК с последним известным состоянием.

    Ответ приходит мгновенно даже если все ПК выключены: контроллер
    отдаёт то, что знает из фонового опроса, и не ходит по сети синхронно.
    """
    return ApiResponse[list[PcSummary]].success(_registry(request).summaries(), request_id)


@router.get("/{pc_id}", response_model=ApiResponse[PcSummary])
async def get_pc(
    pc_id: str, request: Request, _session: Session, request_id: RequestId
) -> ApiResponse[PcSummary]:
    return ApiResponse[PcSummary].success(_registry(request).summary(pc_id), request_id)


@router.get("/{pc_id}/stats", response_model=ApiResponse[SystemStats])
async def get_stats(
    pc_id: str, request: Request, _session: Session, request_id: RequestId
) -> ApiResponse[SystemStats]:
    """Свежая статистика: запрашивается у агента прямо сейчас."""
    return ApiResponse[SystemStats].success(await _registry(request).stats(pc_id), request_id)


@router.post("/{pc_id}/wake", response_model=ApiResponse[WakeResult])
async def wake(
    pc_id: str, request: Request, _session: Session, request_id: RequestId
) -> ApiResponse[WakeResult]:
    """Пробуждение по сети.

    Контроллер пробует оба доступных пути — собственный magic packet и
    команду ESP32 — и сообщает, что из этого сработало.
    """
    result = await _registry(request).wake(pc_id)
    return ApiResponse[WakeResult].success(WakeResult.model_validate(result), request_id)


@router.post("/{pc_id}/shutdown", response_model=ApiResponse[ActionResult])
async def shutdown(
    pc_id: str, request: Request, _session: Session, request_id: RequestId
) -> ApiResponse[ActionResult]:
    """Корректное выключение через агент."""
    return ApiResponse[ActionResult].success(await _registry(request).shutdown(pc_id), request_id)


@router.post("/{pc_id}/restart", response_model=ApiResponse[ActionResult])
async def restart(
    pc_id: str, request: Request, _session: Session, request_id: RequestId
) -> ApiResponse[ActionResult]:
    return ApiResponse[ActionResult].success(await _registry(request).restart(pc_id), request_id)


@router.get("/{pc_id}/actions", response_model=ApiResponse[list[ActionDescriptor]])
async def list_actions(
    pc_id: str, request: Request, _session: Session, request_id: RequestId
) -> ApiResponse[list[ActionDescriptor]]:
    return ApiResponse[list[ActionDescriptor]].success(
        await _registry(request).actions(pc_id), request_id
    )


# --- JustDay ---------------------------------------------------------------
# Ассистент живёт на самом ПК; контроллер только передаёт просьбу и возвращает ответ.


class JustDayAsk(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    silent: bool = False
    aloud: bool = Field(False, description="Не просьба, а текст, который надо произнести")


class JustDayPlayer(BaseModel):
    action: str = Field(min_length=1, max_length=32)
    value: int | str | None = None


@router.get("/{pc_id}/justday", response_model=ApiResponse[dict[str, Any]])
async def justday_status(
    pc_id: str, request: Request, _session: Session, request_id: RequestId
) -> ApiResponse[dict[str, Any]]:
    """Чем занят ассистент на этом ПК, что играет, что стоит в таймерах."""
    return ApiResponse[dict[str, Any]].success(
        await _registry(request).get(pc_id).client.justday_status(), request_id
    )


@router.post("/{pc_id}/justday/ask", response_model=ApiResponse[dict[str, Any]])
async def justday_ask(
    pc_id: str, payload: JustDayAsk, request: Request, _session: Session, request_id: RequestId
) -> ApiResponse[dict[str, Any]]:
    """Просьба ассистенту — та же, что голосом. `aloud` — просто произнести текст."""
    client = _registry(request).get(pc_id).client
    log.info("просьба ассистенту", pc_id=pc_id, aloud=payload.aloud)
    got = (
        await client.justday_say(payload.text)
        if payload.aloud
        else await client.justday_ask(payload.text, silent=payload.silent)
    )
    return ApiResponse[dict[str, Any]].success(got, request_id)


@router.post("/{pc_id}/justday/player", response_model=ApiResponse[dict[str, Any]])
async def justday_player(
    pc_id: str, payload: JustDayPlayer, request: Request, _session: Session, request_id: RequestId
) -> ApiResponse[dict[str, Any]]:
    return ApiResponse[dict[str, Any]].success(
        await _registry(request).get(pc_id).client.justday_player(payload.action, payload.value),
        request_id,
    )


class JustDayDay(BaseModel):
    action: Literal["now", "woke", "done", "skip", "add"] = "now"
    what: str = Field("", max_length=200)
    minutes: int = Field(0, ge=0, le=600)


class JustDayRing(BaseModel):
    action: Literal["poll", "answered", "declined"]
    id: str = Field("", max_length=40)


class JustDayInbox(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    created: float | None = None


class JustDayNext(BaseModel):
    text: str = Field(min_length=1, max_length=4000)


class JustDayPlan(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    note: str = Field("", max_length=120)
    done: bool = False


@router.post("/{pc_id}/justday/ring", response_model=ApiResponse[dict[str, Any]], tags=["JustDay"])
async def justday_ring(
    pc_id: str, payload: JustDayRing, request: Request, _session: Session, request_id: RequestId
) -> ApiResponse[dict[str, Any]]:
    """Телефон спрашивает, не звонит ли Джарвис, и отвечает на звонок."""
    client = _registry(request).get(pc_id).client
    return ApiResponse[dict[str, Any]].success(
        await client.justday_ring(payload.action, payload.id), request_id
    )


@router.post("/{pc_id}/justday/inbox", response_model=ApiResponse[dict[str, Any]], tags=["JustDay"])
async def justday_inbox_add(
    pc_id: str, payload: JustDayInbox, request: Request, _session: Session, request_id: RequestId
) -> ApiResponse[dict[str, Any]]:
    """Сообщение, написанное на телефоне, пока компьютера не было рядом."""
    client = _registry(request).get(pc_id).client
    log.info("сообщение ассистенту в очередь", pc_id=pc_id)
    return ApiResponse[dict[str, Any]].success(
        await client.justday_inbox_add(payload.text, payload.created or 0.0), request_id
    )


@router.get("/{pc_id}/justday/inbox", response_model=ApiResponse[dict[str, Any]], tags=["JustDay"])
async def justday_inbox_list(
    pc_id: str, request: Request, _session: Session, request_id: RequestId
) -> ApiResponse[dict[str, Any]]:
    return ApiResponse[dict[str, Any]].success(
        await _registry(request).get(pc_id).client.justday_inbox_list(), request_id
    )


@router.get("/{pc_id}/justday/work", response_model=ApiResponse[dict[str, Any]], tags=["JustDay"])
async def justday_work(
    pc_id: str, request: Request, _session: Session, request_id: RequestId
) -> ApiResponse[dict[str, Any]]:
    """Ход ночной работы: телефон только смотрит, ничего не запускает."""
    return ApiResponse[dict[str, Any]].success(
        await _registry(request).get(pc_id).client.justday_work(), request_id
    )


@router.post("/{pc_id}/justday/work", response_model=ApiResponse[dict[str, Any]], tags=["JustDay"])
async def justday_work_next(
    pc_id: str, payload: JustDayNext, request: Request, _session: Session, request_id: RequestId
) -> ApiResponse[dict[str, Any]]:
    """Следующая задача ночи: ложится текстом в очередь, ночь берёт её на следующем круге."""
    log.info("задача ночи с телефона", pc_id=pc_id)
    return ApiResponse[dict[str, Any]].success(
        await _registry(request).get(pc_id).client.justday_work_next(payload.text), request_id
    )


@router.delete(
    "/{pc_id}/justday/work/{task_id}", response_model=ApiResponse[dict[str, Any]], tags=["JustDay"]
)
async def justday_work_drop(
    pc_id: str,
    task_id: Annotated[str, PathParam(pattern=r"^\d{1,30}$")],
    request: Request,
    _session: Session,
    request_id: RequestId,
) -> ApiResponse[dict[str, Any]]:
    """Снять задачу, пока ночь её не взяла. Имя — только цифры: дальше оно станет именем файла."""
    log.info("задача ночи снята с телефона", pc_id=pc_id)
    return ApiResponse[dict[str, Any]].success(
        await _registry(request).get(pc_id).client.justday_work_drop(task_id), request_id
    )


@router.post("/{pc_id}/justday/day", response_model=ApiResponse[dict[str, Any]], tags=["JustDay"])
async def justday_day(
    pc_id: str, payload: JustDayDay, request: Request, _session: Session, request_id: RequestId
) -> ApiResponse[dict[str, Any]]:
    """Распорядок дня: что сейчас и дальше; «сделал», «пропусти», «мама попросила на 30 минут»."""
    client = _registry(request).get(pc_id).client
    return ApiResponse[dict[str, Any]].success(
        await client.justday_day(payload.action, payload.what, payload.minutes), request_id
    )


@router.get("/{pc_id}/justday/plans", response_model=ApiResponse[dict[str, Any]], tags=["JustDay"])
async def justday_plans(
    pc_id: str, request: Request, _session: Session, request_id: RequestId, closed: bool = False
) -> ApiResponse[dict[str, Any]]:
    """Планы из хранилища Obsidian на этом компьютере."""
    return ApiResponse[dict[str, Any]].success(
        await _registry(request).get(pc_id).client.justday_plans(closed), request_id
    )


@router.post("/{pc_id}/justday/plans", response_model=ApiResponse[dict[str, Any]], tags=["JustDay"])
async def justday_plan_write(
    pc_id: str, payload: JustDayPlan, request: Request, _session: Session, request_id: RequestId
) -> ApiResponse[dict[str, Any]]:
    return ApiResponse[dict[str, Any]].success(
        await _registry(request)
        .get(pc_id)
        .client.justday_plan_write(payload.text, done=payload.done, note=payload.note),
        request_id,
    )


@router.get("/{pc_id}/screen", response_class=Response, tags=["ПК"])
async def screen(
    pc_id: str, request: Request, _session: Session, _request_id: RequestId
) -> Response:
    """Что сейчас на экране этого компьютера — картинкой.

    Снимок нигде не сохраняется: он делается по запросу и живёт только в этом
    ответе, поэтому и кэшировать его нельзя.
    """
    png, kind = await _registry(request).get(pc_id).client.screen()
    log.info("снимок экрана", pc_id=pc_id, bytes=len(png))
    return Response(png, media_type=kind, headers={"Cache-Control": "no-store"})


# Файлы компьютера на телефоне. Контроллер здесь — труба: он не разбирает
# адреса, не знает настоящих путей и ничего не кэширует. Всё, что решает, что
# показать и чего не показывать, решает агент на той машине.
#
# Заголовки, которые обязаны дойти до телефона как есть. Размер и «часть от
# такой-то до такой-то» — это то, чем браузер мотает видео; имя файла — то,
# под чем он сохранится; тип — то, чем он откроется.
STREAM_HEADERS = frozenset(
    {
        "content-type",
        "content-length",
        "content-range",
        "accept-ranges",
        "content-disposition",
        "content-encoding",
        "cache-control",
        "last-modified",
        "etag",
    }
)


async def _pipe(
    request: Request, pc_id: str, path: str, where: str, params: dict[str, str]
) -> StreamingResponse:
    """Файл от агента — к телефону, кусками и не задерживаясь в памяти."""
    client = _registry(request).get(pc_id).client
    # Запрос части передаём агенту как есть: без этого телефон, открывая
    # видео, скачивал бы его целиком, прежде чем показать первую секунду.
    forward = {"Range": request.headers["range"]} if "range" in request.headers else {}
    upstream = await client.open_stream(where, params=params, headers=forward)

    async def body() -> AsyncIterator[bytes]:
        try:
            async for chunk in upstream.aiter_raw():
                yield chunk
        finally:
            await upstream.aclose()

    log.info("файл с компьютера", pc_id=pc_id, path=path, status=upstream.status_code)
    return StreamingResponse(
        body(),
        status_code=upstream.status_code,
        headers={k: v for k, v in upstream.headers.items() if k.lower() in STREAM_HEADERS},
    )


@router.get("/{pc_id}/files", response_model=ApiResponse[FileListing], tags=["Файлы"])
async def files_list(
    pc_id: str,
    request: Request,
    _session: Session,
    request_id: RequestId,
    path: Annotated[str, Query(max_length=1024)] = "",
) -> ApiResponse[FileListing]:
    """Что лежит в папке на этом компьютере. Пустой путь — список открытых папок."""
    got = await _registry(request).get(pc_id).client.files(path)
    return ApiResponse[FileListing].success(FileListing.model_validate(got), request_id)


@router.get("/{pc_id}/files/read", response_class=StreamingResponse, tags=["Файлы"])
async def files_read(
    pc_id: str,
    request: Request,
    _session: Session,
    _request_id: RequestId,
    path: Annotated[str, Query(max_length=1024)],
) -> StreamingResponse:
    """Сам файл: посмотреть на телефоне, сохранить, переслать."""
    return await _pipe(request, pc_id, path, "/api/files/read", {"path": path})


@router.get("/{pc_id}/files/thumb", response_class=StreamingResponse, tags=["Файлы"])
async def files_thumb(
    pc_id: str,
    request: Request,
    _session: Session,
    _request_id: RequestId,
    path: Annotated[str, Query(max_length=1024)],
    size: Annotated[int, Query(ge=64, le=1024)] = 480,
) -> StreamingResponse:
    """Маленькая картинка для списка — чтобы галерею было видно, а не читать имена."""
    return await _pipe(
        request, pc_id, path, "/api/files/thumb", {"path": path, "size": str(size)}
    )


@router.get("/{pc_id}/justday/art", response_class=Response, tags=["JustDay"])
async def justday_art(
    pc_id: str, request: Request, _session: Session, _request_id: RequestId
) -> Response:
    """Обложка того, что играет."""
    data, kind = await _registry(request).get(pc_id).client.justday_art()
    return Response(data, media_type=kind, headers={"Cache-Control": "no-store"})


# Голос, надиктованный в браузере: файл идёт сквозь контроллер к агенту без разбора и
# без записи на диск — распознаёт его сам ассистент на компьютере.
DICTATE_LIMIT = 8 * 1024 * 1024
PHOTO_LIMIT = 12 * 1024 * 1024


@router.post("/{pc_id}/justday/dictate", response_model=ApiResponse[dict[str, Any]])
async def justday_dictate(
    pc_id: str,
    request: Request,
    _session: Session,
    request_id: RequestId,
    suffix: str = Query(".webm", max_length=8, pattern=r"^\.[a-z0-9]{2,6}$"),
    inbox: bool = Query(False, description="Наговорено без связи: положить в список, не выполнять"),
    created: float = Query(0.0, description="Когда записали на телефоне (unix-время)"),
) -> ApiResponse[dict[str, Any]]:
    """Надиктованное с телефона: запись уезжает на ПК, ответ приходит как на обычную просьбу."""
    audio = await request.body()
    if not audio:
        raise ActionInvalidError("пустая запись")
    if len(audio) > DICTATE_LIMIT:
        raise ActionInvalidError("запись слишком длинная")
    log.info("надиктовка", pc_id=pc_id, bytes=len(audio), inbox=inbox)
    return ApiResponse[dict[str, Any]].success(
        await _registry(request)
        .get(pc_id)
        .client.justday_dictate(audio, suffix, to_inbox=inbox, created=created),
        request_id,
    )


@router.post("/{pc_id}/justday/photo", response_model=ApiResponse[dict[str, Any]])
async def justday_photo(
    pc_id: str,
    request: Request,
    _session: Session,
    request_id: RequestId,
    suffix: str = Query(".jpg", max_length=8, pattern=r"^\.(jpg|jpeg|png|webp)$"),
) -> ApiResponse[dict[str, Any]]:
    """Фото-доказательство с телефона: уезжает на ПК, где его смотрит ассистент."""
    image = await request.body()
    if not image:
        raise ActionInvalidError("пустое фото")
    if len(image) > PHOTO_LIMIT:
        raise ActionInvalidError("фото слишком большое")
    log.info("фото ассистенту", pc_id=pc_id, bytes=len(image))
    return ApiResponse[dict[str, Any]].success(
        await _registry(request).get(pc_id).client.justday_photo(image, suffix, time.time()),
        request_id,
    )


@router.post("/{pc_id}/justday/session/{action}", response_model=ApiResponse[dict[str, Any]])
async def justday_session(
    pc_id: str, action: str, request: Request, _session: Session, request_id: RequestId
) -> ApiResponse[dict[str, Any]]:
    """«Я ушёл» (close) и «я вернулся» (restore)."""
    log.info("сессия рабочего стола", pc_id=pc_id, action=action)
    return ApiResponse[dict[str, Any]].success(
        await _registry(request).get(pc_id).client.justday_session(action), request_id
    )


@router.get("/{pc_id}/approvals", response_model=ApiResponse[ApprovalList])
async def approvals(
    pc_id: str, request: Request, _session: Session, request_id: RequestId
) -> ApiResponse[ApprovalList]:
    """Чего компьютер ждёт от вас прямо сейчас: подтверждения входа или sudo."""
    return ApiResponse[ApprovalList].success(
        await _registry(request).get(pc_id).client.approvals(), request_id
    )


@router.post("/{pc_id}/approvals/session", response_model=ApiResponse[ApprovalInfo])
async def allow_session(
    pc_id: str, request: Request, _session: Session, request_id: RequestId
) -> ApiResponse[ApprovalInfo]:
    """Заранее разрешить следующий вход в систему на этом ПК."""
    log.info("разрешён следующий вход", pc_id=pc_id)
    return ApiResponse[ApprovalInfo].success(
        await _registry(request).get(pc_id).client.allow_session(), request_id
    )


@router.post("/{pc_id}/approvals/{approval_id}", response_model=ApiResponse[ApprovalInfo])
async def decide_approval(
    pc_id: str,
    approval_id: str,
    payload: dict[str, Any],
    request: Request,
    _session: Session,
    request_id: RequestId,
) -> ApiResponse[ApprovalInfo]:
    approved = bool(payload.get("approved", False))
    log.info("решение по подтверждению", pc_id=pc_id, id=approval_id, approved=approved)
    return ApiResponse[ApprovalInfo].success(
        await _registry(request).get(pc_id).client.decide_approval(approval_id, approved),
        request_id,
    )


@router.get("/{pc_id}/action-editor", response_model=ApiResponse[ActionEditorState])
async def action_editor(
    pc_id: str, request: Request, _session: Session, request_id: RequestId
) -> ApiResponse[ActionEditorState]:
    """Кнопки, заведённые через интерфейс, вместе с их командами.

    Контроллер здесь посредник: описания проверяет агент — только он знает,
    какие виды действий понимает его операционная система.
    """
    return ApiResponse[ActionEditorState].success(
        await _registry(request).action_editor(pc_id), request_id
    )


@router.put("/{pc_id}/action-editor/{action_id}", response_model=ApiResponse[ActionDescriptor])
async def save_action(
    pc_id: str,
    action_id: str,
    payload: dict[str, Any],
    request: Request,
    _session: Session,
    request_id: RequestId,
) -> ApiResponse[ActionDescriptor]:
    log.info("правка кнопки", pc_id=pc_id, action_id=action_id)
    return ApiResponse[ActionDescriptor].success(
        await _registry(request).save_action(pc_id, action_id, payload), request_id
    )


@router.delete("/{pc_id}/action-editor/{action_id}", response_model=ApiResponse[ActionEditorState])
async def delete_action(
    pc_id: str,
    action_id: str,
    request: Request,
    _session: Session,
    request_id: RequestId,
) -> ApiResponse[ActionEditorState]:
    log.info("удаление кнопки", pc_id=pc_id, action_id=action_id)
    return ApiResponse[ActionEditorState].success(
        await _registry(request).delete_action(pc_id, action_id), request_id
    )


@router.post("/{pc_id}/actions/{action_id}", response_model=ApiResponse[ActionResult])
async def run_action(
    pc_id: str,
    action_id: str,
    request: Request,
    _session: Session,
    request_id: RequestId,
) -> ApiResponse[ActionResult]:
    """Выполняет предопределённое действие.

    Произвольную команду передать нельзя: принимается только идентификатор
    действия, описанного в конфигурации агента.
    """
    result = await _registry(request).run_action(pc_id, action_id)
    log.info("выполнено действие", pc=pc_id, action=action_id, success=result.success)
    return ApiResponse[ActionResult].success(result, request_id)
