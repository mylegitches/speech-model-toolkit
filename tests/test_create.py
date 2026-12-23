"""Create tab: any voice in the voice folders speaks typed text."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.agents.voice_catalog import voice_catalog
from app.create import main as create
from app.lab import tts


@pytest.fixture
def client(monkeypatch):
    model = voice_catalog.settings.uploads_dir / "en_US-glados-high.onnx"
    model.parent.mkdir(parents=True, exist_ok=True)
    model.write_bytes(b"onnx")
    model.with_name(f"{model.name}.json").write_text('{"audio": {"sample_rate": 22050}, "num_speakers": 3}')
    spoken = []

    async def synthesize(path, text, length_scale=None, speaker=0):
        spoken.append((path, text, length_scale, speaker))
        return b"RIFFwav"

    monkeypatch.setattr(tts.voice_app.trainer, "synthesize", synthesize)
    with TestClient(create.app) as c:
        yield c, model.resolve(), spoken


def test_added_models_are_listed_and_speak(client):
    c, model, spoken = client
    voices = c.get("/api/options").json()["voices"]
    glados = next(v for v in voices if v["file"] == "en_US-glados-high")
    assert glados["group"] == "Added models" and glados["speakers"] == 3
    assert glados["label"] == "glados (high)" and create.short_name("adam_1150") == "adam 1150"
    assert any(v["group"] == "Stock" for v in voices)

    res = c.post("/api/speak", json={"voice": glados["id"], "text": " Hello. ", "speed": 80, "speaker": 2})
    assert res.status_code == 200 and res.headers["content-type"] == "audio/wav" and res.content == b"RIFFwav"
    assert spoken == [(model, "Hello.", 1.25, 2)]


def test_bad_requests(client):
    c, model, spoken = client
    assert c.post("/api/speak", json={"voice": f"model:{model}", "text": "  "}).status_code == 400
    assert c.post("/api/speak", json={"voice": f"model:{model}", "text": "a" * (create.MAX_TEXT + 1)}).status_code == 400
    assert c.post("/api/speak", json={"voice": "model:/etc/passwd.onnx", "text": "Hi"}).status_code == 400
    assert spoken == []
