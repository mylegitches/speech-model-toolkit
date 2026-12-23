"""Create tab's request box: the AI turns "make 10 soundboard clips with all voices for…"
into the voices to use and the sentences to say. The page then fills in its form and makes them."""

import json
import logging
import re
from typing import Any, Dict, List, Optional

from ..settings import providers
from ..settings import store as settings_store

_LOGGER = logging.getLogger(__name__)

MAX_SENTENCES = 100
MAX_SENTENCE = 500
MAX_TOKENS = 6000
RETRY_MAX_TOKENS = 16000
TIMEOUT = 120.0

FORMAT = '{"voices": "all" or [numbers from the voice list], "sentences": ["...", "..."], "note": "..."}'

SYSTEM = f"""You turn a request for voice clips into a plan. Each sentence you write becomes its own \
audio clip, spoken by each chosen voice with text-to-speech.

Reply with only this JSON:
{FORMAT}

- voices: "all" when the request says all or every voice, model or character, or doesn't say which. \
Otherwise the numbers of the voices asked for; names may be spelled differently or be nicknames.
- sentences: exactly as many as asked for. Without a number, choose a sensible one (10 at most). \
Cover everything the request lists, spread evenly; when it lists more things than there are clips, combine some.
- Write what a person would really say out loud in that situation: short, natural and varied, not \
descriptions. When the request gives exact words, use them unchanged.
- Give every sentence a different beginning: files are named after the first 20 characters.
- Plain speakable text only: no emoji, markdown, quotation marks, stage directions or speaker names. \
Write numbers and abbreviations the way they're said.
- All chosen voices say the same sentences, so don't name the speaker in them.
- If the request names a game, show or place you don't know well and you can search the web, look it up \
so the words fit. Never invent facts about it.
- If the request changes or adds to the current sentences, start from those and return the full new \
list. Otherwise ignore them.
- note: one short sentence for the user on what you made, including anything you couldn't do."""


def usable(voices: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The voices the AI picks from: no second copy of a voice trained here."""
    return [v for v in voices if not v.get("copy")]


def everything(voices: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """"All voices": the user's own, not the stock one (unless there's nothing else)."""
    return [v for v in voices if v["group"] != "Stock"] or voices


def _prompt(request: str, voices: List[Dict[str, Any]], sentences: List[str]) -> str:
    listed = "\n".join(f"{i}. {v['name']} ({v['group']})" for i, v in enumerate(voices, 1))
    current = "\n".join(f"- {s}" for s in sentences) or "(none)"
    return f"Voices:\n{listed}\n\nCurrent sentences:\n{current}\n\nRequest:\n{request}"


def _voices(raw: Any, voices: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    if raw is None or (isinstance(raw, str) and raw.strip().lower() in ("", "all", "every", "everyone")):
        return everything(voices)
    chosen = []
    for item in raw if isinstance(raw, list) else [raw]:
        text = str(item).strip().lower()
        if text == "all":
            return everything(voices)
        match = next((v for i, v in enumerate(voices, 1) if text in (str(i), v["name"].lower())), None)
        if match and match not in chosen:
            chosen.append(match)
    return chosen


def parse(reply: str, voices: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The plan in the AI's answer (maybe wrapped in prose or a code block), or None."""
    start, end = reply.find("{"), reply.rfind("}")
    try:
        data = json.loads(reply[start:end + 1]) if 0 <= start < end else None
    except ValueError:
        return None
    if not isinstance(data, dict) or not isinstance(data.get("sentences"), list):
        return None
    sentences: List[str] = []
    for item in data["sentences"]:
        text = item.get("text", "") if isinstance(item, dict) else item
        text = re.sub(r"\s+", " ", str(text or "")).strip().strip('"“”')[:MAX_SENTENCE].strip()
        if text and text not in sentences:
            sentences.append(text)
    if not sentences:
        return None
    return {
        "voices": [v["id"] for v in _voices(data.get("voices"), voices)],
        "sentences": sentences[:MAX_SENTENCES],
        "note": " ".join(str(data.get("note") or "").split())[:300],
    }


async def plan(request: str, voices: List[Dict[str, Any]], sentences: List[str]) -> Dict[str, Any]:
    """{voices: [ids], sentences, note} for a request, from the active AI connection."""
    conn = settings_store.active_connection(settings_store.load())
    if conn is None:
        raise RuntimeError("Requests need an AI connection: add one in Settings → AI connections.")
    voices = usable(voices)
    messages = [{"role": "user", "content": _prompt(request, voices, sentences)}]
    kwargs: Dict[str, Any] = dict(system=SYSTEM, temperature=0.8, timeout=TIMEOUT, think=False, json_mode=True)
    try:
        try:
            reply = await providers.chat(conn, messages, max_tokens=MAX_TOKENS, web_search=True, **kwargs)
        except providers.EmptyAnswer as err:
            if not err.out_of_tokens:
                raise
            reply = await providers.chat(conn, messages, max_tokens=RETRY_MAX_TOKENS, web_search=True, **kwargs)
        result = parse(reply, voices)
        if result is None:
            # Usually after a web search (JSON mode is off then): have it restate its answer
            _LOGGER.warning("The AI's plan wasn't the JSON asked for; asking it to reformat")
            messages += [{"role": "assistant", "content": reply},
                         {"role": "user", "content": f"Reply again with only the JSON, nothing else:\n{FORMAT}"}]
            result = parse(await providers.chat(conn, messages, max_tokens=MAX_TOKENS, **kwargs), voices)
    except providers.ProviderError as err:
        raise RuntimeError(f"The AI didn't answer: {err}") from err
    if result is None:
        raise RuntimeError("The AI's answer couldn't be used. Try again, or word the request differently.")
    if not result["voices"]:
        raise RuntimeError("The AI didn't recognize the voices you asked for. Use their names as shown in the voice list.")
    _LOGGER.info("Create request: %d sentences, %d voices", len(result["sentences"]), len(result["voices"]))
    return result
