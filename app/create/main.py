"""Create tab: type something, hear it in any voice, download the clip. Mounted at /create.

Voices are the Voice Room's list (trained here, added or uploaded models, the stock default
and a remote Piper server, if set); speech goes through the Test Lab's path, so the pauses
from Test Lab → Pauses and <break time="1s"/> tags work here too.
"""

import asyncio
import logging
import re
from pathlib import Path
from typing import Any, Dict, List

from fastapi import FastAPI
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .. import errors
from ..agents.voice_catalog import voice_catalog
from ..lab import tts
from ..settings import store as settings_store
from . import agent

_DIR = Path(__file__).parent
_LOGGER = logging.getLogger(__name__)

MAX_TEXT = 5000

app = FastAPI(title="Create", docs_url=None, redoc_url=None)


errors.install(app, "create")


def short_name(stem: str) -> str:
    """en_US-hal_6409-medium -> hal 6409 (medium)"""
    match = re.fullmatch(r"(?:[a-z]{2,3}_[A-Z]{2}-)?(.+?)(?:-(x_low|low|medium|high))?", stem)
    name, quality = match.groups() if match else (stem, None)
    return name.replace("_", " ").replace("-", " ") + (f" ({quality.replace('_', ' ')})" if quality else "")


def voice_options() -> List[Dict[str, Any]]:
    """Every voice that can speak, with the group it's listed under."""
    trained_dir = voice_catalog.settings.toolkit_voices_dir.resolve()
    default_dir = voice_catalog.settings.default_voices_dir.resolve()
    choices: List[Dict[str, Any]] = []
    has_default = False
    voices = voice_catalog.scan()
    trained_ids = {v.id for v in voices if trained_dir in Path(v.model_path).parents}
    for voice in voices:
        if voice.status == "error" and voice.sample_rate is None:
            continue  # no (readable) config next to the model: it can't speak
        choice = {"id": f"{tts.MODEL_PREFIX}{voice.model_path}", "label": voice.name,
                  "name": re.sub(r" \([^)]*\)$", "", short_name(voice.id)),  # also its folder in a .zip
                  "language": voice.language, "speakers": voice.num_speakers, "remote": False, "speedKey": voice.id}
        path = Path(voice.model_path)
        if voice_catalog.is_remote(voice.model_path):
            choice.update(id=voice.model_path, group="Piper server", remote=True, name=voice.name)
        elif trained_dir in path.parents:
            # Same speed setting as this voice has in the Voices tab and the Test Lab
            trained = path.relative_to(trained_dir).parts[0]
            choice.update(group="Trained here", speedKey=trained, name=trained)
        elif default_dir in path.parents:
            has_default = has_default or voice.id == tts.DEFAULT_NAME
            choice.update(group="Stock", label=short_name(voice.id))
        else:
            choice.update(group="Added models", label=short_name(voice.id), copy=voice.id in trained_ids)
        choices.append(choice)
    if not has_default:
        choices.append({"id": tts.DEFAULT_VOICE, "label": "Piper Lessac · downloads on first use", "name": "lessac",
                        "language": "en_US", "speakers": 1, "remote": False, "speedKey": "default", "group": "Stock"})
    return choices


@app.get("/api/options")
async def api_options() -> Dict[str, Any]:
    return {
        "voices": await asyncio.to_thread(voice_options),
        "allowDownloads": settings_store.load()["audio"]["allowDownloads"],
        "maxText": MAX_TEXT,
        "ai": settings_store.active_connection(settings_store.load()) is not None,
    }


class PlanRequest(BaseModel):
    request: str
    sentences: List[str] = []  # what's in the form now, for "add 5 more" or "make them ruder"


@app.post("/api/plan")
async def api_plan(body: PlanRequest) -> Dict[str, Any]:
    """A request in plain words → the voices and sentences to make clips of."""
    request = body.request.strip()[:4000]
    if not request:
        raise ValueError("Say what clips you want")
    return await agent.plan(request, await asyncio.to_thread(voice_options), body.sentences[:agent.MAX_SENTENCES])


class SpeakRequest(BaseModel):
    voice: str
    text: str
    speed: int = 100
    speaker: int = 0


@app.post("/api/speak")
async def api_speak(request: SpeakRequest) -> Response:
    """The text in the chosen voice, as a WAV."""
    text = request.text.strip()
    if not text:
        raise ValueError("Type something to say")
    if len(text) > MAX_TEXT:
        raise ValueError(f"That's too long ({MAX_TEXT:,} characters at most)")
    wav = await tts.synthesize(request.voice, text, request.speed, speaker=max(0, request.speaker))
    _LOGGER.info("Create: %d characters with %s", len(text), request.voice.rsplit("/", 1)[-1])
    return Response(wav, media_type="audio/wav")


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(_DIR / "static" / "index.html")


app.mount("/static", StaticFiles(directory=_DIR / "static"), name="static")
