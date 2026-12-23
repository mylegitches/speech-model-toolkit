# API: clips for other programs

For programs on your network, such as a soundboard. Send a request in plain words; the toolkit's AI writes the lines, your voices speak them, and you get WAV files sorted into **banks** (folders): one per character, unless the request asks for something else.

Base address: `http://<server>:8765/api/v1`. To try it in a browser: `/api/v1/docs`.

There is no sign-in, so keep it on your own network. A web page from another address can't call it (no CORS); desktop programs can.

## The usual flow

1. **Ask**
   ```
   POST /api/v1/libraries
   {"request": "10 soundboard clips for the video game Rob Run with all voices: join my team, watch my back, hit the bar or the hotel"}
   ```
   Answers at once (202) with the library's `id` and `url`.
2. **Wait** until `finished` is true:
   ```
   GET /api/v1/libraries/{id}?wait=30
   ```
   Answers as soon as it's finished, or after 30 seconds (60 at most) with the progress so far; then ask again. A clip takes about a second.
3. **Get the files:** each clip's `url`, or everything as one `zipUrl` with a folder per bank. Copy them into your program.

## What you get

```json
{
  "id": "20261223-134500-a1b2c3",
  "name": "", "request": "10 soundboard clips…", "note": "What the AI says it made",
  "status": "done", "finished": true, "error": null,
  "groupBy": "character",
  "createdAt": "2026-12-23T13:45:00-06:00", "finishedAt": "2026-12-23T13:46:10-06:00",
  "progress": {"done": 160, "failed": 0, "total": 160},
  "url": "/api/v1/libraries/20261223-134500-a1b2c3",
  "zipUrl": "/api/v1/libraries/20261223-134500-a1b2c3/zip",
  "banks": [
    {"name": "tonyv4", "clips": [
      {"file": "Watch my back while.wav", "text": "Watch my back while I grab the loot.",
       "character": "tonyv4", "topic": "backup", "seconds": 2.1, "bytes": 92716,
       "createdAt": "2026-12-23T13:45:04-06:00",
       "url": "/api/v1/libraries/20261223-134500-a1b2c3/files/tonyv4/Watch%20my%20back%20while.wav"}
    ]}
  ],
  "failures": []
}
```

- `status`: `queued` → `planning` (the AI is writing) → `making` → `done`, `failed` (see `error`) or `canceled`.
- `banks` fills up while it's being made, so clips can be used before it's finished.
- A clip that couldn't be made is in `failures`; the rest still arrive.
- Addresses are relative: put `http://<server>:8765` in front.
- Files are named after the first 20 characters of the sentence. In banks that aren't by character, the character's name follows: `Hit the bar - tonyv4.wav`.
- Every clip has its `character` and `topic`, so your program can also sort them its own way.

## Request options

Give `request`, `sentences` or both.

| Field | |
|---|---|
| `request` | What you want, in plain words (needs an AI connection in Settings). It can say how many, which voices and how to sort: *"…separate them by location"*. |
| `sentences` | Exact lines: `["Join my team.", {"text": "Hit the bar.", "topic": "bar"}]`. On their own no AI is used; with `request`, the AI starts from them. |
| `voices` | Names from `GET /voices`. Left out: as the request says, or all your own voices. |
| `groupBy` | `character`, `topic` or `none` (one bank, `all`). Overrides the request. |
| `name` | A name of your own for the library. |
| `speed`, `speeds` | Percent of normal pace (50–150): for all, and per voice, e.g. `{"tonyv4": 90}`. Speeds set on the toolkit's pages are kept in the browser and don't apply here. |

At most 300 clips (sentences × voices) per library. Libraries are made one at a time; up to 20 can wait.

## All addresses

| | |
|---|---|
| `GET /voices` | The characters that can speak; `inAll` ones are used for "all voices" |
| `POST /transcribe` | What is said in a recording. Body: a 16 kHz mono 16-bit WAV, 2 minutes at most. Answers `{"text": "…"}` (empty if nothing was said). Uses the speech model from Settings; nothing is saved |
| `POST /libraries` | Start a library |
| `GET /libraries` | All libraries, newest first, without clips |
| `GET /libraries/{id}?wait=30` | One library with its banks |
| `GET /libraries/{id}/files/{bank}/{file}` | One WAV (16-bit mono) |
| `GET /libraries/{id}/zip` | All files, plus `library.json` |
| `POST /libraries/{id}/cancel` | Stop; clips already made stay |
| `DELETE /libraries/{id}` | Delete a finished library from the server |

Libraries stay on the server (`data/libraries`) until you delete them, and an unfinished one carries on after a restart. Problems come back as a short plain-text message with status 400 (bad request), 404 (doesn't exist) or 409 (not possible right now); a field of the wrong type gives 422 with JSON.

## Example (Python)

```python
import io, time, zipfile
import requests

SERVER = "http://ares:8765"

def new_library(request, folder):
    r = requests.post(f"{SERVER}/api/v1/libraries", json={"request": request}, timeout=30)
    if not r.ok:
        raise RuntimeError(r.text)
    library = r.json()
    while not library["finished"]:
        library = requests.get(SERVER + library["url"], params={"wait": 30}, timeout=60).json()
        print(library["status"], library["progress"])
    if library["status"] != "done":
        raise RuntimeError(library["error"] or library["status"])
    files = requests.get(SERVER + library["zipUrl"], timeout=120).content
    zipfile.ZipFile(io.BytesIO(files)).extractall(f"{folder}/{library['id']}")  # one folder per bank
    return library["banks"]
```

Run it in the background of your program (a thread or async task), so the soundboard stays usable meanwhile.
