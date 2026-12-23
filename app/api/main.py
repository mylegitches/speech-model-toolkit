"""API for other programs on the network (a soundboard…): ask for clips in plain words, get
WAV files sorted into banks. Mounted at /api/v1; described in API.md and at /api/v1/docs.

There's no sign-in, like the rest of the toolkit: don't put it on the internet without one in front.
"""

import asyncio
import io
import json
import os
import tempfile
import time
import wave
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, Union
from urllib.parse import quote

from fastapi import FastAPI, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from .. import errors
from ..create import agent
from ..create.main import MAX_TEXT
from ..lab import stt
from ..settings import store as settings_store
from ..voice import main as voice_app
from .libraries import FINISHED, Libraries, characters, pick

PREFIX = "/api/v1"
MAX_SPEECH_SECONDS = 120
libraries = Libraries(voice_app.DATA_DIR.parent / "libraries")

app = FastAPI(title="SpeechModelToolkit API", version="1",
              description="Ask for clips in plain words, get WAV files sorted into banks.")
errors.install(app, "api")


class Sentence(BaseModel):
    text: str
    topic: str = ""


class LibraryRequest(BaseModel):
    request: str = Field("", max_length=4000, description="What you want, in plain words; the AI writes the lines, "
                         "picks the voices and sorts the clips as asked (by character if it doesn't say).")
    sentences: List[Union[str, Sentence]] = Field(
        [], max_length=agent.MAX_SENTENCES, description="Exact lines to speak. Without `request` no AI is used; "
        "with it, the AI starts from these.")
    voices: List[str] = Field([], description="Names from /voices. Empty: as the request says, or all your own voices.")
    groupBy: Optional[Literal["character", "topic", "none"]] = Field(None, description="Overrides how to sort into banks.")
    name: str = Field("", max_length=100, description="A name of your own for the library.")
    speed: int = Field(100, ge=50, le=150, description="Percent of the voices' normal pace.")
    speeds: Dict[str, int] = Field({}, description='Speed per voice name, e.g. {"tonyv4": 90}.')


def _view(library: Dict[str, Any], clips: bool = True) -> Dict[str, Any]:
    url = f"{PREFIX}/libraries/{library['id']}"
    view = {k: library[k] for k in ("id", "name", "request", "note", "status", "error", "groupBy", "createdAt", "finishedAt")}
    view.update(finished=library["status"] in FINISHED, url=url, zipUrl=f"{url}/zip",
                progress={"done": len(library["clips"]), "failed": len(library["failures"]), "total": library["total"]})
    if clips:
        banks: Dict[str, List[Dict[str, Any]]] = {}
        for clip in library["clips"]:
            path = f"{quote(clip['bank'], safe='')}/{quote(clip['file'], safe='')}"
            banks.setdefault(clip["bank"], []).append(
                {**{k: v for k, v in clip.items() if k != "bank"}, "url": f"{url}/files/{path}"})
        view["banks"] = [{"name": name, "clips": items} for name, items in banks.items()]
        view["failures"] = library["failures"]
    return view


@app.get("/voices")
async def list_voices() -> List[Dict[str, Any]]:
    """The characters that can speak. `inAll` ones are used when a request says "all voices"."""
    voices = await asyncio.to_thread(characters)
    everyone = agent.everything(voices)
    return [{**{k: v[k] for k in ("name", "label", "group", "language")}, "inAll": v in everyone} for v in voices]


def _speech(wav: bytes) -> bytes:
    """The samples of a recording in the one format Whisper is given: 16 kHz mono 16-bit."""
    try:
        with wave.open(io.BytesIO(wav), "rb") as file:
            shape = (file.getframerate(), file.getnchannels(), file.getsampwidth())
            pcm = file.readframes(file.getnframes())
    except (wave.Error, EOFError):
        raise ValueError("Send the recording as a WAV file") from None
    if shape != (16000, 1, 2):
        raise ValueError("Send the recording as 16,000 Hz mono 16-bit WAV")
    return pcm


@app.post("/transcribe", openapi_extra={"requestBody": {"required": True, "content": {
    "audio/wav": {"schema": {"type": "string", "format": "binary"}}}}})
async def transcribe(request: Request) -> Dict[str, str]:
    """What is said in a recording: a 16 kHz mono 16-bit WAV of up to 2 minutes as the request
    body. Uses the speech model and language from Settings. Nothing is saved."""
    wav = bytearray()
    async for chunk in request.stream():
        wav += chunk
        if len(wav) > MAX_SPEECH_SECONDS * 32000 + 4096:
            raise ValueError(f"The recording is too long ({MAX_SPEECH_SECONDS // 60} minutes at most)")
    pcm = _speech(bytes(wav))
    speech = settings_store.load()["speech"]
    return {"text": await stt.transcribe(pcm, speech["sttModel"], speech["language"]) if pcm else ""}


@app.post("/libraries", status_code=202)
async def create_library(body: LibraryRequest) -> Dict[str, Any]:
    """Start making a library. Answers right away; then ask for its `url` until `finished`."""
    lines = []
    for item in body.sentences:
        line = Sentence(text=item) if isinstance(item, str) else item
        text = " ".join(line.text.split())
        if len(text) > MAX_TEXT:
            raise ValueError(f"A sentence is too long ({MAX_TEXT:,} characters at most)")
        if text and text not in [other["text"] for other in lines]:
            lines.append({"text": text, "topic": " ".join(line.topic.split())})
    if not body.request.strip() and not lines:
        raise ValueError("Say what clips you want in `request`, or give the `sentences`")
    if body.voices:
        pick(body.voices, await asyncio.to_thread(characters))  # wrong names are refused now, not later
    return _view(libraries.create({**body.model_dump(), "request": body.request.strip(), "sentences": lines}))


@app.get("/libraries")
async def list_libraries() -> List[Dict[str, Any]]:
    """All libraries, newest first, without their clips."""
    return [_view(i, clips=False) for i in sorted(libraries.items.values(), key=lambda i: i["createdAt"], reverse=True)]


@app.get("/libraries/{library_id}")
async def get_library(library_id: str, wait: float = Query(0, ge=0, le=60)) -> Dict[str, Any]:
    """Status, progress and the banks with their clips so far. `wait`: answer when it's
    finished, or after this many seconds."""
    library = libraries.get(library_id)
    until = time.monotonic() + wait
    while library["status"] not in FINISHED and time.monotonic() < until:
        await asyncio.sleep(0.2)
    return _view(library)


@app.post("/libraries/{library_id}/cancel")
async def cancel_library(library_id: str) -> Dict[str, Any]:
    """Stop making it; clips already made stay."""
    return _view(libraries.cancel(library_id))


@app.delete("/libraries/{library_id}", status_code=204)
async def delete_library(library_id: str) -> None:
    """Delete a finished library and its files from the server."""
    libraries.delete(library_id)


@app.get("/libraries/{library_id}/files/{bank}/{file}")
async def get_file(library_id: str, bank: str, file: str) -> FileResponse:
    library = libraries.get(library_id)
    # Only what's in the list: never a path made from the address
    if not any(c["bank"] == bank and c["file"] == file for c in library["clips"]):
        raise KeyError(f"No clip {bank}/{file} in this library")
    return FileResponse(libraries.folder(library) / bank / file, media_type="audio/wav", filename=file)


def _zip(library: Dict[str, Any]) -> str:
    handle, path = tempfile.mkstemp(suffix=".zip")
    try:
        with os.fdopen(handle, "wb") as out, zipfile.ZipFile(out, "w") as archive:
            for clip in library["clips"]:
                name = f"{clip['bank']}/{clip['file']}"
                archive.write(libraries.folder(library) / name, name)
            archive.writestr("library.json", json.dumps(_view(library), ensure_ascii=False, indent=1))
    except BaseException:
        os.unlink(path)
        raise
    return path


@app.get("/libraries/{library_id}/zip")
async def get_zip(library_id: str) -> FileResponse:
    """Everything as one .zip: a folder per bank, and library.json (the same as GET of the library)."""
    library = libraries.get(library_id)
    if library["status"] not in FINISHED:
        raise RuntimeError("This library isn't finished yet.")
    if not library["clips"]:
        raise KeyError("This library has no clips.")
    path = await asyncio.to_thread(_zip, library)
    return FileResponse(path, media_type="application/zip", filename=f"clips {library['id']}.zip",
                        background=BackgroundTask(Path(path).unlink))
