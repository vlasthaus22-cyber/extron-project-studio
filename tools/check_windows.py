"""Run a release ZIP as a standard Windows user without inherited Python or Codex paths."""
import ctypes
import io
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
from urllib.error import HTTPError
from urllib.request import build_opener, ProxyHandler, Request
from zipfile import ZipFile

from build_windows import NAME, OUT

DEVICES = b"""panel = UIDevice('Room')
play = Button(panel, 22)
screen = EthernetClass('192.0.2.1', 23)
"""
MAIN = """# coding: cp1251
import devices as av
from extronlib import event
from extronlib.system import Timer

@event(av.play, 'Pressed')
def press(button, state):
    print('Проверка')
    if button.ID == 22:
        av.screen.Set('Power', 'On')
        button.SetState(1)

@Timer(0.5)
def poll(timer, count):
    av.screen.Update('Power')
""".encode("cp1251")


def launch(folder):
    with ZipFile(OUT / (NAME + ".zip")) as archive:
        assert archive.testzip() is None
        assert not any(Path(n).name.startswith(".env") for n in archive.namelist())
        archive.extractall(folder)
    exe = folder / NAME / "ExtronStudio.exe"
    assert b'asInvoker' in exe.read_bytes()
    env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "TEMP", "TMP", "COMSPEC")}
    env.update(PATH=env["SYSTEMROOT"] + r"\System32", USERPROFILE=str(folder))
    return subprocess.Popen([str(exe), "--no-browser"], env=env, cwd=folder, stdout=subprocess.PIPE,
                            creationflags=subprocess.CREATE_NO_WINDOW)


def check(url):
    client = build_opener(ProxyHandler({}))

    def api(name, data, binary=False):
        headers = {"X-Studio-Request": "1"}
        if isinstance(data, bytes):
            headers["X-Project-Name"] = "room.zip"
        else:
            data = json.dumps(data).encode()
            headers["Content-Type"] = "application/json"
        with client.open(Request(url + "api/" + name, data, headers), timeout=15) as result:
            return result.read() if binary else json.load(result)

    assert b"data-offline" in client.open(url, timeout=5).read()
    for route in ("engineer-ask", "engineer-models"):
        try:
            api(route, {"provider": "openai"})
        except HTTPError as err:
            assert err.code == 400 and "Закрытый режим" in json.load(err)["error"]
        else:
            raise AssertionError("Online route allowed")

    archive = io.BytesIO()
    with ZipFile(archive, "w") as z:
        z.writestr("Зал/main.py", MAIN)
        z.writestr("Зал/devices.py", DEVICES)
    project = api("upload", archive.getvalue())
    params = dict(id=project["id"], actions=[dict(type="test")])
    result = api("bench", params)
    assert not result["warnings"], result["warnings"]
    assert result["counts"]["request"] == 121 and result["panel"][0]["value"] == "1"
    fixed = api("bench-repair", dict(params, issue=result["findings"][0]["issue"]))
    assert fixed["replay"]["counts"]["request"] == 7
    assert not fixed["replay"]["alerts"]
    copy = dict(id=fixed["copy"]["id"])
    with ZipFile(io.BytesIO(api("repair-export", copy, True))) as z:
        assert z.read("Зал/devices.py") == DEVICES
        assert z.read("Зал/main.py") == MAIN.replace(b"0.5", b"10")
    assert api("bench", params)["counts"]["request"] == 121
    pdf = api("atlas", copy, True)
    assert pdf.startswith(b"%PDF") and len(pdf) > 25000
    print("Non-admin, ZIP, CP1251, button, timer, repair, replay, unchanged wiring, export, PDF, offline routes OK")


if __name__ == "__main__":
    if ctypes.windll.shell32.IsUserAnAdmin():
        raise SystemExit("Run this check as a standard user.")
    with tempfile.TemporaryDirectory(dir=OUT, prefix="Тест без установки ") as work:
        process = launch(Path(work))
        try:
            check(re.search(rb"http://127.0.0.1:\d+/", process.stdout.readline())[0].decode())
        finally:
            process.terminate()
            process.wait()
