import { RunView, el } from "./run.js";
import { record, wav } from "./recorder.js";

const $ = (id) => document.getElementById(id);
const memory = { get: (k) => JSON.parse(sessionStorage.getItem(k) ?? "null"), set: (k, v) => sessionStorage.setItem(k, JSON.stringify(v)) };

// ---- Examples: show a recorded run, already finished ----
let shown;

async function showExample(example, button) {
  shown?.destroy();
  for (const b of $("picker").children) b.setAttribute("aria-pressed", b === button);
  const base = `examples/${example.id}/`;
  const view = shown = new RunView($("example-run"), { files: (name) => base + name, view: example.view, audio: base + "clip.wav" });
  view.busy("Loading the report");
  try {
    const response = await fetch(base + "run.jsonl");
    if (!response.ok) throw new Error(response.status);
    for (const line of (await response.text()).trim().split("\n")) view.handle(JSON.parse(line));
  } catch { return view.idle("This example couldn’t be loaded. Try another."); }
  const reveal = el("div", { class: "reveal" }, el("h3", {}, "Have you made your own guess?"), el("button", { type: "button", class: "primary", onclick: () => reveal.replaceChildren(
    el("h2", {}, example.answer), el("p", {}, example.story), el("p", { class: "hint" }, example.credit + " ", el("a", { href: example.link, target: "_blank", rel: "noopener" }, "Source"))) }, "Show me what it really was"));
  view.reportSlot.prepend(reveal);
}

const loadExamples = async () => { for (const example of await fetch("api/examples").then((r) => r.json())) {
  const button = el("button", { type: "button", "aria-pressed": false, onclick: () => showExample(example, button) }, example.name, el("small", {}, example.hint));
  $("picker").append(button);
} };
loadExamples().catch(() => $("picker").replaceChildren("The examples couldn’t be loaded. Try refreshing the page."));

// ---- Your recording ----
const show = (id) => ["consent", "recorder"].forEach((name) => { $(name).hidden = name !== id; });
const examplesOnly = (on) => { document.body.classList.toggle("examples-only", on); $("rejoin").hidden = !on; memory.set("declined", on); };
let clip, url, stopRecording;

function reset() {
  stopRecording?.();
  clip = null;
  if (url) URL.revokeObjectURL(url);
  url = null;
  $("rec-title").textContent = "Ready when you are";
  $("rec-text").textContent = "Your browser will ask to use the microphone. Recording starts straight after and stops by itself after ten seconds.";
  $("preview").hidden = $("analyse").hidden = $("again").hidden = $("rec-error").hidden = true;
  $("record").hidden = false;
  $("record").disabled = false;
  meter([]);
}

function meter(levels) {
  const canvas = $("meter"), g = canvas.getContext("2d"), wide = canvas.width / 200;
  g.clearRect(0, 0, canvas.width, canvas.height);
  g.fillStyle = "#6cb6ff";
  levels.forEach((level, i) => { const h = Math.max(3, Math.min(1, (20 * Math.log10(level + 1e-6) + 75) / 75) * 170); g.fillRect(i * wide, 90 - h / 2, wide - 2, h); });
}

function fail(text) { $("rec-error").textContent = text; $("rec-error").hidden = false; }

$("agree").onclick = () => { reset(); show("recorder"); };
$("decline").onclick = () => examplesOnly(true);
$("rejoin").onclick = () => { examplesOnly(false); if (!$("your-run").children.length) show("consent"); };
$("back").onclick = () => { reset(); show("consent"); };
$("again").onclick = () => { reset(); $("record").click(); };
$("record").onclick = async () => {
  $("rec-error").hidden = true;
  $("record").disabled = true;
  const levels = [];
  try {
    const recording = record(10, (level, left) => { levels.push(level); meter(levels); $("rec-title").textContent = `Recording: ${Math.ceil(left)} s left`; $("rec-text").textContent = "Make some noise, or don’t."; });
    stopRecording = recording.stop;
    const { samples, rate } = await recording.result;
    clip = wav(samples, rate);
    url = URL.createObjectURL(clip);
    $("preview").src = url;
    $("rec-title").textContent = "Got it";
    $("rec-text").textContent = "This is still only in your browser. Listen back, then decide.";
    $("record").hidden = true;
    $("preview").hidden = $("analyse").hidden = $("again").hidden = false;
  } catch (error) {
    if (error.name === "AbortError") return;
    reset();
    fail(error.name === "NotAllowedError" ? "Your browser blocked the microphone. Allow it in the address bar and try again, or use the examples." : error.name === "NotFoundError" ? "No microphone was found. You can use the examples instead." : "Recording didn’t work in this browser. You can use the examples instead.");
  }
};

$("analyse").onclick = async () => {
  $("analyse").disabled = true;
  try {
    const response = await fetch("api/runs", { method: "POST", headers: { "Content-Type": "audio/wav" }, body: clip });
    const body = await response.json();
    if (!response.ok) throw new Error(body.detail);
    memory.set("run", body);
    $("preview").pause();
    follow(body, url, clip);
  } catch (error) { fail(error.message === "Failed to fetch" ? "The server couldn’t be reached. Your recording is still here, so you can try again." : error.message); }
  $("analyse").disabled = false;
};

function follow({ id, view: details }, audio, recording) {
  show(null);
  const view = new RunView($("your-run"), { files: (name) => `api/runs/${id}/files/${name}`, view: details, audio });
  let armed = false, seen = 0, source;
  const remove = el("button", { type: "button", onclick: async () => {
    if (!armed) { armed = true; remove.textContent = "Really delete it?"; setTimeout(() => { armed = false; remove.textContent = "Delete my results"; }, 4000); return; }
    source.close();
    await fetch(`api/runs/${id}`, { method: "DELETE" });
    leave();
  } }, "Delete my results");
  const leave = () => { source.close(); view.destroy(); memory.set("run", null); reset(); show("consent"); };
  const replace = el("button", { type: "button", hidden: true, onclick: async () => { await fetch(`api/runs/${id}`, { method: "DELETE" }); leave(); show("recorder"); } }, "New recording");
  // The server deleted the clip when the last round ended, so send it again.
  const harder = el("button", { type: "button", class: "primary", hidden: true, onclick: async () => {
    harder.disabled = true;
    try {
      const response = await fetch(`api/runs/${id}/try-harder`, { method: "POST", headers: { "Content-Type": "audio/wav" }, body: recording });
      if (!response.ok) throw new Error((await response.json()).detail);
      harder.hidden = replace.hidden = true;
      view.busy("Going back for another look");
      listen();
    } catch (error) { view.idle(error.message === "Failed to fetch" ? "The server couldn’t be reached. Try again." : error.message); }
    harder.disabled = false;
  } }, "Try harder");
  view.controls.append(harder, replace, remove);
  view.busy("Sending your recording to the agent");
  const listen = () => {
    source = new EventSource(`api/runs/${id}/events?seen=${seen}`);
    source.onmessage = (e) => { seen = Number(e.lastEventId) + 1; view.handle(JSON.parse(e.data)); };
    source.addEventListener("end", (e) => { source.close(); replace.hidden = false; harder.hidden = !(recording && JSON.parse(e.data).more); });
    source.onerror = () => { if (source.readyState === EventSource.CLOSED) leave(); };
  };
  listen();
}

reset();
if (memory.get("declined")) examplesOnly(true);
if (memory.get("run")) follow(memory.get("run"));
