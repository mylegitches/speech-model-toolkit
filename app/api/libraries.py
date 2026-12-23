"""Clip libraries: a request becomes WAV files sorted into banks (folders), made in the background.

Each library is a folder in data/libraries:
  <id>/library.json          what was asked, progress and the list of clips
  <id>/<bank>/<file>.wav     the clips
"""

import asyncio
import io
import json
import logging
import re
import secrets
import shutil
import wave
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from ..create import agent
from ..create import main as create
from ..lab import tts

_LOGGER = logging.getLogger(__name__)

MAX_CLIPS = 300
MAX_WAITING = 20
NAME_LENGTH = 20  # of a clip's file name, as in the Create tab
FINISHED = ("done", "failed", "canceled")


def now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def safe_name(text: str, limit: int = 60) -> str:
    """Safe as a file or folder name everywhere. Same rules as app/create/static/files.js."""
    text = re.sub(r'<[^>]*>|[\\/:*?"<>|]', " ", text)
    text = "".join(c if c.isprintable() else " " for c in text)
    text = re.sub(r"\s+", " ", text).strip()[:limit].strip(". ")
    return f"{text}_" if re.fullmatch(r"(?i)con|prn|aux|nul|com\d|lpt\d", text) else text


def unique(name: str, used: Set[str]) -> str:
    result, n = name, 2
    while result.lower() in used:
        result, n = f"{name} {n}", n + 1
    used.add(result.lower())
    return result


def characters() -> List[Dict[str, Any]]:
    """The voices to choose from, each with a name of its own (also its bank's name)."""
    used: Set[str] = set()
    return [{**v, "name": unique(safe_name(v["name"]) or "voice", used)} for v in agent.usable(create.voice_options())]


def pick(names: List[str], voices: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Voices by name, label or id, as the caller wrote them."""
    chosen = []
    for name in names:
        key = name.strip().lower()
        match = next((v for v in voices if key in (v["name"].lower(), v["label"].lower(), v["id"].lower())), None)
        if match is None:
            raise ValueError(f"No voice called {name!r}. The names are in /api/v1/voices.")
        if match not in chosen:
            chosen.append(match)
    return chosen


def seconds(wav: bytes) -> Optional[float]:
    try:
        with wave.open(io.BytesIO(wav)) as audio:
            return round(audio.getnframes() / audio.getframerate(), 2)
    except (wave.Error, EOFError, ZeroDivisionError):
        return None


class Libraries:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.items: Dict[str, Dict[str, Any]] = {}
        self.tasks: Set[asyncio.Task] = set()
        self.turn = asyncio.Lock()  # one library at a time: each clip keeps a CPU core or more busy

    def startup(self) -> None:
        """Read the saved libraries and carry on with any a restart interrupted."""
        for path in sorted(self.root.glob("*/library.json")):
            try:
                library = json.loads(path.read_text(encoding="utf-8"))
                self.items[library["id"]] = library
            except (OSError, ValueError, KeyError) as err:
                _LOGGER.warning("Can't read %s: %s", path, err)
                continue
            if library["status"] not in FINISHED:
                _LOGGER.info("Carrying on with library %s", library["id"])
                self._start(library)

    async def shutdown(self) -> None:
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)

    def get(self, library_id: str) -> Dict[str, Any]:
        if library_id not in self.items:
            raise KeyError(f"No library {library_id}")
        return self.items[library_id]

    def folder(self, library: Dict[str, Any]) -> Path:
        return self.root / library["id"]

    def _save(self, library: Dict[str, Any]) -> None:
        path = self.folder(library) / "library.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(library, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(path)

    def create(self, order: Dict[str, Any]) -> Dict[str, Any]:
        """Queue a library. order: request, name, sentences [{text, topic}], voices, groupBy, speed, speeds."""
        if sum(i["status"] not in FINISHED for i in self.items.values()) >= MAX_WAITING:
            raise RuntimeError(f"{MAX_WAITING} libraries are already waiting. Try again when some are done.")
        library = {
            "id": f"{datetime.now():%Y%m%d-%H%M%S}-{secrets.token_hex(3)}",
            "name": order.get("name") or "", "request": order.get("request") or "", "note": "",
            "status": "queued", "error": None, "groupBy": order.get("groupBy") or "character",
            "createdAt": now(), "finishedAt": None, "total": 0, "clips": [], "failures": [],
            "order": order, "plan": None,
        }
        self._save(library)
        self.items[library["id"]] = library
        self._start(library)
        return library

    def cancel(self, library_id: str) -> Dict[str, Any]:
        """Stops after the current step; clips already made stay."""
        library = self.get(library_id)
        if library["status"] not in FINISHED:
            self._finish(library, "canceled")
        return library

    def delete(self, library_id: str) -> None:
        library = self.get(library_id)
        if library["status"] not in FINISHED:
            raise RuntimeError("This library is still being made: cancel it first.")
        if self.folder(library).exists():
            shutil.rmtree(self.folder(library))
        del self.items[library_id]

    def _finish(self, library: Dict[str, Any], status: str, error: Optional[str] = None) -> None:
        library.update(status=status, error=error, finishedAt=now())
        try:
            self._save(library)
        except OSError as err:  # e.g. the disk is full
            _LOGGER.error("Can't save library %s: %s", library["id"], err)

    def _start(self, library: Dict[str, Any]) -> None:
        task = asyncio.create_task(self._run(library))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def _run(self, library: Dict[str, Any]) -> None:
        async with self.turn:
            if library["status"] in FINISHED:
                return
            try:
                await self._make(library)
            except Exception as err:  # noqa: BLE001 - reported to the caller through the status
                if not isinstance(err, (RuntimeError, ValueError, KeyError)):
                    _LOGGER.exception("Library %s failed", library["id"])
                if library["status"] not in FINISHED:
                    self._finish(library, "failed", str(err.args[0]) if isinstance(err, KeyError) and err.args else str(err))

    async def _plan(self, library: Dict[str, Any]) -> Dict[str, Any]:
        """{voices, lines: [{text, topic}]} from the request (by the AI) or as given."""
        order = library["order"]
        voices = await asyncio.to_thread(characters)
        given = pick(order["voices"], voices) if order.get("voices") else None
        lines = order.get("sentences") or []
        if order.get("request"):
            answer = await agent.plan(order["request"], given or voices, [line["text"] for line in lines], sort=True)
            lines = [{"text": text, "topic": topic} for text, topic in zip(answer["sentences"], answer["topics"])]
            given = given or [v for v in voices if v["id"] in answer["voices"]]
            library["note"] = answer["note"]
            library["groupBy"] = order.get("groupBy") or answer["groupBy"]
        chosen = given or agent.everything(voices)
        total = len(chosen) * len(lines)
        if total > MAX_CLIPS:
            raise ValueError(f"That's {total} clips ({len(lines)} sentences × {len(chosen)} voices); {MAX_CLIPS} at most.")
        return {"voices": [{"id": v["id"], "name": v["name"]} for v in chosen], "lines": lines}

    async def _make(self, library: Dict[str, Any]) -> None:
        if library["plan"] is None:
            library["status"] = "planning"
            self._save(library)
            plan = await self._plan(library)
            if library["status"] in FINISHED:  # canceled meanwhile
                return
            library.update(plan=plan, total=len(plan["voices"]) * len(plan["lines"]))
        library["status"] = "making"
        self._save(library)

        order = library["order"]
        speeds = {name.lower(): speed for name, speed in (order.get("speeds") or {}).items()}
        used = {f"{c['bank']}/{Path(c['file']).stem}".lower() for c in library["clips"]}
        finished = {(c["character"], c["text"]) for c in library["clips"] + library["failures"]}
        for voice in library["plan"]["voices"]:
            for line in library["plan"]["lines"]:
                if (voice["name"], line["text"]) in finished:
                    continue  # made before a restart
                about = {"character": voice["name"], "topic": line["topic"], "text": line["text"]}
                try:
                    wav = await tts.synthesize(voice["id"], line["text"],
                                               speeds.get(voice["name"].lower(), order.get("speed") or 100))
                except (RuntimeError, ValueError, KeyError, OSError) as err:
                    _LOGGER.warning("Library %s: %s failed: %s", library["id"], voice["name"], err)
                    wav = None
                    library["failures"].append({**about, "error": str(err)})
                if library["status"] in FINISHED:
                    return
                if wav is not None:
                    library["clips"].append({**about, **self._write(library, about, wav, used)})
                self._save(library)
        if not library["clips"]:
            raise RuntimeError(f"No clip could be made: {library['failures'][0]['error']}")
        self._finish(library, "done")
        _LOGGER.info("Library %s: %d clips, %d failed", library["id"], len(library["clips"]), len(library["failures"]))

    def _write(self, library: Dict[str, Any], about: Dict[str, str], wav: bytes, used: Set[str]) -> Dict[str, Any]:
        name = safe_name(about["text"], NAME_LENGTH) or "clip"
        if library["groupBy"] == "character":
            bank = about["character"]
        else:  # the same sentence by several characters shares a bank: say whose it is
            bank = (safe_name(about["topic"]) or "other") if library["groupBy"] == "topic" else "all"
            name = f"{name} - {about['character']}"
        # "Bar" and "bar" are one folder on Windows: keep to the first spelling
        bank = next((c["bank"] for c in library["clips"] if c["bank"].lower() == bank.lower()), bank)
        name = unique(f"{bank}/{name}", used).split("/", 1)[1]
        path = self.folder(library) / bank / f"{name}.wav"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(wav)
        return {"bank": bank, "file": path.name, "seconds": seconds(wav), "bytes": len(wav), "createdAt": now()}
