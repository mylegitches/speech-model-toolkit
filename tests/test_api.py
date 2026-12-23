"""API for other programs: a request becomes WAV files sorted into banks."""

from __future__ import annotations

import io
import json
import time
import wave
import zipfile
from contextlib import asynccontextmanager

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import libraries as lib
from app.api import main as api

VOICES = [
    {"id": "model:/a", "name": "tonyv4", "label": "tonyv4 (trained)", "group": "Trained here", "language": "en_US"},
    {"id": "model:/a2", "name": "tonyv4", "label": "tonyv4", "group": "Added models", "language": "en_US", "copy": True},
    {"id": "model:/b", "name": "glados", "label": "glados (high)", "group": "Added models", "language": "en_US"},
    {"id": "default", "name": "lessac", "label": "Lessac", "group": "Stock", "language": "en_US"},
]


def wav(frames=11025):
    out = io.BytesIO()
    with wave.open(out, "wb") as f:
        f.setnchannels(1), f.setsampwidth(2), f.setframerate(22050)
        f.writeframes(bytes(2 * frames))
    return out.getvalue()


@pytest.fixture
def spoken(monkeypatch, tmp_path):
    calls = []

    async def synthesize(voice, text, speed=100):
        if text == "Fail." and voice == "model:/b":
            raise RuntimeError("Piper could not speak")
        calls.append((voice, text, speed))
        return wav()

    monkeypatch.setattr(lib.tts, "synthesize", synthesize)
    monkeypatch.setattr(lib.create, "voice_options", lambda: [dict(v) for v in VOICES])
    monkeypatch.setattr(api, "libraries", lib.Libraries(tmp_path / "libraries"))
    return calls


@pytest.fixture
def client(spoken):
    @asynccontextmanager
    async def lifespan(_app):
        api.libraries.startup()
        yield
        await api.libraries.shutdown()

    server = FastAPI(lifespan=lifespan)
    server.mount(api.PREFIX, api.app)
    with TestClient(server) as c:
        yield c


@pytest.fixture
def ai(monkeypatch):
    answers = []

    async def chat(conn, messages, **kwargs):
        assert '"groupBy"' in kwargs["system"]
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return json.dumps(answer)

    monkeypatch.setattr(lib.agent.providers, "chat", chat)
    monkeypatch.setattr(lib.agent.settings_store, "active_connection", lambda settings: {"provider": "ollama"})
    return answers


def make(client, **body):
    res = client.post("/api/v1/libraries", json=body)
    assert res.status_code == 202, res.text
    return client.get(res.json()["url"], params={"wait": 10}).json()


def banks(library):
    return {b["name"]: [c["file"] for c in b["clips"]] for b in library["banks"]}


def test_a_request_gives_a_bank_per_character(client, ai):
    ai.append({"voices": "all", "groupBy": "character", "note": "Two.", "sentences": [
        {"text": "Watch my back while I grab the loot.", "topic": "backup"},
        {"text": "Watch my back while I drive.", "topic": "backup"}]})
    library = make(client, request="Two clips with all models")
    assert library["status"] == "done" and library["finished"] and library["note"] == "Two."
    assert library["progress"] == {"done": 4, "failed": 0, "total": 4}
    files = ["Watch my back while.wav", "Watch my back while 2.wav"]
    assert banks(library) == {"tonyv4": files, "glados": files}
    clip = library["banks"][0]["clips"][0]
    assert (clip["character"], clip["topic"], clip["seconds"]) == ("tonyv4", "backup", 0.5)
    assert clip["createdAt"] >= library["createdAt"] and library["finishedAt"]

    res = client.get(clip["url"])
    assert res.headers["content-type"] == "audio/wav" and res.content == wav()
    archive = zipfile.ZipFile(io.BytesIO(client.get(library["zipUrl"]).content))
    assert sorted(archive.namelist()) == sorted([f"{b}/{f}" for b in ("tonyv4", "glados") for f in files] + ["library.json"])
    assert json.loads(archive.read("library.json"))["banks"] == library["banks"]


def test_banks_as_the_request_says(client, ai):
    ai.append({"voices": "all", "groupBy": "topic", "sortWords": "Separate them by location", "sentences": [
        {"text": "Hit the bar.", "topic": "Bar"}, {"text": "Hotel time.", "topic": "Hotel/Lobby"}, {"text": "Drinks!", "topic": "bar"}]})
    library = make(client, request="separate them by location", voices=["GLaDOS"])
    assert banks(library) == {"Bar": ["Hit the bar - glados.wav", "Drinks! - glados.wav"], "Hotel Lobby": ["Hotel time - glados.wav"]}


def test_by_character_unless_the_request_asks_otherwise(client, ai):
    for words in ("", "bar, hotel", "sort by location"):  # nothing, words about something else, or not in the request
        ai.append({"voices": "all", "groupBy": "topic", "sortWords": words, "sentences": [{"text": "Hit the bar.", "topic": "bar"}]})
        assert set(banks(make(client, request="hit a location: bar, hotel"))) == {"tonyv4", "glados"}


def test_exact_sentences_need_no_ai(client, spoken):
    library = make(client, sentences=["Hi.", "Hi.", {"text": "Bye.", "topic": "end"}], groupBy="none", speed=90, speeds={"glados": 80})
    assert [b["name"] for b in library["banks"]] == ["all"] and library["progress"]["total"] == 4
    assert ("model:/a", "Hi.", 90) in spoken and ("model:/b", "Bye.", 80) in spoken


def test_failures_are_reported(client, ai):
    library = make(client, sentences=["Fail.", "Hi."])
    assert library["status"] == "done" and library["progress"] == {"done": 3, "failed": 1, "total": 4}
    assert library["failures"][0]["character"] == "glados"
    library = make(client, sentences=["Fail."], voices=["glados"])
    assert library["status"] == "failed" and "could not speak" in library["error"]
    ai.append(lib.agent.providers.ProviderError("no credit"))
    assert "no credit" in make(client, request="Clips")["error"]


def test_bad_requests(client):
    post = lambda **body: client.post("/api/v1/libraries", json=body)  # noqa: E731
    assert post().status_code == 400
    assert "nobody" in post(sentences=["Hi."], voices=["nobody"]).text
    assert post(sentences=["Hi."], groupBy="mood").status_code == 422
    assert client.get("/api/v1/libraries/nope").status_code == 404
    library = make(client, sentences=["Hi."])
    assert client.get(f"{library['url']}/files/tonyv4/..%2Flibrary.json").status_code == 404
    assert client.get(f"{library['url']}/files/%2E%2E/library.json").status_code == 404


def test_voices_list_and_delete(client):
    assert {v["name"]: v["inAll"] for v in client.get("/api/v1/voices").json()} == {"tonyv4": True, "glados": True, "lessac": False}
    library = make(client, sentences=["Hi."])
    assert [i["id"] for i in client.get("/api/v1/libraries").json()] == [library["id"]]
    folder = api.libraries.root / library["id"]
    assert folder.exists() and client.delete(library["url"]).status_code == 204 and not folder.exists()
    assert client.get(library["url"]).status_code == 404


def test_too_many_clips(client, monkeypatch):
    monkeypatch.setattr(lib, "MAX_CLIPS", 3)
    assert "4 clips" in make(client, sentences=["Hi.", "Bye."])["error"]


def test_cancel(client, monkeypatch):
    async def slow(*args):
        await lib.asyncio.sleep(0.3)
        return wav()

    monkeypatch.setattr(lib.tts, "synthesize", slow)
    first = client.post("/api/v1/libraries", json={"sentences": ["One.", "Two.", "Three."]}).json()
    waiting = client.post("/api/v1/libraries", json={"sentences": ["Four."]}).json()
    assert client.delete(first["url"]).status_code == 409 and client.get(first["zipUrl"]).status_code == 409
    assert client.post(waiting["url"] + "/cancel").json()["status"] == "canceled"
    time.sleep(0.5)
    stopped = client.post(first["url"] + "/cancel").json()
    assert stopped["status"] == "canceled" and 1 <= stopped["progress"]["done"] < 6
    time.sleep(0.5)
    assert client.get(first["url"]).json()["progress"] == stopped["progress"]


def test_carries_on_after_a_restart(spoken, monkeypatch, tmp_path):
    async def run():
        before = lib.Libraries(tmp_path / "x")
        order = {"sentences": [{"text": t, "topic": ""} for t in ("One.", "Two.")]}

        async def dies(voice, text, speed=100):
            if text == "Two.":
                await lib.asyncio.sleep(60)
            return wav()

        working = lib.tts.synthesize
        monkeypatch.setattr(lib.tts, "synthesize", dies)
        library_id = before.create(order)["id"]
        await lib.asyncio.sleep(0.3)
        await before.shutdown()
        monkeypatch.setattr(lib.tts, "synthesize", working)

        after = lib.Libraries(tmp_path / "x")
        after.startup()
        await lib.asyncio.gather(*after.tasks)
        library = after.get(library_id)
        assert library["status"] == "done"
        assert sorted(f"{c['bank']}/{c['file']}" for c in library["clips"]) == [
            "glados/One.wav", "glados/Two.wav", "tonyv4/One.wav", "tonyv4/Two.wav"]
        assert ("model:/a", "One.", 100) not in spoken

    lib.asyncio.run(run())


def recording(rate=16000, channels=1, frames=1600):
    out = io.BytesIO()
    with wave.open(out, "wb") as f:
        f.setnchannels(channels), f.setsampwidth(2), f.setframerate(rate)
        f.writeframes(b"\x01\x02" * frames * channels)
    return out.getvalue()


def test_a_recording_becomes_text(client, monkeypatch):
    heard = []

    async def transcribe(pcm, model, language):
        heard.append((len(pcm), model, language))
        return "Join my team."

    monkeypatch.setattr(api.stt, "transcribe", transcribe)
    monkeypatch.setattr(api.settings_store, "load", lambda: {"speech": {"sttModel": "base.en", "language": "auto"}})
    reply = client.post("/api/v1/transcribe", content=recording())
    assert (reply.status_code, reply.json()) == (200, {"text": "Join my team."})
    assert client.post("/api/v1/transcribe", content=recording(frames=0)).json() == {"text": ""}
    assert heard == [(3200, "base.en", "auto")]


@pytest.mark.parametrize("body", [b"", b"not audio", recording(rate=48000), recording(channels=2), bytes(5_000_000)])
def test_other_recordings_are_refused(client, body):
    reply = client.post("/api/v1/transcribe", content=body)
    assert reply.status_code == 400 and "recording" in reply.text
