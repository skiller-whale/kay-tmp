// Draws one analysis from its events. Live runs and recorded examples go through exactly the same code.
const STATES = { idea: "Idea", testing: "Testing", confirmed: "Confirmed", ruled_out: "Ruled out" };
const SURE = { speculative: "a guess", low: "not very sure", medium: "fairly sure", high: "very sure" };

export function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (key === "class") node.className = value;
    else if (key in node && key !== "style") node[key] = value;
    else node.setAttribute(key, value);
  }
  node.append(...children.filter((child) => child != null));
  return node;
}

// Just enough Markdown for the agent's writing. Everything is escaped first.
export function markdown(text) {
  const inline = (s) => s.replace(/[&<>"]/g, (c) => `&#${c.charCodeAt(0)};`)
    .replace(/`([^`]+)`/g, "<code>$1</code>").replace(/\*\*(.+?)\*\*/g, "<b>$1</b>").replace(/(^|[^\w*])\*(?!\s)([^*]+?)\*(?!\w)/g, "$1<i>$2</i>");
  let html = "", list = null;
  const close = () => { if (list) html += `</${list}>`; list = null; };
  for (const line of String(text ?? "").split("\n")) {
    const item = line.match(/^\s*(?:([-*])|\d+[.)])\s+(.*)/);
    if (item) {
      const kind = item[1] ? "ul" : "ol";
      if (list !== kind) { close(); html += `<${list = kind}>`; }
      html += `<li>${inline(item[2])}</li>`;
    } else if (line.trim()) { close(); html += `<p>${inline(line.replace(/^#+\s*/, ""))}</p>`; }
  }
  close();
  return Object.assign(el("div", { class: "md" }), { innerHTML: html });
}

const zoom = el("dialog", { onclick: () => zoom.close() });
document.body.append(zoom);

export class RunView {
  constructor(host, { files, view, audio, canPlay = true }) {
    Object.assign(this, { files, view, findings: new Map(), codes: new Map(), stopAt: null });
    this.audio = new Audio(audio ?? "");
    this.activity = el("div", { class: "activity", role: "status" });
    this.clock = el("div", { class: "clock" });
    this.controls = el("div", { class: "actions" });
    this.reportSlot = el("div", { class: "slot" });
    this.board = el("div", { class: "board" });
    this.boardTitle = el("div", { class: "section-title board-title", hidden: true }, "Findings");
    this.feed = el("div", { class: "feed" });
    this.feedTitle = el("div", { class: "section-title", hidden: true }, "What the agent is doing, latest first");
    this.root = el("div", { class: "run" }, el("div", { class: "bar" }, this.activity, this.clock, this.controls),
      this.viewer(canPlay && audio), this.reportSlot, this.boardTitle, this.board, this.feedTitle, this.feed);
    host.replaceChildren(this.root);
  }

  viewer(playable) {
    const { peaks, top_hz: top, duration } = this.view, step = 1000 / peaks.length;
    const path = peaks.map((p, i) => `M${(i + .5) * step} ${20 - Math.max(.5, p * 19)}V${20 + Math.max(.5, p * 19)}`).join("");
    const wave = el("div");
    wave.innerHTML = `<svg class="wave" viewBox="0 0 1000 40" preserveAspectRatio="none" aria-hidden="true"><path d="${path}" stroke="#6cb6ff" stroke-width="1.3"/></svg>`;
    this.head = el("div", { class: "head", hidden: true });
    this.spec = el("div", { class: "spec" }, el("img", { src: this.files("base.png"), alt: "Spectrogram of the clip: time goes across, pitch goes up, and brighter means louder" }), this.head);
    for (const hz of (top > 8000 ? [200, 1000, 4000, 12000] : top > 1000 ? [200, 1000, 3000, 6000] : [100, 300, 600])) {
      this.spec.append(el("span", { class: "hz", style: `top:${this.y(hz)}%` }, hz < 1000 ? `${hz} Hz` : `${hz / 1000} kHz`));
    }
    const play = el("button", { type: "button", hidden: !playable, class: "primary", onclick: () => this.audio.paused || this.stopAt ? this.play(0) : this.audio.pause() }, "Play the full clip");
    this.audio.onplay = () => { this.tick(); };
    this.label = () => { play.textContent = this.audio.paused || this.stopAt ? "Play the full clip" : "Stop"; };
    this.audio.onpause = this.audio.onended = () => { this.label(); this.head.hidden = true; };
    this.playable = playable;
    return el("div", { class: "viewer" }, wave.firstChild, this.spec,
      el("div", { class: "foot" }, el("span", {}, "0 s"), play, el("span", {}, `${duration.toFixed(0)} s`)));
  }

  y(hz) { const mel = (f) => Math.log10(1 + f / 700); return 100 * (1 - mel(Math.max(0, Math.min(hz, this.view.top_hz))) / mel(this.view.top_hz)); }

  play(from, to = null) {
    document.querySelectorAll("audio").forEach((a) => a.pause());
    RunView.playing?.pause();
    RunView.playing = this.audio;
    this.audio.currentTime = from;
    this.stopAt = to;
    this.audio.play().then(this.label, () => {});
  }

  tick() {
    if (this.audio.paused) return;
    if (this.stopAt && this.audio.currentTime >= this.stopAt) return this.audio.pause();
    this.head.hidden = false;
    this.head.style.left = `${100 * this.audio.currentTime / this.view.duration}%`;
    requestAnimationFrame(() => this.tick());
  }

  busy(text, strong) { this.activity.className = "activity pulse"; this.activity.replaceChildren(text, strong ? el("b", {}, strong) : ""); }
  idle(text) { this.activity.className = "activity"; this.activity.textContent = text; }
  figure(name, alt) { return name ? el("img", { class: "fig", src: this.files(name), alt: alt || "Chart made by the agent", loading: "lazy", onclick: (e) => { zoom.replaceChildren(el("img", { src: e.target.src, alt: e.target.alt })); zoom.showModal(); } }) : null; }

  add(node) { node.classList.add("new"); this.feedTitle.hidden = false; this.feed.append(node); return node; }

  handle(e) {
    if (e.type === "start") this.began = e.t;
    if (this.budget && e.t != null && !this.root.classList.contains("finished")) this.clock.textContent = `${Math.floor((e.t - this.began) / 60)}:${String(Math.floor((e.t - this.began) % 60)).padStart(2, "0")}`;
    this[`on_${e.type}`]?.(e);
  }
  on_start(e) {
    this.budget = e.budget;
    this.busy("Getting started");
    if (!(e.round > 1)) return;
    this.root.classList.remove("finished");
    this.feedTitle.textContent = "What the agent is doing, latest first";
    this.report.classList.remove("new");
    const earlier = el("details", { class: "earlier" }, el("summary", {}, `Report from round ${e.round - 1}`));
    this.report.before(earlier);
    earlier.append(this.report);
    const working = el("details", { class: "earlier" }, el("summary", {}, `How the agent got there, round ${e.round - 1}`), el("div", { class: "feed" }, ...this.feed.children));
    this.root.append(working);
    this.root.classList.add("again");
  }
  on_thinking() { this.busy("Thinking about what it found"); }
  on_code(e) {
    this.busy("Running code: ", e.purpose);
    const node = this.add(el("details", { class: "code" }, el("summary", {}, "Ran code: ", el("b", {}, e.purpose)), el("pre", {}, e.code)));
    this.codes.set(e.n, node);
  }
  on_code_done(e) {
    this.busy("Thinking about what it found");
    const node = this.codes.get(e.n);
    node?.querySelector("summary").append(` (${e.ok ? `${e.seconds} s` : "failed"})`);
    if (e.output) node?.append(el("div", {}, "Result"), el("pre", {}, e.output));
    for (const name of e.figures) node?.append(this.figure(name));
  }
  on_note(e) { this.add(el("div", { class: "note" }, markdown(e.text), this.figure(e.figure, e.text))); this.busy("Thinking about what to do next"); }

  on_finding(e) {
    const f = { ...e, number: this.findings.size + 1 };
    f.card = el("div", { class: "finding" });
    f.history = el("div", { class: "history md", hidden: true });
    this.findings.set(e.id, f);
    this.boardTitle.hidden = false;
    this.board.append(f.card);
    this.draw(f);
    this.add(el("div", { class: "note" }, markdown(`New finding **${f.number}: ${e.title}**`), this.figure(e.figure, e.title)));
  }
  on_revise(e) {
    const f = this.findings.get(e.id);
    if (!f) return;
    const verb = { confirmed: "Confirmed", ruled_out: "Ruled out", testing: "Still testing", idea: "Still an idea" }[e.status];
    for (const key of ["status", "confidence", "title", "region"]) if (e[key]) f[key] = e[key];
    const line = markdown(`**${verb}:** ${e.why}`);
    f.history.hidden = false;
    f.history.append(...line.children);
    this.draw(f);
    this.add(el("div", { class: "note" }, markdown(`**${verb}, finding ${f.number}: ${f.title}.** ${e.why}`), this.figure(e.figure, f.title)));
  }
  draw(f) {
    const { region: r } = f;
    f.card.className = `finding ${f.status}`;
    void f.card.offsetWidth;
    f.card.classList.add("new");
    const listen = r && r.end - r.start < this.view.duration * .9 && this.playable ? el("button", { type: "button", class: "quiet", onclick: () => this.play(Math.max(0, r.start - .15), Math.max(r.end, r.start + .4) + .15) }, `Play ${r.start.toFixed(1)} to ${r.end.toFixed(1)} s`) : null;
    f.card.replaceChildren(el("div", { class: "top" }, el("span", { class: "num" }, String(f.number)), el("h4", {}, f.title), el("span", { class: "state" }, `${STATES[f.status]}${f.status === "ruled_out" ? "" : `, ${SURE[f.confidence]}`}`)),
      markdown(f.text), f.history, listen ? el("div", {}, listen) : "");
    f.mark?.remove();
    if (!r || r.low_hz >= this.view.top_hz) return;
    const left = 100 * Math.max(0, r.start) / this.view.duration, right = 100 * Math.min(r.end, this.view.duration) / this.view.duration;
    const top = this.y(r.high_hz ?? this.view.top_hz), bottom = this.y(r.low_hz ?? 0);
    if ((right - left) * (bottom - top) > 7000) return; // it's about the whole clip
    f.at = [left, Math.min(top, 93)];
    const light = (on) => { f.mark.classList.toggle("on", on); f.card.classList.toggle("on", on); };
    f.mark = el("button", { type: "button", class: `mark ${f.status}`, title: f.title, style: `left:${left}%;width:${right - left}%;top:${Math.min(top, 93)}%;height:${Math.max(7, bottom - top)}%`,
      onclick: () => { f.card.scrollIntoView({ behavior: "smooth", block: "end" }); f.card.classList.remove("new"); void f.card.offsetWidth; f.card.classList.add("new"); },
      onmouseenter: () => light(true), onmouseleave: () => light(false) }, el("i", {}, String(f.number)));
    f.card.onmouseenter = () => light(true);
    f.card.onmouseleave = () => light(false);
    this.spec.append(f.mark);
    this.spreadNumbers();
  }

  // Slide numbers sideways until none of them cover each other.
  spreadNumbers() {
    const width = this.spec.clientWidth, height = this.spec.clientHeight, placed = [];
    for (const f of this.findings.values()) {
      if (!f.mark?.isConnected) continue;
      const left = f.at[0] / 100 * width, y = f.at[1] / 100 * height;
      const free = (x) => x >= 0 && x <= width - 20 && placed.every((o) => Math.abs(o.x - x) >= 21 || Math.abs(o.y - y) >= 19);
      let shift = 0;
      for (let n = 0; n < 60 && !free(left + shift); n++) shift = (n % 2 ? -1 : 1) * 7 * (1 + (n >> 1));
      placed.push({ x: left + shift, y });
      f.mark.querySelector("i").style.marginLeft = `${shift}px`;
    }
  }

  on_report(e) {
    const list = (title, items) => items?.length ? el("section", {}, el("h3", {}, title), markdown(items.map((i) => `- ${i}`).join("\n"))) : null;
    this.report = el("article", { class: "report new" }, el("h2", {}, e.headline), Object.assign(markdown(e.summary), { className: "md lead" }),
      ...e.sections.map((s) => el("section", {}, el("h3", {}, s.title), markdown(s.text), this.figure(s.figure, s.title))),
      el("div", { class: "pair" }, list("What it couldn’t tell", e.limits), list("What to try next", e.try_next)));
    this.reportSlot.prepend(this.report);
    this.finish("Report ready");
  }
  on_done(e) { this.idle(`Finished in ${Math.floor(e.seconds / 60)} min ${e.seconds % 60} s, after running ${e.programs} programs`); this.clock.textContent = ""; }
  on_error(e) { this.finish(e.text); this.activity.classList.add("error"); }
  finish(text) {
    this.root.classList.add("finished");
    this.feedTitle.textContent = "How the agent got there";
    this.idle(text);
  }
  destroy() { this.audio.pause(); this.root.remove(); }
}
