"""One analysis: Claude gets a clip, a few tools and a time budget, and everything it does becomes an event for the page."""
import asyncio
import base64
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

from claude_agent_sdk import (AssistantMessage, ClaudeAgentOptions, ClaudeSDKClient, ResultMessage, TextBlock, ThinkingBlock,
                              create_sdk_mcp_server, tool)

HERE = Path(__file__).parent
CACHE = Path(tempfile.gettempdir(), "sound-lab-cache").resolve()  # fonts and compiled code, shared between runs
MODEL = os.environ.get("SOUND_LAB_MODEL", "claude-opus-5-5")
BUDGET = int(os.environ.get("SOUND_LAB_SECONDS", "270"))
STATUSES = ["idea", "testing", "confirmed", "ruled_out"]
CONFIDENCE = ["speculative", "low", "medium", "high"]

REGION = {
    "type": "object",
    "description": "Where it is in the clip. Seconds, and Hz if it sits in a band.",
    "properties": {"start": {"type": "number"}, "end": {"type": "number"}, "low_hz": {"type": "number"}, "high_hz": {"type": "number"}},
    "required": ["start", "end"],
}


def obj(required, **properties):
    return {"type": "object", "properties": properties, "required": required}


TEXT = {"type": "string"}
SCHEMAS = {
    "python": obj(["purpose", "code"], purpose={**TEXT, "description": "What this checks, in under ten plain words. Learners see it."}, code=TEXT),
    "post_note": obj(["text"], text={**TEXT, "description": "One to three short sentences."},
                     figure={**TEXT, "description": "Name of a saved figure to show with it."}, region=REGION),
    "post_finding": obj(["id", "title", "text", "status", "confidence"], id={**TEXT, "description": "Short slug, used to revise it."},
                        title={**TEXT, "description": "Under nine words."}, text=TEXT, status={"enum": STATUSES}, confidence={"enum": CONFIDENCE},
                        region=REGION, figure=TEXT),
    "revise_finding": obj(["id", "status", "confidence", "why"], id=TEXT, status={"enum": STATUSES}, confidence={"enum": CONFIDENCE},
                          why={**TEXT, "description": "What the test showed. One or two sentences."}, title=TEXT, region=REGION, figure=TEXT),
    "final_report": obj(["headline", "summary", "sections", "limits", "try_next"],
                        headline={**TEXT, "description": "The best answer to: what is this a recording of? One sentence, under 20 words."},
                        summary={**TEXT, "description": "Two to four sentences."},
                        sections={"type": "array", "items": obj(["title", "text"], title=TEXT, text={**TEXT, "description": "Markdown."}, figure=TEXT)},
                        limits={"type": "array", "items": TEXT, "description": "What you could not tell, or might have wrong."},
                        try_next={"type": "array", "items": TEXT, "description": "Recordings or checks that would settle an open question."}),
}
DESCRIPTIONS = {
    "python": "Run Python on the clip. Returns what it prints, and shows you every figure it saves.",
    "post_note": "Post a short update to the learner's page.",
    "post_finding": "Put a claim on the findings board, pinned to the part of the clip it is about.",
    "revise_finding": "Update a finding after testing it: confirm it, rule it out, or change how sure you are.",
    "final_report": "Publish the final report. Call it once, when you have finished.",
}


def sandboxed(folder):
    """The command that runs the agent's Python. In the container that is isolation enough; on a Mac, sandbox-exec keeps it off the network and in its folder."""
    command = [sys.executable, "-B", "code.py"]
    if sys.platform == "darwin":
        home = Path.home()
        profile = (f'(version 1)(allow default)(deny network*)(deny file-write*)(allow file-write* (subpath "{folder.resolve()}") (subpath "{CACHE}") (literal "/dev/null"))'
                   f'(deny file-read* (subpath "{home}/.ssh") (subpath "{home}/.aws") (subpath "{home}/.claude") (subpath "{home}/Library/Keychains") (subpath "{home}/Documents") (subpath "{home}/Desktop"))')
        command = ["sandbox-exec", "-p", profile, *command]
    return command


async def run_code(folder, code, timeout=120):
    before = {p: p.stat().st_mtime for p in folder.glob("*.png")}
    (folder / "code.py").write_text("from lab import *\n" + code)
    env = {"PATH": os.environ["PATH"], "PYTHONPATH": str(HERE), "HOME": str(folder), "TMPDIR": str(folder), "MPLCONFIGDIR": str(CACHE),
           "NUMBA_CACHE_DIR": str(CACHE), "SOUND_LAB_MODELS": os.environ.get("SOUND_LAB_MODELS", "/models"), "OMP_NUM_THREADS": str(os.cpu_count() or 4)}
    CACHE.mkdir(exist_ok=True)
    process = await asyncio.create_subprocess_exec(*sandboxed(folder), cwd=folder, env=env, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        output, errors = await asyncio.wait_for(process.communicate(), timeout)
        ok = process.returncode == 0
        text = output.decode(errors="replace").strip()
        if not ok:
            text = f"{text}\n{errors.decode(errors='replace')[-1800:]}".strip()
        text = text.replace(str(folder.resolve()), ".")
    except asyncio.TimeoutError:
        process.kill()
        await process.wait()
        ok, text = False, f"Stopped after {timeout} seconds."
    except asyncio.CancelledError:
        process.kill()
        raise
    figures = [p for p in sorted(folder.glob("*.png")) if before.get(p) != p.stat().st_mtime and p.name != "base.png"]
    return ok, text, figures


async def analyse(folder, source, emit, another_round=None):
    """Run the agent on folder/clip.wav. emit(type, **data) receives each event. After a report, it waits for another_round(), then digs further."""
    started = time.monotonic()
    findings, reported = {}, False

    def reply(text, figures=()):
        elapsed = int(time.monotonic() - started)
        left = BUDGET - elapsed
        clock = f"[{elapsed} s used of {BUDGET}. " + ("Publish the final report now.]" if left < 60 else "Finish the tests you have, then report.]" if left < 110 else "Keep going.]")
        images = [{"type": "image", "mimeType": "image/png", "data": base64.b64encode(p.read_bytes()).decode()} for p in figures]
        return {"content": [{"type": "text", "text": f"{text}\n\n{clock}"}, *images]}

    def problem(text):
        return {"content": [{"type": "text", "text": text}], "is_error": True}

    def figure(args):
        name = args.get("figure")
        if not name:
            return None
        path = folder / f"{Path(name).stem}.png"
        return path.name if path.exists() else None

    count = 0

    async def python(args):
        nonlocal count
        count += 1
        number, begun = count, time.monotonic()
        emit("code", n=number, purpose=args["purpose"], code=args["code"])
        ok, text, figures = await run_code(folder, args["code"])
        emit("code_done", n=number, ok=ok, seconds=round(time.monotonic() - begun, 1), output=text[:6000], figures=[p.name for p in figures])
        return reply((text or "(no output)")[:14000] + ("\nFigures saved: " + ", ".join(p.stem for p in figures) if figures else ""), figures[:3])

    async def post_note(args):
        emit("note", text=args["text"], figure=figure(args), region=args.get("region"))
        return reply("Posted." if not args.get("figure") or figure(args) else "Posted, but there is no figure with that name.")

    async def post_finding(args):
        if args["id"] in findings:
            return problem("That finding exists: use revise_finding.")
        findings[args["id"]] = args
        emit("finding", **{k: args.get(k) for k in ("id", "title", "text", "status", "confidence", "region")}, figure=figure(args))
        return reply("Posted.")

    async def revise_finding(args):
        if args["id"] not in findings:
            return problem(f"No finding called {args['id']}. There are: {', '.join(findings) or 'none'}.")
        emit("revise", **{k: args.get(k) for k in ("id", "title", "status", "confidence", "why", "region")}, figure=figure(args))
        return reply("Updated.")

    async def final_report(args):
        nonlocal reported
        if reported:
            return problem("The report is already published. Stop here.")
        reported = True
        sections = [{**s, "figure": figure(s)} for s in args["sections"]]
        emit("report", **{k: args[k] for k in ("headline", "summary", "limits", "try_next")}, sections=sections)
        return {"content": [{"type": "text", "text": "Published. You have finished."}]}

    handlers = {"python": python, "post_note": post_note, "post_finding": post_finding, "revise_finding": revise_finding, "final_report": final_report}
    tools = [tool(name, DESCRIPTIONS[name], SCHEMAS[name])(handler) for name, handler in handlers.items()]
    options = ClaudeAgentOptions(
        model=MODEL, effort=os.environ.get("SOUND_LAB_EFFORT", "medium"), tools=[], setting_sources=[], strict_mcp_config=True,
        mcp_servers={"lab": create_sdk_mcp_server("lab", tools=tools)}, allowed_tools=[f"mcp__lab__{name}" for name in handlers],
        permission_mode="dontAsk", system_prompt=(HERE / "prompt.md").read_text().replace("{BUDGET}", str(BUDGET)), cwd=str(folder), max_turns=60,
        max_buffer_size=20_000_000, extra_args={"no-session-persistence": None})  # so no transcript is left on disk
    prompt = f"The clip is ready. {source} Your time starts now."
    number = 1
    async with ClaudeSDKClient(options) as client:
        while True:
            started, reported, already = time.monotonic(), False, count
            emit("start", model=MODEL.split(".")[-1], budget=BUDGET, round=number)
            async with asyncio.timeout(BUDGET + 210):
                await client.query(prompt)
                async for message in client.receive_response():
                    if isinstance(message, AssistantMessage):
                        for block in message.content:
                            if isinstance(block, ThinkingBlock):
                                emit("thinking")
                            elif isinstance(block, TextBlock) and block.text.strip() and not reported:
                                emit("note", text=block.text.strip(), figure=None, region=None)
                    elif isinstance(message, ResultMessage):
                        if message.is_error and not reported:
                            raise RuntimeError(message.result or message.subtype)
                        emit("done", seconds=int(time.monotonic() - started), turns=message.num_turns, programs=count - already, cost=message.total_cost_usd)
            if not reported:
                raise RuntimeError("The agent stopped before it wrote a report.")
            if not another_round:
                return
            await another_round()
            number += 1
            prompt = (HERE / "try-harder.md").read_text().replace("{BUDGET}", str(BUDGET))


if __name__ == "__main__":  # python agent.py <folder>: record a run for examples/<name>
    example = Path(sys.argv[1]).resolve()
    began = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="clip-") as temporary:  # the agent can see its folder's name, so it mustn't give the answer away
        folder = Path(temporary).resolve()
        shutil.copy(example / "clip.wav", folder)
        with open(folder / "run.jsonl", "w") as log:
            def emit(type, **data):
                log.write(json.dumps({"t": round(time.monotonic() - began, 2), "type": type, **data}, ensure_ascii=False) + "\n")
                log.flush()
                print(f"{time.monotonic() - began:6.1f}", type, str(data.get("purpose") or data.get("text") or data.get("why") or data.get("headline") or data.get("seconds") or "")[:200], flush=True)
            asyncio.run(analyse(folder, "You have not been told where it came from.", emit))
        for old in [p for p in example.glob("*.png") if p.name != "base.png"]:
            old.unlink()
        for new in [*folder.glob("*.png"), folder / "run.jsonl"]:
            shutil.copy(new, example)
