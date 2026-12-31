"""The Sound Lab web app: example runs, recordings, and a live stream of each analysis."""
import asyncio
import hashlib
import json
import os
import re
import shutil
import tempfile
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

import numpy as np
import scipy.signal as sig
import soundfile as sf
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from matplotlib import colormaps, image

from agent import analyse, run_code

HERE = Path(__file__).parent
EXAMPLES = HERE.parent / "examples"
RUNS = Path(os.environ.get("SOUND_LAB_RUNS", Path(tempfile.gettempdir(), "sound-lab-runs")))
MAX_BYTES = 5_000_000
SOURCE = "Someone recorded it a moment ago in their web browser, with its echo cancellation, noise suppression and automatic gain turned off."
runs = {}


def base_view(folder):
    """The waveform and spectrogram every annotation is drawn on. The spectrogram's height is a mel scale up to top_hz."""
    x, sr = sf.read(folder / "clip.wav", always_2d=True)
    x = x.mean(axis=1)
    f, p = sig.welch(x, sr, nperseg=min(len(x), 8192))
    share = lambda hz: 10 * np.log10(p[f >= hz].sum() / p.sum() + 1e-20)
    top = 1000 if share(1000) < -55 else 8000 if share(8000) < -65 else min(sr / 2, 20000)  # zoom in if there's nothing higher up
    f, t, z = sig.spectrogram(x, sr, nperseg=4096, noverlap=4096 - max(1, len(x) // 1100))
    mel = lambda hz: 2595 * np.log10(1 + hz / 700)
    rows = 700 * (10 ** (np.linspace(mel(top), 0, 300) / 2595) - 1)
    level = 10 * np.log10(z + 1e-14)
    level = np.array([np.interp(rows, f, column) for column in level.T]).T
    low, high = np.percentile(level, 25), np.percentile(level, 99.8)
    image.imsave(folder / "base.png", colormaps["magma"](np.clip((level - low) / (high - low + 1e-9), 0, 1)))
    peaks = [float(np.abs(chunk).max()) for chunk in np.array_split(x, 500)]
    loudest = max(peaks) or 1
    return {"duration": len(x) / sr, "top_hz": top, "peaks": [round(p / loudest, 3) for p in peaks]}


class Run:
    def __init__(self, folder):
        self.folder, self.events, self.changed, self.finished, self.started = folder, [], asyncio.Event(), False, time.monotonic()
        self.again, self.over = asyncio.Event(), False
        self.task = asyncio.create_task(self.go())

    def emit(self, type, **data):
        self.events.append({"t": round(time.monotonic() - self.started, 2), "type": type, **data})
        self.changed.set()
        self.changed = asyncio.Event()

    def pause(self):
        (self.folder / "clip.wav").unlink(missing_ok=True)  # the page promises this
        self.finished = True
        self.changed.set()

    async def another_round(self):
        self.pause()
        await self.again.wait()
        self.again.clear()

    def resume(self, clip):
        (self.folder / "clip.wav").write_bytes(clip)
        self.finished = False
        self.again.set()

    async def go(self):
        try:
            await analyse(self.folder, SOURCE, self.emit, self.another_round)
        except TimeoutError:
            self.emit("error", text="The analysis ran out of time before it could write its report.")
        except Exception as error:
            print("Run failed:", repr(error), flush=True)
            self.emit("error", text="Claude couldn't finish this analysis. You can try again.")
        finally:
            self.over = True
            self.pause()


@asynccontextmanager
async def lifespan(app):
    shutil.rmtree(RUNS, ignore_errors=True)
    RUNS.mkdir(parents=True)
    warm = RUNS / "warm-up"
    warm.mkdir()
    shutil.copy(EXAMPLES / "coffee/clip.wav", warm)
    task = asyncio.create_task(run_code(warm, "import librosa\noverview()", 180))
    yield
    task.cancel()
    for run in runs.values():
        run.task.cancel()


app = FastAPI(lifespan=lifespan)


def find(run_id):
    if run_id not in runs:
        raise HTTPException(404, "That recording has gone.")
    return runs[run_id]


@app.get("/api/examples")
def examples():
    return [{"id": name, **json.loads((EXAMPLES / name / "about.json").read_text()), "view": view(EXAMPLES / name)}
            for name in json.loads((EXAMPLES / "order.json").read_text())]


def view(folder):
    path = folder / "base.json"
    if not path.exists():
        path.write_text(json.dumps(base_view(folder)))
    return json.loads(path.read_text())


async def receive(request):
    if any(not run.finished for run in runs.values()):
        raise HTTPException(409, "An analysis is already running.")
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > MAX_BYTES:
            raise HTTPException(413, "That recording is too long.")
    return bytes(data)


@app.post("/api/runs/{run_id}/try-harder")
async def try_harder(run_id: str, request: Request):
    run = find(run_id)
    clip = await receive(request)
    if run.over or not run.finished:
        raise HTTPException(409, "The agent can't carry on with this one. You can start again with a new recording.")
    if hashlib.sha256(clip).digest() != run.fingerprint:
        raise HTTPException(400, "That isn't the same recording.")
    run.resume(clip)
    return {"id": run_id}


@app.post("/api/runs")
async def create(request: Request):
    data = await receive(request)
    run_id = uuid.uuid4().hex
    folder = RUNS / run_id
    folder.mkdir()
    (folder / "clip.wav").write_bytes(data)
    try:
        info = sf.info(folder / "clip.wav")
        if not 1 <= info.duration <= 15:
            raise ValueError
        details = view(folder)
    except Exception:
        shutil.rmtree(folder)
        raise HTTPException(400, "That doesn't look like a ten-second recording.")
    for other in runs.values():
        other.task.cancel()  # only the latest recording can be continued
    runs[run_id] = Run(folder)
    runs[run_id].fingerprint = hashlib.sha256(data).digest()
    return {"id": run_id, "view": details}


@app.get("/api/runs/{run_id}/events")
async def events(run_id: str, request: Request, seen: int = 0):
    run = find(run_id)

    async def stream():
        sent = max(seen, int(request.headers.get("last-event-id", -1)) + 1)
        while True:
            changed = run.changed
            while sent < len(run.events):
                yield f"id: {sent}\ndata: {json.dumps(run.events[sent])}\n\n"
                sent += 1
            if run.finished:
                yield f"event: end\ndata: {json.dumps({'more': not run.over})}\n\n"
                return
            try:
                await asyncio.wait_for(changed.wait(), 15)
            except asyncio.TimeoutError:
                yield ": still here\n\n"

    return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.delete("/api/runs/{run_id}")
async def delete(run_id: str):
    run = find(run_id)
    run.task.cancel()
    await asyncio.gather(run.task, return_exceptions=True)
    shutil.rmtree(run.folder, ignore_errors=True)
    del runs[run_id]
    return {"deleted": True}


def picture(folder, name):
    if not re.fullmatch(r"[\w .-]+\.png", name) or not (folder / name).is_file():
        raise HTTPException(404)
    return FileResponse(folder / name)


@app.get("/api/runs/{run_id}/files/{name}")
def run_file(run_id: str, name: str):
    return picture(find(run_id).folder, name)


@app.get("/examples/{example}/{name}")
def example_file(example: str, name: str):
    if example not in json.loads((EXAMPLES / "order.json").read_text()):
        raise HTTPException(404)
    folder = EXAMPLES / example
    if name in ("clip.wav", "run.jsonl"):
        return FileResponse(folder / name)
    return picture(folder, name)


app.mount("/", StaticFiles(directory=HERE / "static", html=True))
