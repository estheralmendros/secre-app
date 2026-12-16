"""POST /api/v1/voice and GET /api/v1/voice/commands (specs/phone-signals/prd3.md section 6)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from app import auth
from app.api.deps import require_device
from app.api.errors import validation
from app.api.schemas import Strict
from app.timeutil import iso_utc
from app.voice.commands import TEXT_MAX_CHARS

router = APIRouter(prefix="/api/v1/voice", tags=["voice"])

TEXT_ERROR = f"El texto debe tener entre 1 y {TEXT_MAX_CHARS} caracteres."


class VoiceRequest(Strict):
    text: str


@router.post("")
async def post_voice(body: VoiceRequest, request: Request, device: auth.Device = Depends(require_device)):
    text = body.text.strip()
    if not 1 <= len(text) <= TEXT_MAX_CHARS:
        raise validation(TEXT_ERROR, "text")
    result = await request.app.state.voice.dispatch(text, device_id=device.id, via="api")
    return {
        "matched": result.matched,
        "command": result.command,
        "status": result.status,
        "answer": {"title": result.answer.title, "body": result.answer.body},
        "suggestions": list(result.suggestions),
        "run_id": result.run_id,
    }


@router.get("/commands")
def get_commands(request: Request, device: auth.Device = Depends(require_device)):
    state = request.app.state
    status = state.commands_file.status
    loaded = status.loaded_at
    return {
        "commands": [
            {"id": c.id, "description": c.description, "examples": list(c.examples)}
            for c in state.commands_file.current.commands
        ],
        "config": {
            "file": status.file,
            "present": status.present,
            "error": status.error,
            "line": status.line,
            "loaded_at": None if loaded is None else iso_utc(loaded),
        },
    }
