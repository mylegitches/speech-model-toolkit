"""Create tab: clip file names and the .zip made in the browser (static/files.js), run with Node."""

from __future__ import annotations

import base64
import io
import json
import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest

FILES_JS = Path(__file__).parents[1] / "app" / "create" / "static" / "files.js"
pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="needs Node")


def node(script: str):
    code = f"require({json.dumps(str(FILES_JS))});\n(async () => {{ {script} }})();"
    result = subprocess.run(["node", "-e", code], capture_output=True, check=True, timeout=30)
    return json.loads(result.stdout.decode("utf-8"))


def test_names_are_the_first_20_characters():
    texts = ["I am sorry. I am afraid I cannot.", "Hi!", 'What?! <break time="1s"/> "No/way"', "...", "con", "Où est la bibliothèque, déjà ?"]
    names = node(f"console.log(JSON.stringify({json.dumps(texts)}.map(ClipFiles.clipName)))")
    assert names == ["I am sorry. I am afr", "Hi!", "What ! No way", "clip", "con_", "Où est la bibliothèq"]
    assert all(len(n) <= 20 for n in names)


def test_same_start_gets_a_number():
    assert node("const u = new Set(); console.log(JSON.stringify(['Hey', 'hey', 'Hey'].map((n) => ClipFiles.unique(n, u))))") == [
        "Hey", "hey 2", "Hey 3"]


def test_zip_opens_with_a_folder_per_voice():
    data = node("""
      const blob = await ClipFiles.zip([
        { path: 'glados/Où est.wav', blob: new Blob(['first']) }, { path: 'hal 6409/Hi.wav', blob: new Blob(['second one']) }]);
      console.log(JSON.stringify(Buffer.from(await blob.arrayBuffer()).toString('base64')));""")
    with zipfile.ZipFile(io.BytesIO(base64.b64decode(data))) as archive:
        assert archive.testzip() is None
        assert {n: archive.read(n) for n in archive.namelist()} == {"glados/Où est.wav": b"first", "hal 6409/Hi.wav": b"second one"}
