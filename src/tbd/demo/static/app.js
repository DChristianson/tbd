// The demo's pages: the experiment builder, the results cube and the game
// inspector. Everything shown comes from the local demo server (tbd.demo.server);
// nothing is loaded from the network.
"use strict";

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g,
  (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const pick = (list) => list[Math.floor(Math.random() * list.length)];

async function api(path, body) {
  const res = await fetch(path, body === undefined ? {} :
    { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || `${res.status} ${res.statusText}`);
  return data;
}

// ---------------------------------------------------------------- the builder

// The ingredients only help a viewer write a sentence. The sentence is what
// is sent, and it can be edited to say anything.
const WORDS = {
  character: ["a caveman", "a robot", "a frog", "a penguin", "an astronaut", "a knight", "a chicken",
    "a submarine", "a ghost", "a mail carrier", "a tightrope walker", "a bee"],
  action: ["dodges", "fights", "shoots", "chases", "catches", "collects", "outruns", "jumps over",
    "sneaks past", "weaves between", "escapes", "hunts", "herds", "rescues", "blocks", "bounces off"],
  foe: ["rocks", "electrical hazards", "traffic", "seals", "asteroids", "dragons", "foxes", "sea mines",
    "flashlights", "angry dogs", "gusts of wind", "raindrops"],
  // The second action: what the character is doing in the place.
  journey: ["crossing", "escaping", "exploring", "racing through", "sneaking through", "defending",
    "guarding", "climbing", "digging under", "flying over", "delivering mail across", "searching",
    "patrolling", "lost in"],
  location: ["a dangerous prehistoric landscape", "a busy factory floor", "a busy highway", "a field of ice",
    "a field of space junk", "a castle courtyard", "a farmyard", "a deep ocean trench",
    "a haunted hallway", "a quiet suburban street", "a circus tent", "a stormy meadow"],
};
const STARTERS = [
  ["a caveman", "dodges", "rocks", "crossing", "a dangerous prehistoric landscape"],
  ["a robot", "dodges", "electrical hazards", "crossing", "a busy factory floor"],
  ["a frog", "dodges", "traffic", "crossing", "a busy highway"],
];
const PARTS = ["character", "action", "foe", "journey", "location"];
const LABELS = { character: "character", action: "action", foe: "foe", journey: "second action", location: "location" };
const sentence = (w) => `Make a game where ${w[0]} ${w[1]} ${w[2]} ${w[3]} ${w[4]}.`;

let pool = null;

function buildIdeas() {
  $("ideas").innerHTML = STARTERS.map((_, i) => `
    <div class="idea" data-idea="${i}">
      <h2><label class="use"><input type="checkbox" checked aria-label="Use idea ${"ABC"[i]} in this run">
        Game idea ${"ABC"[i]}</label></h2>
      ${PARTS.map((p) => `<label>${LABELS[p]}<select data-part="${p}">${
        WORDS[p].map((w) => `<option>${esc(w)}</option>`).join("")}</select></label>`).join("")}
      <textarea spellcheck="false" aria-label="The prompt sentence for idea ${"ABC"[i]}"></textarea>
      <button type="button" data-shuffle="${i}">Randomize</button>
    </div>`).join("");
  document.querySelectorAll(".idea").forEach((card, i) => {
    setIdea(card, STARTERS[i]);
    card.querySelectorAll("select").forEach((s) => s.addEventListener("change", () => compose(card)));
    card.querySelector("button").addEventListener("click", () => shuffle(card));
    // An idea left out of the run stays on the page, dimmed, to be put back.
    card.querySelector(".use input").addEventListener("change", (e) => {
      card.classList.toggle("off", !e.target.checked);
      updateCount();
    });
  });
}

function setIdea(card, words) {
  card.querySelectorAll("select").forEach((s, k) => {
    if (!WORDS[PARTS[k]].includes(words[k])) s.add(new Option(words[k]));
    s.value = words[k];
  });
  compose(card);
}
function compose(card) {
  card.querySelector("textarea").value = sentence([...card.querySelectorAll("select")].map((s) => s.value));
}
function shuffle(card) { setIdea(card, PARTS.map((p) => pick(WORDS[p]))); }

function buildModels() {
  const names = pool.models.map((m) => m.name);
  // "(no model)" comes first in each list, so leaving a model out is easy to find.
  $("models").innerHTML = [0, 1, 2].map((i) => `<select data-model="${i}" aria-label="Model ${i + 1}">
    <option value="">(no model)</option>${
    pool.models.map((m) => `<option value="${esc(m.name)}">${esc(m.name)}${m.maker ? " · " + esc(m.maker) : ""}</option>`).join("")
  }</select>`).join("");
  document.querySelectorAll("#models select").forEach((s, i) => {
    s.value = names[i] || "";
    s.addEventListener("change", updateCount);
  });
}
function rollDice() {
  const names = pool.models.map((m) => m.name).sort(() => Math.random() - 0.5);
  document.querySelectorAll("#models select").forEach((s, i) => { s.value = names[i] || ""; });
  updateCount();
}
function chosenModels() {
  return [...new Set([...document.querySelectorAll("#models select")].map((s) => s.value).filter(Boolean))];
}
// Each idea in the run, with the ingredients its menus show. The server takes
// a word from them only while the sentence still contains it, so an edited
// sentence falls back to a model naming its character and foe (tbd.demo.report).
function chosenCards() {
  return [...document.querySelectorAll(".idea")].filter((card) => card.querySelector(".use input").checked)
    .map((card) => ({
      idea: card.querySelector("textarea").value.trim(),
      ingredients: Object.fromEntries([...card.querySelectorAll("select")].map((s) => [s.dataset.part, s.value])),
    })).filter((c) => c.idea);
}
function chosenIdeas() { return chosenCards().map((c) => c.idea); }
const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
function updateCount() {
  const ideas = chosenIdeas().length, models = chosenModels().length, samples = Number($("samples").value || 0);
  const n = ideas * models * samples;
  $("count").textContent = `${plural(ideas, "idea")} × ${plural(models, "model")} × ${plural(samples, "sample")} = ${plural(n, "game")}`;
  $("run").disabled = n === 0;
}

function buildOptions() {
  const d = pool.defaults || {}, lim = pool.limits || { samples: 3, retries: 3 };
  const fill = (el, max, from, value) => {
    el.innerHTML = "";
    for (let v = from; v <= max; v++) el.add(new Option(String(v), String(v)));
    el.value = String(value);
  };
  fill($("samples"), lim.samples, 1, d.samples || 3);
  fill($("retries"), lim.retries, 0, d.retries == null ? 1 : d.retries);
  $("limit").value = Math.round((d.time_limit_s || 480) / 60);
  $("fix").checked = !!d.fix_syntax;
  // The conditions the fact store has facts for (tbd.demo.server.fact_conditions).
  // "agent" appears once a person accepts a fact the debugging agent found.
  const NOTES = { none: "none", contributed: "contributed", discovered: "discovered",
    both: "contributed and discovered", agent: "found by the debugging agent" };
  $("facts").innerHTML = "";
  for (const c of pool.facts || ["none", "contributed"]) $("facts").add(new Option(NOTES[c] || c, c));
  $("facts").value = d.facts || "none";
  $("samples").addEventListener("change", updateCount);
}

async function startRun() {
  $("builder-error").hidden = true;
  $("run").disabled = true;
  try {
    const cards = chosenCards();
    const run = await api("/api/runs", {
      ideas: cards.map((c) => c.idea), ingredients: cards.map((c) => c.ingredients),
      models: chosenModels(), samples: Number($("samples").value),
      retries: Number($("retries").value), fix_syntax: $("fix").checked, facts: $("facts").value,
      time_limit_s: Number($("limit").value) * 60,
    });
    location.hash = `#/run/${run.id}`;
  } catch (e) {
    $("builder-error").textContent = e.message;
    $("builder-error").hidden = false;
  }
  updateCount();
}

async function showSaved() {
  let list = [];
  try { list = (await api("/api/runs")).runs; } catch (e) { /* the list stays empty */ }
  $("saved").innerHTML = list.length ? list.map((r) => {
    const c = r.counts || {};
    return `<li><a href="#/run/${esc(r.id)}">${esc(r.id)}</a>${
      r.relaunch ? ' <span class="badge assisted">debugger-assisted</span>' : ""}
      <span>${r.total} games: ${c.passed || 0} passed, ${c.fails_check || 0} fail the check, ${c.no_rom || 0} no ROM${
        r.state === "active" ? " · running now" : ""}</span>
      <small>${esc(r.models.join(", "))} · ${esc(r.ideas[0])}${r.ideas.length > 1 ? " …" : ""}</small></li>`;
  }).join("") : "<li><small>No saved runs yet.</small></li>";
}

async function showBuilder() {
  document.body.classList.remove("runpage");
  $("cubeview").hidden = true;
  $("builder").hidden = false;
  $("crumbs").textContent = "";
  if (!pool) {
    try { pool = await api("/api/pool"); } catch (e) {
      $("builder-error").textContent = `The demo server did not answer: ${e.message}`;
      $("builder-error").hidden = false;
      return;
    }
    buildIdeas(); buildModels(); buildOptions();
    document.querySelectorAll(".idea textarea").forEach((t) => t.addEventListener("input", updateCount));
  }
  updateCount();
  showSaved();
}

// ---------------------------------------------------------------- the debugging queue

// Games with no ROM, and playthroughs sent from the inspector, are requests to
// the debugging agent (tbd.demo.debug). The run page's sidebar lists the
// run's requests, newest first; a request opens to show its recommendation.
// A request's game opens in the inspector.
let debugTimer = null, debugSig = "", openReq = null;
const DEBUG_STATE = { queued: "queued", running: "running", done: "done", failed: "failed" };
const reqKey = (r) => `${r.run}/${r.id}`;

function debugOutcome(r) {
  if (r.state === "failed") return `<span class="bad">failed: ${esc(r.error || "")}</span>`;
  if (r.state !== "done") return "";
  if (r.unfixable) return `can't be fixed: ${esc(r.unfixable)}`;
  const parts = [];
  if (r.facts) parts.push(`${r.facts} fact${r.facts > 1 ? "s" : ""}, fix ${
    r.verified ? '<span class="ok">verified</span>' : '<span class="bad">did not pass</span>'}${
    r.replaced ? ' <span class="bad">but replaces the program</span>' : ""}`);
  if (r.prompt) parts.push("prompt changes");
  for (const x of r.relaunches || []) {
    parts.push(`<a href="#/run/${esc(x.run)}">relaunched with ${esc(usesText(x.uses))}</a>: ${
      x.state ? `<span class="${x.state === "passed" ? "ok" : x.state === "no_rom" || x.state === "fails_check" ? "bad" : ""}">${
        esc(STATE_TEXT[x.state] || x.state)}</span>` : "starting"}`);
  }
  return parts.join(" · ");
}

const usesText = (uses) => uses.map((u) => u === "facts" ? "the facts" : "the revised prompt").join(" and ");

// A launch is a new run of one game: the same model and idea, given the
// recommendation (tbd.demo.relaunch). It is shown as debugger-assisted.
async function launch(r, uses, el) {
  el.textContent = "Starting…";
  try {
    const state = await api(`/api/debug/${encodeURIComponent(r.run)}/${encodeURIComponent(r.id)}/relaunch`,
      { facts: uses.includes("facts"), prompt: uses.includes("prompt") });
    location.hash = `#/run/${state.id}`;
  } catch (e) {
    el.innerHTML = `<span class="bad">${esc(e.message)}</span>`;
  }
}

async function debugDetail(r) {
  const v = await api(`/api/debug/${encodeURIComponent(r.run)}/${encodeURIComponent(r.id)}`);
  const rec = v.recommendation, ver = v.verification;
  const file = (p) => `/files/${encodeURIComponent(r.run)}/debug/${encodeURIComponent(r.id)}/${p}`;
  const out = [`<p class="sub">${esc(r.game.idea_text)}</p>`,
    `<p class="sub">${esc(r.grade.category || "")}${r.grade.detail ? ": " + esc(String(r.grade.detail).slice(0, 300)) : ""}</p>`,
    `<p class="sub"><a href="#" data-game="${esc(r.game.idea)}-${run ? run.models.findIndex((m) => m.name === r.game.model) : -1}-${esc(r.game.sample)}">open the game</a> · <a href="${file("instructions.md")}">instructions</a></p>`];
  if (rec) {
    out.push(`<h4>Diagnosis</h4><p>${esc(rec.diagnosis)}</p>`);
    if (rec.facts && rec.facts.length) {
      out.push(`<h4>Facts</h4><ul>${rec.facts.map((f) => `<li>${esc(f.text)} <small>(${esc(f.problem)}${
        f.citations && f.citations.length ? "; " + f.citations.map(esc).join("; ") : ""})</small></li>`).join("")}</ul>`);
      if (ver) out.push(`<p>Fix: ${ver.passed ? '<span class="ok">assembles and passes the check</span>'
        : `<span class="bad">${esc(ver.category)}${ver.detail ? ": " + esc(ver.detail) : ""}</span>`}${
        ver.rom ? ` · <a href="${file(ver.rom)}" download="fixed.bin">ROM</a>` : ""} · <a href="${file("out/fixed.asm")}">program</a></p>`);
      const ch = ver && ver.change;
      if (ch) out.push(ch.from_scratch
        ? '<p class="bad">The model wrote no program, so the fix was written from scratch.</p>'
        : `<p${ch.replaced ? ' class="bad"' : ""}>The fix keeps ${Math.round(ch.similarity * 100)}% of the model's program (${
          ch.lines_changed} lines changed)${ch.replaced ? ", so it may not show what the model got wrong" : ""}.</p>`);
    }
    if (rec.prompt) {
      out.push(`<h4>Prompt changes</h4><ul>${(rec.prompt.changes || []).map((c) => `<li>${esc(c)}</li>`).join("")}</ul>`);
      out.push(`<details><summary>The revised prompt</summary><pre class="prompt">${esc(rec.prompt.text)}</pre></details>`);
    }
    if (rec.unfixable) out.push(`<h4>Can't be fixed</h4><p>${esc(rec.unfixable)}</p>`);
  }
  // Facts are offered only when their fix passed the server's check.
  const can = v.launch || {}, choices = [];
  if (can.facts) choices.push(["facts"]);
  if (can.prompt) choices.push(["prompt"]);
  if (can.facts && can.prompt) choices.push(["facts", "prompt"]);
  if (choices.length) {
    out.push(`<h4>Launch against ${esc(r.game.model)}</h4><p class="launch">${choices.map((u) =>
      `<button type="button" data-launch="${u.join(",")}">With ${esc(usesText(u))}</button>`).join(" ")}</p>
      <p class="sub launch-status">A new game for the same model and idea, shown as debugger-assisted and never counted as the model's own result.</p>`);
  }
  // What the window can play: the fix's ROM (when it had facts and
  // assembled), and the model's own ROM (a playthrough, or a game that ran but
  // failed the check).
  const play = [];
  if (rec && rec.facts && rec.facts.length && ver && ver.rom) play.push({ url: file(ver.rom), label: "Play the fix" });
  if (((v.request && v.request.inputs) || []).includes("game.rom")) play.push({ url: file("inputs/game.rom"), label: "Play the model's game" });
  return { html: out.join(""), play };
}

async function showDebug(runId) {
  clearTimeout(debugTimer);
  if (location.hash !== `#/run/${runId}`) return;
  try {
    const data = await api("/api/debug");
    data.requests = data.requests.filter((r) => r.run === runId);
    // The agent is the server's own (--debugger), or a worker elsewhere (the
    // Mac) that says it is alive through a heartbeat file.
    const w = data.worker;
    const ago = (s) => s < 90 ? `${s} seconds` : s < 5400 ? `${Math.round(s / 60)} minutes` : `${Math.round(s / 3600)} hours`;
    $("debugq-status").textContent = data.debugger
      ? `Agent: ${data.debugger}, in the demo server. Games with no ROM are sent here as they finish.`
      : w && w.inferred
        ? (w.running
          ? `Agent: ${w.backend}, working on ${w.running} request${w.running > 1 ? "s" : ""} now. Games with no ROM are sent here as they finish.`
          : `Agent: ${w.backend}, last active ${ago(w.age_s)} ago. Restart the worker to see here whether it is still running.`)
      : w && w.alive
        ? `Agent: ${w.backend} on ${w.host}, ${w.parallel} at a time${w.running ? `, ${w.running} running now` : ""}. Games with no ROM are sent here as they finish.`
        : w
          ? `The debugging worker on ${w.host} ${w.stopped ? "stopped" : "was last seen"} ${ago(w.age_s)} ago. Requests wait in the queue until it runs again.`
          : "No debugging worker has run on these runs yet. Start one on the Mac (docs/demo.md); until then requests wait in the queue.";
    const list = data.requests;
    const sig = JSON.stringify(list);
    if (sig !== debugSig) {
      debugSig = sig;
      $("debugq").innerHTML = list.length ? list.map((r) => `<li data-key="${esc(reqKey(r))}" tabindex="0">
        <div class="head"><span class="badge ${esc(r.state)}">${esc(DEBUG_STATE[r.state] || r.state)}</span>
          <span>${esc(r.kind === "playthrough" ? "Playthrough" : "No ROM")} · ${esc(r.game.model)} · idea ${"ABC"[r.game.idea] || ""}, sample ${r.game.sample + 1}${
          r.truncated ? " · reply cut off" : ""}</span></div>
        <p class="sub">${debugOutcome(r)}</p></li>`).join("")
        : "<li><small>No requests from this run yet.</small></li>";
      for (const li of document.querySelectorAll("#debugq > li[data-key]")) {
        const r = list.find((x) => reqKey(x) === li.dataset.key);
        li.addEventListener("click", () => openRequest(r));
        li.addEventListener("keydown", (e) => { if (e.key === "Enter") openRequest(r); });
      }
    }
    // The open request's window follows its state (queued, running, done).
    if (openReq) {
      const r = list.find((x) => reqKey(x) === reqKey(openReq));
      if (r && r.state !== openReq.state) refreshRequest(r);
    }
  } catch (e) {
    $("debugq-status").textContent = `Could not read the queue: ${e.message}`;
  }
  debugTimer = setTimeout(() => showDebug(runId), 3000);
}

// ---------------------------------------------------------------- the cube

const GAP = { x: 215, y: 180, z: 240 };
const CELL = { w: 160, h: 131 };     // .cell in style.css
const PERSPECTIVE = 1700;            // .stage in style.css
const HOME = { rx: -18, ry: -32, zoom: 1 };
// fit: the zoom follows the stage's size (fitZoom) until the viewer zooms by hand.
let view = { ...HOME, fit: true };
let run = null, timer = null, cellEls = new Map(), openKey = null, dragged = false;

const keyOf = (c) => `${c.idea}-${c.model}-${c.sample}`;
const fileUrl = (path) => `/files/${run.id}/${path.split("/").map(encodeURIComponent).join("/")}`;
const STATE_TEXT = { pending: "waiting", running: "running", passed: "passed",
  fails_check: "runs, fails the check", no_rom: "no ROM" };

function place() {
  $("cube").style.transform = `scale(${view.zoom}) rotateX(${view.rx}deg) rotateY(${view.ry}deg)`;
  // Every cell and label turns back to face the viewer, so thumbnails stay readable.
  const face = `rotateY(${-view.ry}deg) rotateX(${-view.rx}deg)`;
  document.querySelectorAll("#cube [data-pos]").forEach((el) => {
    el.style.transform = `translate3d(${el.dataset.pos}) ${face}`;
  });
}

// The zoom at which the whole cube fits the stage, with a margin. Each cell's
// centre is turned as the cube is (rotateY, then rotateX), and scaled by the
// perspective for its depth; the cell itself faces the viewer, so it adds its
// own half size, at that scale, around the centre.
function fitZoom() {
  const stage = $("stage");
  if (!run || !stage.clientWidth || !stage.clientHeight) return 1;
  const ry = view.ry * Math.PI / 180, rx = view.rx * Math.PI / 180;
  let halfW = 0, halfH = 0;
  for (const i of [0, run.ideas.length - 1]) for (const m of [0, run.models.length - 1])
    for (const sm of [0, run.samples - 1]) {
      const [x, y, z] = pos(i, m, sm).split(",").map((v) => parseFloat(v));
      const x1 = x * Math.cos(ry) + z * Math.sin(ry), z1 = -x * Math.sin(ry) + z * Math.cos(ry);
      const y2 = y * Math.cos(rx) - z1 * Math.sin(rx), z2 = y * Math.sin(rx) + z1 * Math.cos(rx);
      const k = PERSPECTIVE / Math.max(PERSPECTIVE - z2, 1);
      halfW = Math.max(halfW, (Math.abs(x1) + CELL.w / 2) * k);
      halfH = Math.max(halfH, (Math.abs(y2) + CELL.h / 2) * k);
    }
  const z = 0.9 * Math.min(stage.clientWidth / (2 * halfW), stage.clientHeight / (2 * halfH));
  return Math.max(0.15, Math.min(2.4, z));
}

// Fit the cube to the stage again, unless the viewer has zoomed by hand.
function refit() {
  if (view.fit) view.zoom = fitZoom();
  place();
}

function pos(i, m, s) {
  const x = (m - (run.models.length - 1) / 2) * GAP.x;
  const y = (i - (run.ideas.length - 1) / 2) * GAP.y;
  const z = ((run.samples - 1) / 2 - s) * GAP.z;   // sample 1 is nearest
  return `${x}px, ${y}px, ${z}px`;
}

function buildCube() {
  const cube = $("cube");
  cube.innerHTML = "";
  cellEls = new Map();
  for (const c of run.cells) {
    const el = document.createElement("div");
    el.dataset.pos = pos(c.idea, c.model, c.sample);
    el.addEventListener("click", () => { if (!dragged) openInspector(keyOf(c)); });
    cube.appendChild(el);
    cellEls.set(keyOf(c), el);
  }
  // The axes are named in the legend beside the cube, which stays put.
  $("legend").innerHTML =
    `<h3>Ideas (rows)</h3>${run.ideas.map((t, i) => `<p><b>${"ABC"[i]}</b> ${esc(t)}</p>`).join("")}
     <h3>Models (columns)</h3>${run.models.map((m) => `<p>${esc(m.name)}${m.maker ? " · " + esc(m.maker) : ""}</p>`).join("")}
     <h3>Samples (depth)</h3><p>${run.samples} of each game, sample 1 nearest</p>
     <h3>States</h3>
     <p><span class="key" style="border-color:var(--pass)"></span>passed the check</p>
     <p><span class="key" style="border-color:var(--warn)"></span>runs, but fails the check</p>
     <p><span class="key" style="border-color:var(--fail)"></span>no ROM</p>
     <p><span class="key" style="border-color:var(--run)"></span>running</p>`;
  refit();
}

function paintCells() {
  for (const c of run.cells) {
    const el = cellEls.get(keyOf(c));
    const sig = `${c.state}|${c.screenshot}|${c.name}|${c.attempts.length}`;
    if (!el || el.dataset.sig === sig) continue;
    el.dataset.sig = sig;
    el.className = `cell ${c.state}`;
    el.title = `${"ABC"[c.idea]} · ${run.models[c.model].name} · sample ${c.sample + 1}: ${STATE_TEXT[c.state]}`;
    const tag = c.name ? `<div class="tag">${esc(c.name)}</div>` : "";
    if (c.screenshot) el.innerHTML = `<img src="${fileUrl(c.screenshot)}" alt="" draggable="false">${tag}`;
    else if (c.state === "no_rom") el.innerHTML = `<div class="mark">✕</div>${tag}`;
    else {
      // Until the game arrives, the frame says which game it will be.
      const who = `<b>${"ABC"[c.idea]}</b><span>${esc(run.models[c.model].name)}</span><span>sample ${c.sample + 1}</span>`;
      const doing = c.state === "running" ? `<em>attempt ${c.attempts.length + 1}</em>` : `<em>waiting</em>`;
      el.innerHTML = `<div class="mark who">${who}${doing}</div>`;
    }
  }
  const done = run.cells.filter((c) => c.state !== "pending" && c.state !== "running").length;
  const n = run.counts;
  $("progress").textContent = `${done} / ${run.total} complete`;
  $("counts").textContent = `${n.passed || 0} passed · ${n.fails_check || 0} fail the check · ${n.no_rom || 0} no ROM` +
    (n.running ? ` · ${n.running} running` : "") + (run.state === "active" ? "" : " · run finished");
  $("cancel").hidden = run.state !== "active";
  const failed = Object.entries(run.agents).filter(([, a]) => a.state === "failed");
  $("run-error").hidden = failed.length === 0;
  $("run-error").textContent = failed.map(([name, a]) => `Agent ${name}: ${a.error}`).join("  ");
  if (openKey) {
    const c = run.cells.find((x) => keyOf(x) === openKey);
    if (c && !emulator && $("inspector").dataset.sig !== cellSig(c)) renderInspector(c);
  }
}

async function refresh(id) {
  try {
    const next = await api(`/api/runs/${id}`);
    const fresh = !run || run.id !== next.id || run.total !== next.total;
    run = next;
    if (fresh) buildCube();
    paintCells();
    showAssisted();
  } catch (e) {
    $("run-error").textContent = `Could not read the run: ${e.message}`;
    $("run-error").hidden = false;
  }
  clearTimeout(timer);
  if (location.hash === `#/run/${id}` && (!run || run.id !== id || run.state === "active")) {
    timer = setTimeout(() => refresh(id), 1500);
  }
}

// A relaunch (tbd.demo.relaunch) says what it is and where it came from.
function showAssisted() {
  const r = run && run.relaunch;
  $("assisted").hidden = !r;
  if (!r) return;
  $("assisted").innerHTML = `<span class="badge assisted">debugger-assisted</span>
    ${esc(r.game.model)} again on idea “${esc(r.game.idea_text)}”, given ${esc(usesText(r.uses))} the debugging agent
    recommended after its game in <a href="#/run/${esc(r.run)}">${esc(r.run)}</a> (${esc(r.kind === "playthrough" ? "a playthrough" : "no ROM")}, request ${esc(r.request)}).
    This game is not counted as the model's own result.${r.facts.length ? `<br><small>${r.facts.map((f) =>
      `[${esc(f.fact_id)}] ${esc(f.text)}`).join("<br>")}</small>` : ""}`;
}

function showCube(id) {
  document.body.classList.add("runpage");
  $("builder").hidden = true;
  $("cubeview").hidden = false;
  $("crumbs").innerHTML = `<a href="#/" style="color:inherit">← new experiment</a> · ${esc(id)}`;
  if (!run || run.id !== id) {
    run = null; $("cube").innerHTML = ""; $("legend").innerHTML = ""; $("assisted").hidden = true;
    $("debugq").innerHTML = ""; debugSig = "";
  }
  refresh(id);
  showDebug(id);
}

function setupStage() {
  const stage = $("stage");
  let from = null;
  stage.addEventListener("pointerdown", (e) => {
    from = { x: e.clientX, y: e.clientY, rx: view.rx, ry: view.ry };
    dragged = false;
  });
  window.addEventListener("pointermove", (e) => {
    if (!from) return;
    const dx = e.clientX - from.x, dy = e.clientY - from.y;
    if (Math.abs(dx) + Math.abs(dy) > 5) { dragged = true; stage.classList.add("dragging"); }
    view.ry = from.ry + dx * 0.4;
    view.rx = Math.max(-85, Math.min(85, from.rx - dy * 0.4));
    place();
  });
  window.addEventListener("pointerup", () => {
    from = null;
    stage.classList.remove("dragging");
    setTimeout(() => { dragged = false; }, 0);   // after the click this release makes
  });
  stage.addEventListener("wheel", (e) => {
    e.preventDefault();
    view.zoom = Math.max(0.15, Math.min(2.4, view.zoom * (e.deltaY < 0 ? 1.08 : 0.93)));
    view.fit = false;
    place();
  }, { passive: false });
  $("reset-view").addEventListener("click", () => { view = { ...HOME, fit: true }; refit(); });
  // The window, the browser's zoom or the column beside it changes the stage's
  // size: fit the cube again (unless the viewer zoomed it by hand).
  new ResizeObserver(() => refit()).observe(stage);
  $("cancel").addEventListener("click", async () => {
    try { await api(`/api/runs/${run.id}/cancel`, {}); } catch (e) { /* shown on the next refresh */ }
  });
}

// ---------------------------------------------------------------- the inspector

const cellSig = (c) => `${keyOf(c)}|${c.state}|${c.screenshot}|${c.attempts.length}|${c.name}|${c.design_report}`;

// The design report (tbd.demo.report): what a describer model said each
// picture shows, whether a judge model matched that to the idea's words, and
// a classifier's guess of who drew the character. A report never changes once
// written, so each is fetched once.
const reports = new Map();
const pct = (x) => `${Math.round(x * 100)}%`;
const FOUND = { builder: "from the builder", namer: "named by a model from the sentence" };

function subjectLine(r) {
  const s = r.subjects || {};
  const one = (p) => s[p] ? `${p} <b>${esc(s[p].word)}</b> <small>(${esc(FOUND[s[p].found] || s[p].found)})</small>`
    : `${p} <small>(not found${s.namer && s.namer.error ? ": " + esc(s.namer.error) : ""})</small>`;
  return `<p class="who">The idea's ${one("character")} · ${one("foe")}</p>`;
}

function pictureLine(name, p) {
  if (p.error) return `<li><b>${name}</b>: <span class="bad">not scored: ${esc(p.error)}</span></li>`;
  const said = p.descriptions.map((d) => `“${esc(d.text)}”`).join(" ");
  const picks = p.descriptions.map((d) => esc(d.pick || "no answer")).join(", ");
  const verdict = p.matched == null ? `the judge picked ${picks}`
    : p.matched === 1 ? `<span class="ok">the judge matched it to ${esc(p.subject)}</span>`
    : p.matched === 0 ? `<span class="bad">the judge picked ${picks}, not ${esc(p.subject)}</span>`
    : `the judge matched it to ${esc(p.subject)} ${pct(p.matched)} of the time (${picks})`;
  const sim = p.similarity == null ? "" : ` · similarity to “${esc(p.subject)}” ${p.similarity.toFixed(2)}`;
  return `<li><b>${name}</b>: ${said}<br>${verdict}${sim}</li>`;
}

function authorshipBlock(a) {
  const cl = a.classifier || {};
  const odds = cl.accuracy != null
    ? ` It was right on ${pct(cl.accuracy)} of ${cl.samples || "its"} game characters in cross-validation, where chance is ${pct(cl.chance)}.` : "";
  const notes = [];
  if (!a.known) notes.push(`It only knows ${(cl.labels || []).map(esc).join(", ")}, so it can't name ${esc(a.truth_name)}.`);
  if (a.trained_on_this_run) notes.push("It learned from this run's games, so a right guess here proves little.");
  return `<div class="guess"><p class="who">A guess, not a fact: which model drew the character?</p>
    <p>The classifier guesses <b>${esc(a.guess_name)}</b> (${pct(a.probability)}). It was drawn by <b>${esc(a.truth_name)}</b>${
      a.known ? (a.correct ? ' <span class="ok">· right</span>' : ' <span class="bad">· wrong</span>') : ""}.</p>
    <p class="who">It reads only the character's pixels.${odds} ${notes.join(" ")}</p></div>`;
}

function reportHtml(r) {
  const out = [];
  const f = r.fidelity;
  if (f) {
    out.push(`<p class="who">Design report: a describer model (${esc(f.describer)}) saw each picture alone and said what it shows; a judge model (${esc(f.judge)}) picked which of the run's words that matches.</p>`);
    out.push(subjectLine(r));
    out.push(`<ul>${Object.entries(f.pictures).map(([n, p]) => pictureLine(n, p)).join("")}</ul>`);
  }
  if (r.authorship) out.push(authorshipBlock(r.authorship));
  if (r.error) out.push(`<p class="reason">The design report failed: ${esc(r.error)}</p>`);
  return out.join("");
}

async function showReport(c) {
  const el = $("design-report");
  if (!el || !c.design_report) return;
  const key = `${run.id}/${c.design_report}`;
  try {
    if (!reports.has(key)) {
      const res = await fetch(fileUrl(c.design_report));
      if (!res.ok) throw new Error(`${res.status} ${res.statusText}`);
      reports.set(key, await res.json());
    }
    if ($("design-report") === el) el.innerHTML = reportHtml(reports.get(key));
  } catch (e) {
    el.innerHTML = `<p class="reason">Could not read the design report: ${esc(e.message)}</p>`;
  }
}

function renderInspector(c) {
  const model = run.models[c.model];
  // The screenshot holds the whole 262-line frame; the screen box shows only
  // the 192 lines a TV shows, at 4:3 (see .tv in style.css).
  const shot = c.screenshot
    ? `<img class="frame" src="${fileUrl(c.screenshot)}" alt="Screenshot of the game at frame 30">`
    : `<div class="noshot">${c.state === "running" ? "still running" : c.state === "pending" ? "not started" : "no ROM, so no screenshot"}</div>`;
  const attempts = c.attempts.length
    ? `<ol>${c.attempts.map((a) => `<li>${esc(a.category || "running")}${a.detail ? ": " + esc(a.detail).slice(0, 220) : ""}</li>`).join("")}</ol>`
    : "";
  const actions = [];
  if (c.rom) {
    const name = `${(c.name || "game").replace(/[^A-Za-z0-9]+/g, "-").replace(/^-|-$/g, "") || "game"}.bin`;
    if (window.$6502) actions.push(`<a class="primary" href="#" id="play">Play</a>`);
    actions.push(`<a ${window.$6502 ? "" : 'class="primary"'} href="${fileUrl(c.rom)}" download="${esc(name)}">Download the ROM</a>`);
  }
  if (c.folder) actions.push(`<a href="/api/runs/${run.id}/sample?path=${encodeURIComponent(c.folder)}">Download every file of this game</a>`);
  $("inspector").dataset.sig = cellSig(c);
  // The left column: the screen (the screenshot, or the emulator once Play is
  // pressed), the buttons directly under it, so they stay in view however long
  // the right-hand column is, and then the play controls.
  $("inspector").innerHTML = `<div class="insp">
    <div><div id="screen" class="tv">${shot}</div><div class="actions">${actions.join("")}</div>
      <div id="play-extra"></div></div>
    <div>
      <h1>${esc(c.name || (c.state === "pending" || c.state === "running" ? "…" : "(no name)"))}</h1>
      <p class="who">${esc(model.name)}${model.maker ? " · " + esc(model.maker) : ""} · sample ${c.sample + 1}
        · <span class="badge ${c.state}">${STATE_TEXT[c.state]}</span></p>
      <p class="who">Idea ${"ABC"[c.idea]}: ${esc(run.ideas[c.idea])}</p>
      ${run.relaunch ? `<p class="who"><span class="badge assisted">debugger-assisted</span> given ${
        esc(usesText(run.relaunch.uses))} from the debugging agent; not the model's own result</p>` : ""}
      ${c.character_png || c.foe_png ? `<div class="char">${c.character_png
        ? `<figure><img src="${fileUrl(c.character_png)}" alt="The character, as the model drew it"><figcaption>character</figcaption></figure>` : ""}${
        c.foe_png ? `<figure><img src="${fileUrl(c.foe_png)}" alt="The foe, as the model drew it"><figcaption>foe</figcaption></figure>` : ""}
        <span class="who">as the model<br>drew ${c.character_png && c.foe_png ? "them" : "it"}</span></div>` : ""}
      ${c.design_report ? `<div id="design-report" class="report"></div>` : ""}
      ${c.manual ? `<p class="manual">${esc(c.manual)}</p>` : ""}
      ${c.reason ? `<p class="reason">${esc(c.reason)}</p>` : ""}
      ${attempts ? `<p class="who">Attempts</p>${attempts}` : ""}
    </div></div>`;
  const play = $("play");
  if (play) play.addEventListener("click", (e) => { e.preventDefault(); playGame(c); });
  showReport(c);
}

// The emulator is 6502.ts's Stellerator (vendor/6502.ts/NOTICE.md), set up the
// way its author's own pages embed it. One game plays at a time.
let emulator = null;

async function playGame(c, record = false) {
  stopGame();
  $("screen").innerHTML = `<canvas id="tv" class="shot" tabindex="0"></canvas>`;
  $("play-extra").innerHTML = `<p class="who keys">Click the picture, then: arrow keys or WASD move, Space or V fires.
      <button type="button" id="sw-reset">Reset</button> <button type="button" id="sw-select">Select</button></p>
    <p class="who rec">${record ? "" : `<button type="button" id="rec-start">Record a playthrough for the debugger</button>`}
      <span id="rec-status"></span> <span id="rec-count"></span></p>
    <p class="said" id="rec-said" hidden></p>`;
  const recStart = $("rec-start");
  if (recStart) recStart.addEventListener("click", () => playGame(c, true));
  const canvas = $("tv");
  try {
    const rom = new Uint8Array(await (await fetch(fileUrl(c.rom))).arrayBuffer());
    const Stellerator = window.$6502.Stellerator;
    emulator = new Stellerator(canvas, "/emulator/stellerator.js", {
      gamma: 1, scalingMode: Stellerator.ScalingMode.qis, tvEmulation: Stellerator.TvEmulation.none,
      keyboardTarget: canvas, phosphorLevel: 0.5, scanlineLevel: 0.0,
    });
    const hold = (id, sw, name) => {
      $(id).addEventListener("mousedown", () => {
        if (emulator) emulator.getControlPanel()[sw]().toggle(true);
        recordInput(name, true);
      });
      $(id).addEventListener("mouseup", () => {
        if (emulator) emulator.getControlPanel()[sw]().toggle(false);
        recordInput(name, false);
        canvas.focus();
      });
    };
    hold("sw-reset", "reset", "reset");
    hold("sw-select", "select", "select");
    await emulator.run(rom, Stellerator.TvMode.ntsc);
    canvas.focus();
    if (record) startRecording(c, canvas);
  } catch (e) {
    stopGame();
    $("screen").innerHTML = `<div class="noshot">The emulator did not start: ${esc(e.message || e)}</div>`;
  }
}

// ---------------------------------------------------------------- recording a playthrough

// A playthrough for the debugging agent (tbd.demo.debug.post_playthrough): the
// game restarts from power-on, the page notes each press and release of the
// keys the emulator reads, and the browser's speech recognition writes down
// what the player says. Times are from power-on; the server turns them into
// approximate frames. Speech recognition is in Chrome, Edge and Safari; Chrome
// sends the audio to Google's speech service to transcribe it.
// The emulator's keys (Stellerator's defaults): the joystick with no modifier,
// and with Shift the console switches. Shift+R is a hard reset and P pauses;
// both are noted, because times after them no longer count from power-on.
const KEYS = { ArrowUp: "up", KeyW: "up", ArrowDown: "down", KeyS: "down", ArrowLeft: "left",
  KeyA: "left", ArrowRight: "right", KeyD: "right", Space: "fire", KeyV: "fire", KeyP: "pause" };
const SHIFT_KEYS = { Space: "select", Enter: "reset", KeyR: "hard_reset" };
const LIMITS = { events: 15000, phrases: 500, chars: 300, ms: 60 * 60 * 1000 };
let rec = null;   // the recording in progress: {cell, start, events, phrases, held, speech}

function recordInput(input, down, r = rec) {
  if (!r || r.stopped) return;
  if (down === r.held.has(input)) return;   // a key held down repeats; note it once
  if (down) r.held.add(input); else r.held.delete(input);
  if (r.events.length < LIMITS.events) r.events.push({ t: Math.round(performance.now() - r.start), input, down });
  showCount(r);
}
function showCount(r) {
  if (rec === r) $("rec-count").textContent = `(${r.events.length} inputs, ${r.phrases.length} things said)`;
}

function startRecording(c, canvas) {
  const r = { cell: c, start: performance.now(), events: [], phrases: [], held: new Set(),
    speech: null, stopped: false, ended: null };
  rec = r;
  const onKey = (down) => (e) => {
    if (e.ctrlKey || e.altKey || e.metaKey) return;
    const input = e.shiftKey ? SHIFT_KEYS[e.code] : KEYS[e.code];
    if (input) recordInput(input, down, r);
  };
  canvas.addEventListener("keydown", onKey(true));
  canvas.addEventListener("keyup", onKey(false));
  // A key still held when the picture loses focus is never released to it.
  canvas.addEventListener("blur", () => [...r.held].forEach((input) => recordInput(input, false, r)));
  const Speech = window.SpeechRecognition || window.webkitSpeechRecognition;
  $("rec-status").innerHTML = `Recording from power-on. ${Speech ? "Say what you see as you play."
    : "This browser has no speech recognition, so only your inputs are recorded."}
    <button type="button" id="rec-send">Stop and send to the debugger</button>
    <button type="button" id="rec-cancel">Cancel</button>`;
  $("rec-send").addEventListener("click", () => sendRecording(r));
  $("rec-cancel").addEventListener("click", () => { stopRecording(); playGame(c); });
  if (Speech) {
    const speech = new Speech();
    speech.continuous = true;
    speech.interimResults = true;
    let heard = {}, fatal = false;
    // This recognizer writes only into its own recording, `r`, even after
    // that recording has stopped: stop() delivers the last phrase.
    speech.onresult = (e) => {
      for (let i = e.resultIndex; i < e.results.length; i++) {
        // A phrase is timed from when it was first heard, not when it was final.
        if (heard[i] === undefined) heard[i] = Math.round(performance.now() - r.start);
        if (e.results[i].isFinal) {
          const text = e.results[i][0].transcript.trim().slice(0, LIMITS.chars);
          if (text && r.phrases.length < LIMITS.phrases) r.phrases.push({ t: heard[i], text });
          if (rec === r) {
            $("rec-said").hidden = false;
            $("rec-said").textContent = r.phrases.map((p) => p.text).join(" · ");
          }
          showCount(r);
        }
      }
    };
    speech.onerror = (e) => {
      if (["not-allowed", "service-not-allowed", "audio-capture", "network"].includes(e.error)) {
        fatal = true;
        if (rec === r) {
          $("rec-said").hidden = false;
          $("rec-said").textContent = `Speech recognition stopped (${e.error}); your inputs are still recorded.`;
        }
      }
    };
    r.ended = new Promise((resolve) => {
      // Recognition stops after a silence; keep it going while recording,
      // unless it failed for good.
      speech.onend = () => {
        if (!r.stopped && !fatal) { heard = {}; try { speech.start(); return; } catch (err) { /* gone */ } }
        resolve();
      };
    });
    r.speech = speech;
    try { speech.start(); } catch (err) { fatal = true; }
  }
}

function stopRecording() {
  const r = rec;
  rec = null;
  if (r && !r.stopped) {
    r.stopped = true;
    if (r.speech) { try { r.speech.stop(); } catch (err) { /* already stopped */ } }
  }
  return r;
}

async function sendRecording(r) {
  if (rec === r) stopRecording();
  $("rec-send").disabled = true;
  $("rec-cancel").hidden = true;
  // Wait for the last phrase, which arrives after stop(), for up to two seconds.
  if (r.ended) await Promise.race([r.ended, new Promise((ok) => setTimeout(ok, 2000))]);
  const body = { duration_ms: Math.min(Math.round(performance.now() - r.start), LIMITS.ms),
    events: r.events.filter((e) => e.t <= LIMITS.ms), phrases: r.phrases.filter((p) => p.t <= LIMITS.ms) };
  try {
    const res = await fetch(`/api/runs/${run.id}/playthrough?game=${r.cell.idea}-${r.cell.model}-${r.cell.sample}`,
      { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || `${res.status} ${res.statusText}`);
    $("rec-count").textContent = "";
    $("rec-status").textContent = `Sent to the debugger as ${data.id}: ${body.events.length} inputs, ${body.phrases.length} things said.`;
  } catch (e) {
    // Keep the recording, so the send can be tried again.
    $("rec-send").disabled = false;
    $("rec-send").textContent = "Try sending again";
    $("rec-count").textContent = `Could not send the playthrough: ${e.message}`;
  }
}

// ---------------------------------------------------------------- a request in its own window

// A request to the debugger opens in a window over the page: what the
// debugger said on the right, and on the left a screen that plays the fix or
// the model's own game. One emulator runs at a time, so playing here stops a
// game in the inspector; closing the window stops this one.
let romEmulator = null;

function requestTitle(r) {
  return `${r.kind === "playthrough" ? "Playthrough" : "No ROM"} · ${r.game.model} · idea ${"ABC"[r.game.idea] || ""}, sample ${r.game.sample + 1}`;
}

async function openRequest(r) {
  stopGame();
  stopRom();
  openReq = r;
  $("rom-title").textContent = requestTitle(r);
  $("rom-screen").innerHTML = "";
  $("rom-now").textContent = "";
  $("romwin").hidden = false;
  await refreshRequest(r);
}

// Fill (or refill) the window's text and play buttons, leaving a game that is
// playing alone.
async function refreshRequest(r) {
  openReq = r;
  $("req-detail").innerHTML = `<p class="who">${esc(DEBUG_STATE[r.state] || r.state)}…</p>`;
  try {
    const { html, play } = await debugDetail(r);
    if (openReq !== r) return;
    $("req-detail").innerHTML = `<p><span class="badge ${esc(r.state)}">${esc(DEBUG_STATE[r.state] || r.state)}</span> ${debugOutcome(r)}</p>${html}`;
    $("rom-play").innerHTML = play.map((p) => `<button type="button" data-play="${esc(p.url)}">${esc(p.label)}</button>`).join(" ");
    if (!romEmulator) {
      $("rom-screen").innerHTML = `<div class="noshot">${play.length ? `Press ${play.map((p) => p.label.replace("Play ", "")).join(" or ")} to play it here.`
        : r.state === "done" || r.state === "failed" ? "Nothing to play: the model's program didn't assemble, and there is no fix that did."
        : "The debugger hasn't answered yet."}</div>`;
    }
  } catch (e) {
    $("req-detail").textContent = e.message;
  }
}

async function playRom(url, label) {
  stopGame();
  stopRom();
  $("rom-now").textContent = label;
  // A fresh canvas each time: an emulator stays bound to the canvas it was given.
  $("rom-screen").innerHTML = `<canvas id="romtv" tabindex="0"></canvas>`;
  const canvas = $("romtv");
  try {
    const rom = new Uint8Array(await (await fetch(url)).arrayBuffer());
    const Stellerator = window.$6502.Stellerator;
    romEmulator = new Stellerator(canvas, "/emulator/stellerator.js", {
      gamma: 1, scalingMode: Stellerator.ScalingMode.qis, tvEmulation: Stellerator.TvEmulation.none,
      keyboardTarget: canvas, phosphorLevel: 0.5, scanlineLevel: 0.0,
    });
    await romEmulator.run(rom, Stellerator.TvMode.ntsc);
    canvas.focus();
  } catch (e) {
    stopRom();
    $("rom-screen").innerHTML = `<div class="noshot">The emulator did not start: ${esc(e.message || e)}</div>`;
  }
}

function stopRom() {
  if (romEmulator) {
    try { romEmulator.stop(); } catch (e) { /* already stopped */ }
    romEmulator = null;
  }
}
function closeRom() { stopRom(); openReq = null; $("romwin").hidden = true; }

function setupRomWindow() {
  $("rom-close").addEventListener("click", closeRom);
  $("romwin").addEventListener("click", (e) => { if (e.target === $("romwin")) closeRom(); });
  $("rom-play").addEventListener("click", (e) => {
    const b = e.target.closest("button[data-play]");
    if (b) playRom(b.dataset.play, b.textContent.replace("Play ", "Playing "));
  });
  $("req-detail").addEventListener("click", (e) => {
    const a = e.target.closest("a[data-game]");
    if (a) { e.preventDefault(); closeRom(); openInspector(a.dataset.game); return; }
    const b = e.target.closest("button[data-launch]");
    if (b && openReq) { closeRom(); launch(openReq, b.dataset.launch.split(","), $("debugq-status")); }
  });
  const hold = (id, sw) => {
    $(id).addEventListener("mousedown", () => romEmulator && romEmulator.getControlPanel()[sw]().toggle(true));
    $(id).addEventListener("mouseup", () => {
      if (romEmulator) romEmulator.getControlPanel()[sw]().toggle(false);
      const tv = $("romtv");
      if (tv) tv.focus();
    });
  };
  hold("rom-reset", "reset");
  hold("rom-select", "select");
}

function stopGame() {
  stopRecording();
  if (emulator) {
    try { emulator.stop(); } catch (e) { /* already stopped */ }
    emulator = null;
  }
}

function openInspector(key) {
  const c = run.cells.find((x) => keyOf(x) === key);
  if (!c) return;
  stopGame();
  openKey = key;
  renderInspector(c);
  $("modal").hidden = false;
}
function closeInspector(force = false) {
  if (!force && rec && (rec.events.length || rec.phrases.length)
      && !window.confirm("Close the game and throw away this recording?")) return;
  stopGame(); openKey = null; $("modal").hidden = true;
}

// ---------------------------------------------------------------- start

function route() {
  closeInspector(true);
  clearTimeout(timer);
  const m = location.hash.match(/^#\/run\/([A-Za-z0-9._-]+)$/);
  if (m) showCube(m[1]); else showBuilder();
}

document.addEventListener("DOMContentLoaded", () => {
  setupStage();
  $("shuffle-all").addEventListener("click", () => document.querySelectorAll(".idea").forEach(shuffle));
  $("dice").addEventListener("click", rollDice);
  $("run").addEventListener("click", startRun);
  $("close").addEventListener("click", closeInspector);
  $("modal").addEventListener("click", (e) => { if (e.target === $("modal")) closeInspector(); });
  setupRomWindow();
  // Escape closes the window on top: the ROM window, else the inspector.
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    if (!$("romwin").hidden) closeRom(); else closeInspector();
  });
  window.addEventListener("hashchange", route);
  route();
});
