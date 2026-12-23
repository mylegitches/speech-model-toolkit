"""Create tab's request box: the AI's answer becomes voices and sentences."""

from __future__ import annotations

import asyncio
import json

import pytest

from app.create import agent

VOICES = [
    {"id": "a", "name": "tonyv4", "group": "Trained here"},
    {"id": "a2", "name": "tonyv4", "group": "Added models", "copy": True},
    {"id": "b", "name": "glados", "group": "Added models"},
    {"id": "c", "name": "lessac", "group": "Stock"},
]


@pytest.fixture
def ai(monkeypatch):
    """The AI gives these answers in turn; returns what it was asked."""
    asked = []
    answers = []

    async def chat(conn, messages, **kwargs):
        asked.append((messages, kwargs))
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(agent.providers, "chat", chat)
    monkeypatch.setattr(agent.settings_store, "active_connection", lambda settings: {"provider": "ollama"})
    return answers, asked


def plan(request="Make clips", sentences=()):
    return asyncio.run(agent.plan(request, VOICES, list(sentences)))


def test_all_voices_means_the_users_own_once_each(ai):
    answers, asked = ai
    answers.append(json.dumps({"voices": "all", "sentences": ["Join up!", " Watch  my back. ", "Join up!", ""], "note": "Two clips."}))
    assert plan("All models", ["Old one"]) == {"voices": ["a", "b"], "sentences": ["Join up!", "Watch my back."], "note": "Two clips."}
    prompt = asked[0][0][0]["content"]
    assert "All models" in prompt and "- Old one" in prompt and "2. glados" in prompt and "4." not in prompt


def test_voices_by_number_or_name(ai):
    answers, _ = ai
    answers.append('Here you go:\n```json\n{"voices": [2, "TonyV4", 2, 99], "sentences": [{"text": "Hi"}]}\n```')
    assert plan()["voices"] == ["b", "a"]


def test_an_answer_that_isnt_json_is_asked_for_again(ai):
    answers, asked = ai
    answers += ["Sure! Join my team, watch my back.", '{"voices": [1], "sentences": ["Join my team."]}']
    assert plan()["sentences"] == ["Join my team."]
    assert len(asked) == 2 and "web_search" not in asked[1][1]


def test_problems_are_explained(ai, monkeypatch):
    answers, _ = ai
    answers += ["no", "still no"]
    with pytest.raises(RuntimeError, match="couldn't be used"):
        plan()
    answers.append('{"voices": ["nobody"], "sentences": ["Hi"]}')
    with pytest.raises(RuntimeError, match="recognize the voices"):
        plan()
    answers.append(agent.providers.ProviderError("API key rejected"))
    with pytest.raises(RuntimeError, match="API key rejected"):
        plan()
    monkeypatch.setattr(agent.settings_store, "active_connection", lambda settings: None)
    with pytest.raises(RuntimeError, match="AI connection"):
        plan()
