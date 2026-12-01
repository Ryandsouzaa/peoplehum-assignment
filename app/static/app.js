// Web UI. Plain JavaScript, no build step. All game text comes from /api/info (world.yaml).
// It talks to the same /api endpoints the graders use.

"use strict";

const SESSION_KEY = "ai-game-master-session";
const $ = (id) => document.getElementById(id);

const ui = {
  info: null,          // /api/info: names for rooms, items and flags
  session: null,
  busy: false,
  over: false,         // the game has been won or lost
  lastInput: null,     // for the retry button
  history: [],         // commands typed, for the up-arrow
  historyIndex: 0,
  debugOpen: false,
};

// ------------------------------------------------------------------ api

async function api(path, body) {
  const options = body === undefined ? {} : {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  };
  const response = await fetch(path, options);
  let data = null;
  try { data = await response.json(); } catch { /* not JSON */ }
  if (!response.ok) {
    const error = new Error((data && data.error) || `HTTP ${response.status}`);
    error.status = response.status;
    throw error;
  }
  return data;
}

// --------------------------------------------------------------- story

function itemName(id) { return (ui.info && ui.info.items[id]) || id.replaceAll("_", " "); }
function roomName(id) { return (ui.info && ui.info.rooms[id]) || id; }

function addEntry({ input, narration, actions = [], needsClarification = false, kind = null }) {
  const li = document.createElement("li");
  li.className = "entry";
  const rejected = actions.some((a) => !a.valid);
  if (kind) li.classList.add(kind);
  else if (needsClarification) li.classList.add("question");
  else if (rejected) li.classList.add("rejected");

  if (input) {
    const you = document.createElement("p");
    you.className = "you";
    you.textContent = input;
    li.append(you);
  }
  const text = document.createElement("p");
  text.className = "narration";
  text.textContent = narration;
  li.append(text);

  if (needsClarification) li.append(tag("The game is asking you"));
  else if (rejected) {
    const failed = actions.find((a) => !a.valid);
    const later = actions.indexOf(failed) < actions.length - 1;
    li.append(tag(later ? "Stopped here" : "That didn't happen"));
  }
  $("story").append(li);
  li.scrollIntoView({ block: "end" });
  return li;
}

function tag(text) {
  const span = document.createElement("span");
  span.className = "tag";
  span.textContent = text;
  return span;
}

function showIntro() {
  const node = $("intro-template").content.cloneNode(true);
  node.querySelector(".intro-text").textContent = ui.info.intro;
  const box = node.querySelector(".examples");
  for (const example of ui.info.examples) {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = example;
    button.addEventListener("click", () => play(example));
    box.append(button);
  }
  $("story").append(node);
}

function showEnding(state) {
  if (state.status === "playing" || document.querySelector(".ending")) return;
  const li = document.createElement("li");
  li.className = `entry ending ${state.status}`;
  const heading = document.createElement("h2");
  heading.textContent = ui.info.endings[state.status];
  const summary = document.createElement("p");
  summary.className = "muted";
  const coins = state.coins === 1 ? "1 coin" : `${state.coins} coins`;
  summary.textContent = `You finished in the ${roomName(state.room)} with ${state.health} health and ${coins}.`;
  const again = document.createElement("button");
  again.type = "button";
  again.className = "primary";
  again.textContent = "New game";
  again.addEventListener("click", newGame);
  li.append(heading, summary, again);
  $("story").append(li);
  li.scrollIntoView({ block: "end" });
}

// --------------------------------------------------------------- state

function renderState(state) {
  $("s-room").textContent = roomName(state.room);
  $("s-health").textContent = `${state.health} / ${ui.info.max_health}`;
  $("s-coins").textContent = state.coins;
  const status = $("s-status");
  status.textContent = { playing: "Playing", won: "Won", lost: "Lost" }[state.status];
  status.className = state.status;

  const meter = $("health-meter");
  meter.replaceChildren(...Array.from({ length: ui.info.max_health }, (_, i) => {
    const pip = document.createElement("i");
    if (i < state.health) pip.className = "on";
    return pip;
  }));
  meter.classList.toggle("low", state.health <= 3);

  const max = ui.info.max_inventory;
  const count = $("s-count");
  count.textContent = `${state.inventory.length} / ${max}`;
  count.classList.toggle("full", state.inventory.length >= max);
  const list = $("s-inventory");
  list.replaceChildren();
  if (!state.inventory.length) {
    const li = document.createElement("li");
    li.className = "empty";
    li.textContent = "Nothing yet";
    list.append(li);
  }
  for (const id of state.inventory) {
    const li = document.createElement("li");
    li.textContent = itemName(id);
    list.append(li);
  }
  renderLantern(state);

  const over = state.status !== "playing";
  ui.over = over;
  $("command").disabled = over || ui.busy;
  $("btn-send").disabled = over || ui.busy;
  $("command").placeholder = over ? "The game is over. Start a new game to play again." : "What do you do?  e.g. take the lamp and go up";
}

// One lantern pane per world flag, lit as each is set.
function renderLantern(state) {
  const flags = Object.entries(ui.info.flags);
  const panes = $("panes");
  panes.replaceChildren(...flags.map(([flag, description]) => {
    const pane = document.createElement("div");
    pane.className = "pane" + (state.flags[flag] ? " lit" : "");
    pane.title = (state.flags[flag] ? "Done: " : "Not yet: ") + description;
    return pane;
  }));
  const lit = flags.filter(([flag]) => state.flags[flag]).length;
  $("lantern").classList.toggle("blazing", state.status === "won");
  $("lantern").setAttribute("aria-label", `Progress: ${lit} of ${flags.length}`);
  const progress = ui.info.progress;
  $("progress-label").textContent = state.status === "won" ? progress.won
    : lit === 0 ? progress.none : progress.some.replace("{done}", lit).replace("{total}", flags.length);
}

// ---------------------------------------------------------------- turns

async function play(text) {
  text = text.trim();
  if (!text || ui.busy) return;
  ui.lastInput = text;
  ui.history.push(text);
  ui.historyIndex = ui.history.length;
  setBusy(true);
  try {
    const result = await api("/api/turn", { session_id: ui.session, input: text });
    addEntry({ input: text, narration: result.narration, actions: result.actions,
               needsClarification: result.needs_clarification });
    renderState(result.state);
    showEnding(result.state);
  } catch (error) {
    if (error.status === 404) {
      await newGame();
      return;
    }
    showError(text, error);
  } finally {
    setBusy(false);
    if (ui.debugOpen) refreshDebug();
  }
}

function showError(text, error) {
  const message = error.status === 503
    ? "The storyteller lost their train of thought, and nothing changed. Try again."
    : "Something went wrong on the way to the storyteller, and nothing changed. Try again.";
  const li = addEntry({ input: text, narration: message, kind: "error" });
  const retry = document.createElement("button");
  retry.type = "button";
  retry.textContent = "Try again";
  retry.addEventListener("click", () => { li.remove(); ui.history.pop(); play(text); });
  li.append(retry);
}

let timer = null;
function setBusy(busy) {
  ui.busy = busy;
  const line = $("status-line");
  $("command").disabled = busy || ui.over;
  $("btn-send").disabled = busy || ui.over;
  clearInterval(timer);
  if (busy) {
    const started = performance.now();
    line.hidden = false;
    const tick = () => {
      const seconds = ((performance.now() - started) / 1000).toFixed(1);
      line.textContent = `The storyteller is thinking… ${seconds}s`;
    };
    tick();
    timer = setInterval(tick, 100);
  } else {
    line.hidden = true;
    const input = $("command");
    if (!input.disabled) { input.value = ""; input.focus(); }
  }
}

// ------------------------------------------------------- game controls

async function newGame() {
  ui.session = (crypto.randomUUID && crypto.randomUUID()) || `s-${Date.now()}-${Math.random().toString(36).slice(2)}`;
  localStorage.setItem(SESSION_KEY, ui.session);
  const { state } = await api("/api/new", { session_id: ui.session });
  $("story").replaceChildren();
  showIntro();
  renderState(state);
  if (ui.debugOpen) refreshDebug();
  $("command").focus();
}

async function resume(session) {
  const data = await api(`/api/session/${encodeURIComponent(session)}`);
  ui.session = session;
  $("story").replaceChildren();
  showIntro();
  for (const turn of data.story) {
    addEntry({ input: turn.input, narration: turn.narration, actions: turn.actions,
               needsClarification: turn.needs_clarification });
  }
  renderState(data.state);
  showEnding(data.state);
}

function toast(text) {
  const node = $("toast");
  node.textContent = text;
  node.hidden = false;
  clearTimeout(node._timer);
  node._timer = setTimeout(() => { node.hidden = true; }, 2200);
}

async function save(slot) {
  await api("/api/save", { session_id: ui.session, slot });
  toast(`Saved as “${slot}”`);
}

async function openLoad() {
  const { saves } = await api(`/api/saves/${encodeURIComponent(ui.session)}`);
  const list = $("saves");
  list.replaceChildren(...saves.map((s) => {
    const li = document.createElement("li");
    const button = document.createElement("button");
    button.type = "button";
    const name = document.createElement("span");
    name.textContent = s.slot;
    const meta = document.createElement("span");
    meta.className = "meta";
    meta.textContent = `${roomName(s.room)} · turn ${s.turn} · ${new Date(s.saved_at * 1000).toLocaleTimeString()}`;
    button.append(name, meta);
    button.addEventListener("click", async () => {
      $("load-dialog").close();
      await api("/api/load", { session_id: ui.session, slot: s.slot });
      await resume(ui.session);
      toast(`Loaded “${s.slot}”`);
      $("command").focus();
    });
    li.append(button);
    return li;
  }));
  $("saves-empty").hidden = saves.length > 0;
  $("load-dialog").showModal();
}

// --------------------------------------------------------------- debug

function toggleDebug(open = !ui.debugOpen) {
  ui.debugOpen = open;
  $("debug").hidden = !open;
  $("btn-debug").setAttribute("aria-pressed", String(open));
  if (open) refreshDebug();
  else $("btn-debug").focus();
}

async function refreshDebug() {
  const body = $("debug-body");
  try {
    const { turns } = await api(`/api/session/${encodeURIComponent(ui.session)}/debug?limit=30`);
    body.replaceChildren(...turns.reverse().map(renderTrace));
    if (!turns.length) body.textContent = "No turns yet. Play a command and its trace appears here.";
  } catch (error) {
    body.textContent = `Couldn't load traces: ${error.message}`;
  }
}

function el(tagName, className, text) {
  const node = document.createElement(tagName);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function renderTrace(turn) {
  const t = turn.trace || {};
  const card = el("article", "turn");
  const head = el("div", "turn-head");
  head.append(el("span", "input", `› ${turn.input || "(empty)"}`),
              el("span", "total", `${Math.round(t.timings_ms?.total ?? 0)} ms`));
  card.append(head);

  const chips = el("div", "chips");
  const chip = (text, warn) => chips.append(el("span", "chip" + (warn ? " warn" : ""), text));
  chip(t.mode === "mock" ? "mock mode" : `model: ${t.model}`);
  if (t.parse_source) chip(`parsed by: ${t.parse_source.replaceAll("_", " ")}`, t.parse_source === "rules_fallback");
  if (t.narration_source) chip(`narration: ${t.narration_source.replaceAll("_", " ")}`, t.narration_source === "template_fallback");
  if (turn.response?.needs_clarification) chip("asked a question");
  const parserThinking = (t.parser_attempts || []).reduce((sum, a) => sum + (a.thinking_chars || 0), 0);
  if (parserThinking) chip(`parser thought ${parserThinking} chars`, true);
  if (t.narrator_thinking_chars) chip(`narrator thought ${t.narrator_thinking_chars} chars`, true);
  if (t.invariant_violations) chip("invariant check refused this turn", true);
  card.append(chips);

  const checks = el("ul", "checks");
  for (const v of t.validation || []) {
    const li = el("li", v.valid ? "ok" : "no", v.action);
    if (!v.valid) li.append(el("span", "why", `  — ${v.reason}`));
    checks.append(li);
  }
  if (!(t.validation || []).length) checks.append(el("li", "muted", "No actions ran this turn."));
  card.append(checks);

  if (t.resolver_notes) card.append(el("p", "muted", t.resolver_notes.join("; ")));
  if (t.narration_rejected) card.append(el("p", "why", `Model narration rejected: ${t.narration_rejected}`));

  const timings = el("div", "timings");
  const parts = [["parse", t.timings_ms?.parse, true], ["engine", t.timings_ms?.engine, false],
                 ["narrate", t.timings_ms?.narrate, true], ["hint", t.timings_ms?.hint, false]]
    .filter(([, ms]) => ms !== undefined);
  const longest = Math.max(1, ...parts.map(([, ms]) => ms));
  for (const [name, ms, model] of parts) {
    const bar = el("div", "bar" + (model ? " model" : ""));
    bar.style.width = `${Math.max(2, (ms / longest) * 100)}%`;
    timings.append(el("span", "", name), el("div", "", undefined), el("span", "", `${ms} ms`));
    timings.children[timings.children.length - 2].append(bar);
  }
  if (parts.length) card.append(timings);

  const raw = (label, value) => {
    if (!value) return;
    const details = el("details");
    details.append(el("summary", "", label), el("pre", "", typeof value === "string" ? value : JSON.stringify(value, null, 2)));
    card.append(details);
  };
  (t.parser_attempts || []).forEach((attempt, i) =>
    raw(`Parser model output${t.parser_attempts.length > 1 ? ` (attempt ${i + 1})` : ""}${attempt.error ? " — invalid: " + attempt.error : ""}`, attempt.raw));
  raw("Parsed actions (before resolving)", t.parsed);
  raw("Resolved actions (world IDs)", t.resolved);
  raw("Narrator model output", t.narrator_raw);
  raw("Parser prompt (game state sent to the model)", t.parser_prompt);
  return card;
}

// --------------------------------------------------------------- wiring

function wire() {
  $("command-form").addEventListener("submit", (event) => {
    event.preventDefault();
    play($("command").value);
  });
  $("command").addEventListener("keydown", (event) => {
    if (event.key === "ArrowUp" && ui.historyIndex > 0) {
      ui.historyIndex -= 1;
      $("command").value = ui.history[ui.historyIndex];
      event.preventDefault();
    } else if (event.key === "ArrowDown" && ui.historyIndex < ui.history.length) {
      ui.historyIndex += 1;
      $("command").value = ui.history[ui.historyIndex] || "";
      event.preventDefault();
    }
  });
  $("btn-new").addEventListener("click", () => {
    if (confirm("Start a new game? Progress that isn't saved will be lost.")) newGame();
  });
  $("btn-save").addEventListener("click", () => {
    $("save-dialog").showModal();
    $("slot").select();
  });
  $("save-cancel").addEventListener("click", () => $("save-dialog").close());
  $("save-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    $("save-dialog").close();
    try { await save($("slot").value.trim() || "quicksave"); } catch (error) { toast(`Couldn't save: ${error.message}`); }
    $("command").focus();
  });
  $("btn-load").addEventListener("click", () => openLoad().catch((e) => toast(`Couldn't load saves: ${e.message}`)));
  $("load-dialog").addEventListener("close", () => $("command").focus());
  $("btn-debug").addEventListener("click", () => toggleDebug());
  $("btn-debug-close").addEventListener("click", () => toggleDebug(false));
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && ui.debugOpen) toggleDebug(false);
  });
}

async function start() {
  wire();
  try {
    ui.info = await api("/api/info");
  } catch {
    $("story").append(el("li", "entry error", "The game server isn't answering. Check that it's running, then reload."));
    return;
  }
  $("mode").textContent = ui.info.mode === "mock" ? "mock mode · no model" : `model · ${ui.info.model}`;
  document.title = ui.info.title;
  $("title").textContent = ui.info.title;
  const saved = localStorage.getItem(SESSION_KEY);
  if (saved) {
    try { await resume(saved); $("command").focus(); return; } catch { /* fall through to a new game */ }
  }
  await newGame();
}

start();
