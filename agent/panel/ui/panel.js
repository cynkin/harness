// The cuse panel's page. It reads a run's events (agent/panel/server.py) and
// shows them; the only things it sends back are the person's answers, the
// Stop, Take over and Hand back, notes that steer the run, the window's size
// and edits to policy.toml's [approval].
"use strict";

const TOKEN = new URLSearchParams(location.search).get("token") || "";
const PILL = [360, 64];
// The panel's own look, in its storage (Display tab): per viewer, nothing a run needs.
const DEFAULT_SETTINGS = { zoom: 1, width: 384, height: 664, fixed: true, corner: "br",
  edge: false, motion: "flow", working: "#5EE6C0", waiting: "#FFB547", outline: true,
  pointer: true };
let SET = { ...DEFAULT_SETTINGS };
try { SET = { ...DEFAULT_SETTINGS, ...JSON.parse(localStorage.getItem("cuse.settings") || "{}") }; } catch (e) { /* none */ }
// The illuminated screen border was visually intrusive, especially while a run
// waited for an answer. Treat it as an opt-in preference even for profiles that
// were created before it became opt-in; people can turn it back on in Display.
try {
  if (!localStorage.getItem("cuse.screen-edge-preference-v2")) {
    SET.edge = false;
    localStorage.setItem("cuse.screen-edge-preference-v2", "1");
    localStorage.setItem("cuse.settings", JSON.stringify(SET));
  }
} catch (e) { /* storage is optional */ }
const $ = (id) => document.getElementById(id);
const body = document.body;

function call(path, opts = {}) {
  const sep = path.includes("?") ? "&" : "?";
  return fetch(`${path}${sep}token=${TOKEN}`, {
    ...opts, headers: { "Content-Type": "application/json" },
  }).then((r) => r.json()).catch(() => ({}));
}
const post = (path, data) => call(path, { method: "POST", body: JSON.stringify(data || {}) });

const S = {
  seq: 0, run: null, stats: {}, plan: null, ask: null, waited: 0, ended: null, held: null,
  open: false, openedForAsk: false, stick: true, where: "", bannerTimer: null, policy: null,
};

// ----------------------------------------------------------------- helpers

const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const kfmt = (n) => (n < 1000 ? String(n) : (n / 1000).toFixed(n < 10000 ? 1 : 0) + "k");
function tfmt(sec) {
  sec = Math.max(0, Math.floor(sec));
  const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = String(sec % 60).padStart(2, "0");
  return h ? `${h}:${String(m).padStart(2, "0")}:${s}` : `${m}:${s}`;
}
const clockOf = (t) => new Date(t * 1000).toTimeString().slice(0, 8);
const now = () => Date.now() / 1000;

// The kinds of consequential action (policy.toml [approval]).
const KIND = {
  purchase:   { label: "Purchase", icon: "cart", high: true, name: "purchases" },
  message:    { label: "Message", icon: "send", high: false, name: "messages" },
  delete:     { label: "Delete", icon: "trash", high: true, name: "deleting" },
  account:    { label: "Account & security", icon: "key", high: true, name: "account and security" },
  risky_apps: { label: "Risky app", icon: "app", high: false, name: "risky apps" },
  apps:       { label: "Open an app", icon: "app", high: false, name: "opening apps" },
  system:     { label: "System command", icon: "term", high: true, name: "system commands" },
  files:      { label: "Files", icon: "folder", high: false, name: "file changes" },
};
const MODES = [["allow", "Allow"], ["goal", "If in goal"], ["ask", "Ask"], ["block", "Block"]];

// ------------------------------------------------------------------- state

const WORD = { idle: "Idle", working: "Working", ask: "Needs you", held: "Paused",
  done: "Done", failed: "Not done", stopping: "Stopping" };
function setState(name) {
  body.classList.remove(...Object.keys(WORD).map((k) => `state-${k}`));
  body.classList.add(`state-${name}`);
  $("stateWord").textContent = WORD[name];
}

function setTicker(verb, text, quiet) {
  const box = $("ticker");
  const html = (verb ? `<b>${esc(verb)}</b>` : "") + esc(text);
  const old = box.querySelector(".tick:not(.out)");
  if (old && old.innerHTML === html) return;
  const tick = document.createElement("span");
  tick.className = "tick" + (quiet ? "" : " in");
  tick.innerHTML = html;
  if (old) {
    if (quiet) old.remove();
    else { old.classList.add("out"); setTimeout(() => old.remove(), 280); }
  }
  box.appendChild(tick);
}

function setSize(open, fromAsk = false) {
  if (open === S.open) return;
  S.open = open;
  if (!fromAsk) { try { localStorage.setItem("cuse.open", open ? "1" : "0"); } catch (e) { /* no storage */ } }
  const [w, h] = windowSize(open);
  const corner = SET.fixed ? SET.corner : null;
  if (open) {
    post("/window", { do: "size", w, h, corner }).then(() => {
      body.classList.replace("size-pill", "size-open");
      placeInk();
      const log = $("log");
      if (S.stick) log.scrollTop = log.scrollHeight;        // it was hidden while folded
    });
  } else {
    body.classList.replace("size-open", "size-pill");
    post("/window", { do: "size", w, h, corner });
  }
  $("btnSize").title = open ? "Fold the panel (E)" : "Open the panel (E)";
}

const windowSize = (open) => (open ? [SET.width, SET.height] : PILL).map((n) => Math.round(n * SET.zoom));

function applySettings(resize = true) {
  document.documentElement.style.zoom = SET.zoom;
  document.documentElement.style.setProperty("--zoom", SET.zoom);
  $("bar").classList.toggle("pywebview-drag-region", !SET.fixed);
  $("cornerSetting").hidden = !SET.fixed;
  $("motionSeg").hidden = !SET.edge;
  document.querySelectorAll("#pane-display .seg").forEach((seg) => {
    const key = seg.dataset.set, buttons = [...seg.querySelectorAll("button")];
    const at = Math.max(buttons.findIndex((b) => b.dataset.v === String(SET[key])), 0);
    buttons.forEach((b, i) => b.classList.toggle("on", i === at));
    seg.querySelector(".thumb").style.transform = `translateX(${at * 100}%)`;
  });
  document.querySelectorAll("#pane-display input[type=color]").forEach((i) => (i.value = SET[i.dataset.set]));
  post("/window", { do: "edge", edge: SET.edge, motion: SET.motion, working: SET.working, waiting: SET.waiting,
    outline: SET.outline, pointer: SET.pointer });
  if (resize) {
    const [w, h] = windowSize(S.open);
    post("/window", { do: "size", w, h, corner: SET.fixed ? SET.corner : null });
  }
}

function setSetting(key, value) {
  SET[key] = value;
  try { localStorage.setItem("cuse.settings", JSON.stringify(SET)); } catch (e) { /* no storage */ }
  applySettings();
}
document.querySelectorAll("#pane-display .seg button").forEach((b) => (b.onclick = () => {
  const v = b.dataset.v;
  setSetting(b.closest(".seg").dataset.set, v === "true" ? true : v === "false" ? false : isNaN(v) ? v : Number(v));
}));
document.querySelectorAll("#pane-display input[type=color]").forEach((i) => (i.oninput = () => setSetting(i.dataset.set, i.value)));
$("btnReset").onclick = () => { SET = { ...DEFAULT_SETTINGS }; setSetting("zoom", 1); };

// ----------------------------------------------------------------- events

function apply(e, bulk) {
  if (e.seq && e.seq <= S.seq) return;
  S.seq = e.seq || S.seq;
  switch (e.kind) {
    case "run": return onRun(e, bulk);
    case "log": return addLog(e.text, e.t, bulk);
    case "now": return onNow(e, bulk);
    case "plan": return onPlan(e);
    case "stats": Object.assign(S.stats, e); return budgets();
    case "ask": return openAsk(e, bulk);
    case "answered": return closeAsk(e);
    case "attention": return banner(e);
    case "held": return onHeld(e, bulk);
    case "released": return onReleased(e, bulk);
    case "note": return addLog(e.text, e.t, bulk, "note");
    case "stopping": if (!S.ended) { setState("stopping"); setTicker("", "Stopping at its next move…", bulk); } return;
    case "end": return onEnd(e, bulk);
  }
}

function onRun(e, bulk) {
  Object.assign(S, { run: e, stats: {}, plan: null, ask: null, waited: 0, ended: null, held: null, where: "" });
  body.classList.remove("asking");
  setState("working");
  $("goal").textContent = e.goal;
  $("goal").title = e.goal;
  $("modeChip").textContent = { screen: "screen", plan: "plan", shell: "shell" }[e.mode] || "";
  $("log").innerHTML = "";
  $("logCount").textContent = "0";
  $("plan").innerHTML = "";
  $("planCount").textContent = "";
  $("result").hidden = true;
  $("banner").hidden = true;
  $("nowSub").textContent = "Starting";
  showNow("START", "Reading the goal", bulk);
  budgets();
}

function showNow(verb, target, quiet) {
  $("nowVerb").textContent = verb;
  $("nowTarget").textContent = target;
  $("nowTarget").title = target;
  const line = $("nowLine");
  if (!quiet) { line.classList.remove("swap"); void line.offsetWidth; line.classList.add("swap"); }
  setTicker(verb, target, quiet);
}

const THINKING = /^(DECIDING|THINKING|PLANNING|READING|CHECKING|LOADING)$/;
function onNow(e, bulk) {
  if (S.ended || S.held) return;
  if (!$("banner").hidden && !S.ask) hideBanner();
  if (!S.ask && body.classList.contains("state-ask")) setState("working");
  $("nowCard").classList.toggle("is-thinking", THINKING.test(e.action));
  showNow(e.action, e.target || "", bulk);
  subtask(e.detail);
}

function subtask(detail) {
  let sub = "";
  if (S.plan && S.plan.steps.length) {
    const at = Math.min(S.plan.at, S.plan.steps.length - 1);
    const [tool] = split(S.plan.steps[at]);
    sub = `Step ${at + 1} of ${S.plan.steps.length} · ${tool}`;
  }
  const extra = detail || S.where;
  $("nowSub").textContent = [sub, extra].filter(Boolean).join(" · ") || "Working";
}

// Take over: the run waits while the person uses the machine, and reads the
// screen afresh once they hand back. Time with them is not the run's.
function onHeld(e, bulk) {
  if (S.ended) return;
  S.held = { t: e.t };
  setState("held");
  $("btnTake").querySelector("span").textContent = "Hand back";
  $("btnTake").title = "Hand back to cuse: it reads the screen again and goes on (H)";
  showNow("PAUSED", "You have control. Hand back when you are done", bulk);
  setTicker("", "You have control", true);          // the capsule has room for this much
  $("nowSub").textContent = "cuse is waiting for you";
  budgets();
}

function onReleased(e, bulk) {
  if (!S.held) return;
  S.waited += Math.max((e.t || now()) - S.held.t, 0);
  S.held = null;
  $("btnTake").querySelector("span").textContent = "Take over";
  $("btnTake").title = "Take over: cuse waits while you use the computer, then you hand back (H)";
  if (!S.ended) {
    setState(S.ask ? "ask" : "working");
    showNow("RESUMING", "Reading the screen again", bulk);
  }
  budgets();
}

function onEnd(e, bulk) {
  if (S.held) { onReleased({ t: e.t }, true); post("/hold", { held: false }); }
  S.ended = e;
  closeAsk({ id: S.ask && S.ask.id, t: e.t });
  setState(e.claimed ? "done" : "failed");
  $("nowCard").classList.remove("is-thinking");
  showNow(e.claimed ? "DONE" : "NOT DONE", e.claimed ? "Finished" : "Stopped short", bulk);
  $("result").hidden = false;
  $("resultWhy").textContent = e.why || "";
  const answer = e.answer || (e.rows ? `${e.rows.length} rows` : "");
  $("answerBox").hidden = !answer;
  $("answerText").textContent = answer;
  if (answer) setTicker(e.claimed ? "DONE" : "NOT DONE", answer, bulk);
  if (S.plan) onPlan(S.plan);
  budgets();
}

// ---------------------------------------------------------------- budgets

function meter(id, value, max) {
  const m = $(id), frac = max ? value / max : 0;
  m.classList.toggle("open-ended", !max);
  m.classList.toggle("warn", !!max && frac >= 0.75 && frac < 0.9);
  m.classList.toggle("over", !!max && frac >= 0.9);
  m.querySelector(".m-bar span").style.width = `${Math.min(frac, 1) * 100}%`;
  return frac;
}

function elapsed() {
  if (!S.run) return 0;
  const end = S.ended ? S.ended.t : now();
  const waiting = (S.ask ? end - S.ask.t : 0) + (S.held ? end - S.held.t : 0);
  return end - S.run.started - S.waited - waiting;
}

function budgets() {
  const st = S.stats, run = S.run || {};
  const steps = st.steps || 0, maxSteps = st.max_steps || run.max_steps || 0;
  $("stepsVal").textContent = steps;
  $("stepsMax").textContent = maxSteps ? ` / ${maxSteps}` : "";
  const frac = meter("mSteps", steps, maxSteps);
  const bits = [];
  if (st.decisions) bits.push(`${st.decisions} decisions`);
  if (S.plan) bits.push(`plan ${Math.min(S.plan.at, S.plan.steps.length)}/${S.plan.steps.length}`);
  $("stepsSub").textContent = bits.join(" · ") || (st.unit || " ");
  $("miniSteps").textContent = steps;
  $("miniFill").style.strokeDashoffset = 88 - 88 * Math.min(maxSteps ? frac : 0, 1);

  const tok = st.tokens || { in: 0, out: 0, hosted: 0, calls: 0 };
  const total = (tok.in || 0) + (tok.out || 0), maxTok = run.max_tokens || 0;
  $("tokVal").textContent = kfmt(total);
  $("tokMax").textContent = maxTok ? ` / ${kfmt(maxTok)}` : "";
  meter("mTokens", total, maxTok);
  // Dollars from agent/prices.py; "+" when a hosted model had no price.
  const usd = v => v == null ? "no price" : v < 1 ? `$${v.toFixed(4)}` : `$${v.toFixed(2)}`;
  const cost = tok.calls ? ` · ${usd(tok.cost || 0)}${(tok.unpriced || []).length ? "+" : ""}` : "";
  $("tokSub").textContent = tok.calls ? `hosted ${kfmt(tok.hosted || 0)} · ${tok.calls} calls${cost}` : "no model calls yet";
  $("tokSub").title = Object.entries(tok.by_model || {})
    .map(([m, u]) => `${m}: ${kfmt(u.in)} in, ${kfmt(u.out)} out, ${u.calls} calls, ${usd(u.cost)}`).join("\n");
  tick();
}

function tick() {
  const t = elapsed(), max = (S.run && S.run.max_seconds) || 0;
  $("timeVal").textContent = tfmt(t);
  $("timeMax").textContent = max ? ` / ${tfmt(max)}` : "";
  $("clock").textContent = tfmt(t);
  meter("mTime", t, max);
  const waited = S.waited + (S.ask ? now() - S.ask.t : 0) + (S.held ? now() - S.held.t : 0);
  $("timeSub").textContent = waited >= 1 ? `+ ${tfmt(waited)} waiting on you` : "waiting on you not counted";
}
setInterval(() => { if (S.run && !S.ended) tick(); }, 500);

// -------------------------------------------------------------------- log

const REC = /^\s*(\d+)ms\s+([A-Z_]+)\s+(.*)$/;
function classify(text) {
  let m;
  if ((m = REC.exec(text))) {
    const [, , verb, rest] = m;
    const [target, result] = rest.split(/\s+->\s+/, 2);
    const bad = /not done|refused|did nothing|failed/i.test(result || "");
    const res = result ? ` <span class="${bad ? "res-bad" : "res-ok"}">→ ${esc(result)}</span>` : "";
    return { cls: bad ? "act bad" : "act", html: `<span class="v">${esc(verb)}</span>${esc(target.trim())}${res}` };
  }
  if ((m = /^\s*==\s*step\s+(\d+)\/(\d+):\s*(.*)$/i.exec(text))) return { cls: "step act", html: `Step ${m[1]}/${m[2]} · ${esc(m[3])}` };
  if (/^(DONE|ANSWER|ROW)\b|^\s+ROW:/.test(text)) return { cls: "win", html: esc(text.trim()) };
  if (/^NOT DONE|^\s*!! (?!.*(allow|handing))|error|traceback/i.test(text)) return { cls: "bad", html: esc(text.trim()) };
  if (/refused|allow\?|approval|the person (said|answered)|policy|blocked|needs? (a |your )?yes|handing over|consent|answered in the cuse panel/i.test(text)) return { cls: "safe", html: esc(text.trim()) };
  if (/\b(qwen\S*|deepseek|jev|mai-ui|ollama|advisor|planner|model)\b/i.test(text)) return { cls: "model", html: esc(text.trim()) };
  if (/^\s+\S.*\s{2,}\d+\.\d+(\s+\d+)?\s*$|where the time went|not counted$/.test(text)) return { cls: "dim", html: esc(text.trim()) };
  if (/^\s*(\$|>|PS )/.test(text)) return { cls: "act", html: esc(text.trim()) };
  return { cls: "", html: esc(text.trim()) };
}

function addLog(text, t, bulk, kind) {
  const where = /^working in (.+)$/.exec(text);
  if (where) { S.where = where[1].replace(/\s*\(.*\)$/, ""); subtask(); }
  const log = $("log"), row = document.createElement("li");
  const c = kind === "note" ? { cls: "note", html: esc(text) } : classify(text);
  row.className = c.cls + (bulk ? " bulk" : "");
  row.innerHTML = `<span class="ts">${clockOf(t || now())}</span><span class="tx">${c.html}</span>`;
  log.appendChild(row);
  while (log.children.length > 1500) log.firstChild.remove();
  $("logCount").textContent = String(Number($("logCount").textContent) + 1);
  if (S.stick) log.scrollTop = log.scrollHeight;
  else $("jump").hidden = false;
}

$("log").addEventListener("scroll", () => {
  const log = $("log");
  S.stick = log.scrollHeight - log.scrollTop - log.clientHeight < 24;
  if (S.stick) $("jump").hidden = true;
});
$("jump").onclick = () => { const log = $("log"); log.scrollTop = log.scrollHeight; S.stick = true; $("jump").hidden = true; };

document.querySelectorAll("#filters .chip").forEach((chip) => (chip.onclick = () => {
  document.querySelectorAll("#filters .chip").forEach((c) => c.classList.toggle("on", c === chip));
  $("log").className = "log mono" + (chip.dataset.f === "all" ? "" : ` f-${chip.dataset.f}`);
  const log = $("log"); log.scrollTop = log.scrollHeight;
}));

// ------------------------------------------------------------------- plan

const split = (step) => { const i = step.indexOf(":"); return i < 0 ? ["step", step] : [step.slice(0, i).trim(), step.slice(i + 1).trim()]; };

function onPlan(e) {
  const list = $("plan");
  const fresh = !S.plan || S.plan.steps.join("\n") !== e.steps.join("\n");
  if (S.plan && S.plan.at !== e.at) S.where = "";        // a new step says again where it works
  S.plan = { steps: e.steps, at: e.at };
  if (fresh) {
    list.innerHTML = e.steps.map((s, i) => {
      const [tool, what] = split(s);
      return `<li><span class="dot"><span class="num">${i + 1}</span>` +
        `<svg class="ic ok" viewBox="0 0 24 24"><path d="M5.5 12.5l4 4 9-9.5" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/></svg>` +
        `<svg class="ic ko" viewBox="0 0 24 24"><use href="#i-cross"/></svg></span>` +
        `<div class="st"><div class="tool">${esc(tool)}</div><div class="do">${esc(what)}</div></div></li>`;
    }).join("");
  }
  const failedAt = S.ended && !S.ended.claimed ? Math.min(e.at, e.steps.length - 1) : -1;
  [...list.children].forEach((li, i) => {
    li.className = i === failedAt ? "fail" : i < e.at ? "done" : i === e.at && !S.ended ? "now" : "";
  });
  $("planCount").textContent = `${Math.min(e.at, e.steps.length)}/${e.steps.length}`;
  subtask();
  budgets();
}

// --------------------------------------------------------- the decision sheet

function risk(r) {
  if (r.kind === "handover") return { label: "Your turn", icon: "hand", high: false };
  if (r.kind === "secret") return { label: "Password", icon: "key", high: false };
  if (r.category === "hands")         // cuse-hands: never "don't ask again"
    return r.hello ? { label: "High risk · Windows prompt next", icon: "key", high: true }
                   : { label: "Changes your PC", icon: "term", high: true };
  if (r.category && KIND[r.category]) return KIND[r.category];
  const reason = r.reason || "";
  if (/^CONSENT/.test(reason)) return { label: "Consent", icon: "shield", high: false };
  if (/^LAUNCH/.test(reason)) return KIND.risky_apps;
  if (/^TERMINAL/.test(reason)) return { label: "Command", icon: "term", high: true };
  if (r.kind === "approval") return { label: "Needs your yes", icon: "shield", high: false };
  return { label: "Question", icon: "q", high: false };
}

const VERB = { launch: "Open", click: "Click", run: "Run" };
function openAsk(e, bulk) {
  const r = e.request;
  S.ask = { id: e.id, r, t: e.t, shown: performance.now() };
  const k = risk(r), sheet = $("sheet");
  sheet.classList.toggle("high", !!k.high);
  $("riskText").textContent = k.label;
  $("riskIcon").innerHTML = `<use href="#i-${k.icon}"/>`;

  // What the question is, in the words the run gave.
  const lines = String(r.question || "").split("\n");
  let title = "", code = "", why = "";
  if (r.kind === "approval") {
    title = `${VERB[r.verb] || esc(r.verb)} <q>${esc(r.arg)}</q>`;
    why = reasonText(r);
    if (r.category === "hands") code = String(r.note || "");    // the folder, or the diff
  } else if (r.kind === "handover") {
    title = "Take over, then hand back";
    why = r.why || "";
  } else {
    title = esc(lines[0]);
    code = lines.slice(1).map((l) => l.trim()).filter(Boolean).join("\n");
    why = r.note || (r.kind === "secret" ? "Goes to the run on this PC only: never shown, logged or sent to a model." : "");
    if (r.category && r.mode) why = [why, modeText(r)].filter(Boolean).join(" ");
  }
  $("sheetTitle").innerHTML = title;
  $("sheetCode").hidden = !code;
  $("sheetCode").textContent = code;
  $("sheetWhy").textContent = why;

  // How it is answered.
  const yesNo = r.kind === "approval" || r.kind === "handover" || isYesNo(r);
  const opts = $("options");
  opts.innerHTML = "";
  if (r.kind === "choice" && !yesNo) {
    r.options.forEach((o, i) => {
      const b = document.createElement("button");
      b.className = "opt";
      b.style.animationDelay = `${60 + i * 40}ms`;
      b.innerHTML = `<span class="n">${i + 1}</span><span>${esc(o)}</span>`;
      b.onclick = () => reply(o);
      opts.appendChild(b);
    });
  }
  const typed = r.kind === "question" || r.kind === "secret";
  $("typed").hidden = !typed;
  $("typedInput").type = r.kind === "secret" ? "password" : "text";
  $("typedInput").value = "";
  $("typedInput").placeholder = r.kind === "secret" ? "Password (empty: sign in yourself)" : (r.default ? `Empty: ${r.default}` : "Your answer");
  $("sheetActions").hidden = !yesNo;
  $("btnYes").innerHTML = r.kind === "handover" ? "Done, hand back <kbd>↵</kbd>"
    : `${isYesNo(r) ? "Yes, run it" : "Allow"} <kbd>Y</kbd>`;
  $("btnNo").innerHTML = r.kind === "handover" ? "I can’t" : `${isYesNo(r) ? "No" : "Deny"} <kbd>N</kbd>`;
  const canRemember = (r.kind === "approval" || isYesNo(r)) && r.category && KIND[r.category] && r.mode !== "allow";
  $("remember").hidden = !canRemember;
  $("rememberBox").checked = false;
  if (canRemember) $("rememberText").textContent = `Don’t ask again for ${KIND[r.category].name} (sets it to Allow)`;

  countdown(r.deadline);
  if (body.classList.contains("pane-rules") || body.classList.contains("pane-display")) document.querySelector('.tab[data-pane="activity"]').click();
  // Replayed on a reload, a question already answered moves no window; start() opens
  // the console for one still waiting.
  if (!S.open && !bulk) { S.openedForAsk = true; setSize(true, true); }
  setState("ask");
  body.classList.add("asking");
  setTicker("", r.kind === "handover" ? "Your turn: take over" : `Needs you: ${stripTags(title)}`, bulk);
  if (typed) setTimeout(() => $("typedInput").focus(), 60);
}

const stripTags = (h) => h.replace(/<[^>]+>/g, "").replace(/&quot;/g, '"').replace(/&amp;/g, "&").replace(/&lt;/g, "<").replace(/&gt;/g, ">");
const isYesNo = (r) => r.kind === "choice" && r.options && r.options.length === 2 && /^no$/i.test(r.options[1]);

function reasonText(r) {
  const reason = (r.reason || "").replace(/^[A-Z]+:\s*/, "");
  const said = { RISKY: "Its words make it a consequential action.", POLICY: "A rule in policy.toml asks about it.",
    CONSENT: "It gives consent the goal never gave.", ELSEWHERE: "It takes the keyboard to another window." }[r.reason] || reason;
  return [said, modeText(r)].filter(Boolean).join(" ");
}
function modeText(r) {
  if (!r.category || !KIND[r.category]) return "";
  const m = { ask: "is set to always ask", goal: "asks unless the goal says it", allow: "is set to allow", block: "is blocked" }[r.mode];
  return m ? `${KIND[r.category].label} ${m}.` : "";
}

let cdTimer = null;
function countdown(deadline) {
  clearInterval(cdTimer);
  const box = $("countdown"), arc = $("cdArc");
  box.hidden = !deadline;
  if (!deadline) return;
  const left = Math.max(deadline - now(), 0);
  arc.style.transition = "none";
  arc.style.strokeDashoffset = String(59.7 * (1 - left / Math.max(left, 1)));
  void arc.getBoundingClientRect();
  arc.style.transition = `stroke-dashoffset ${left}s linear`;
  arc.style.strokeDashoffset = "59.7";
  const show = () => ($("cdText").textContent = `yes in ${Math.ceil(Math.max(deadline - now(), 0))}s`);
  show();
  cdTimer = setInterval(show, 250);
}

function reply(answer) {
  // A key held or pressed for the last question does not answer this one.
  if (!S.ask || performance.now() - S.ask.shown < 400) return;
  const id = S.ask.id;
  post("/reply", { id, answer, remember: !$("remember").hidden && $("rememberBox").checked });
  closeAsk({ id, t: now() });
}

function closeAsk(e) {
  if (!S.ask || (e.id && e.id !== S.ask.id)) return;
  S.waited += Math.max((e.t || now()) - S.ask.t, 0);
  S.ask = null;
  clearInterval(cdTimer);
  body.classList.remove("asking");
  if (!S.ended) { setState(body.classList.contains("state-stopping") ? "stopping" : "working"); setTicker("", "Going on", false); }
  if (S.openedForAsk) { S.openedForAsk = false; setTimeout(() => { if (!S.ask) setSize(false, true); }, 700); }
  budgets();
}

function answerYes(yes) {
  const r = S.ask && S.ask.r;
  if (!r) return;
  if (r.kind === "choice") return reply(r.options[yes ? 0 : 1]);
  reply(!!yes);
}
$("btnYes").onclick = () => answerYes(true);
$("btnNo").onclick = () => answerYes(false);
$("typed").onsubmit = (ev) => { ev.preventDefault(); reply($("typedInput").value); };

function banner(e) {
  $("bannerTitle").textContent = e.title || "cuse needs you";
  $("bannerText").textContent = e.text || "";
  $("banner").hidden = false;
  if (!S.ask) setState("ask");
  setTicker("", e.title || "Needs you", false);
  clearTimeout(S.bannerTimer);
  S.bannerTimer = setTimeout(hideBanner, 90000);
}
function hideBanner() {
  $("banner").hidden = true;
  if (!S.ask && !S.ended && body.classList.contains("state-ask")) setState("working");
}

// -------------------------------------------------------------- approvals

async function loadPolicy() {
  S.policy = await call("/policy");
  renderRules();
}

function renderRules() {
  const p = S.policy;
  if (!p || !p.modes) return;
  // Free mode and the defences (docs/designs/free-mode.md): one switch, two defences that stay on.
  const sw = (id, on, label, note) => `<label class="rule" style="display:flex;gap:8px;align-items:center">
      <input type="checkbox" data-sw="${id}" ${on ? "checked" : ""}><span class="rule-name">${esc(label)}</span>
      <span class="rule-words">${esc(note)}</span></label>`;
  const head = sw("free", p.free, "Free mode", p.free ? "On (" + (p.free_by || "policy.toml") + "): every rule below is Allow unless set by hand"
      : (p.refused || "Every rule Allow; the defences below stay on"))
    + Object.entries(p.defences || {}).map(([d, on]) => sw("d:" + d, on, d === "strip_addressed"
      ? "Cut page text addressed to AI agents" : "Trace page text that leaves the PC", on ? "On" : "Off: a page can give the agent orders")).join("");
  $("rules").innerHTML = head + Object.keys(p.kinds).map((kind) => {
    const [name, words] = p.kinds[kind].split(/:\s(.+)/);
    const k = KIND[kind] || { icon: "shield" };
    const mode = p.modes[kind], at = MODES.findIndex(([m]) => m === mode);
    return `<div class="rule" data-kind="${kind}">
      <div class="rule-head"><svg><use href="#i-${k.icon}"/></svg><span class="rule-name">${esc(name)}</span></div>
      <div class="rule-words">${esc(words || "")}</div>
      <div class="seg" data-mode="${mode}"><span class="thumb" style="transform:translateX(${at * 100}%)"></span>
        ${MODES.map(([m, label]) => `<button data-mode="${m}" class="${m === mode ? "on" : ""}">${label}</button>`).join("")}
      </div></div>`;
  }).join("");
  $("rules").querySelectorAll(".seg button").forEach((b) => (b.onclick = () => setMode(b.closest(".rule"), b.dataset.mode)));
  $("rules").querySelectorAll("input[data-sw]").forEach((i) => (i.onchange = async () => {
    const id = i.dataset.sw;
    const got = await post("/policy", id === "free" ? { free: i.checked } : { defence: id.slice(2), on: i.checked });
    if (got.modes) { S.policy = got; renderRules(); }
  }));
  $("appChips").innerHTML = p.apps.map((a) =>
    `<span class="app-chip">${esc(a)}<button title="Take ${esc(a)} off the list" data-app="${esc(a)}"><svg><use href="#i-close"/></svg></button></span>`).join("");
  $("appChips").querySelectorAll("button").forEach((b) => (b.onclick = () => saveApps(p.apps.filter((a) => a !== b.dataset.app))));
}

async function setMode(row, mode) {
  const seg = row.querySelector(".seg"), at = MODES.findIndex(([m]) => m === mode);
  seg.dataset.mode = mode;
  seg.querySelector(".thumb").style.transform = `translateX(${at * 100}%)`;
  seg.querySelectorAll("button").forEach((b) => b.classList.toggle("on", b.dataset.mode === mode));
  const got = await post("/policy", { kind: row.dataset.kind, mode });
  if (got.modes) {
    S.policy = got;
    row.classList.remove("saved"); void row.offsetWidth; row.classList.add("saved");
    setTimeout(() => row.classList.remove("saved"), 1600);
  }
}

async function saveApps(apps) {
  const got = await post("/policy", { apps });
  if (got.modes) { S.policy = got; renderRules(); }
}
$("appAdd").onsubmit = (ev) => {
  ev.preventDefault();
  const v = $("appInput").value.trim().toLowerCase();
  if (v && S.policy && !S.policy.apps.includes(v)) saveApps([...S.policy.apps, v]);
  $("appInput").value = "";
};
$("btnPolicy").onclick = () => post("/window", { do: "policy" });

// ------------------------------------------------------------ the chrome

function placeInk() {
  const on = document.querySelector(".tab.on"), ink = $("tabInk");
  if (!on) return;
  ink.style.left = `${on.offsetLeft + 9}px`;
  ink.style.width = `${on.offsetWidth - 18}px`;
}
document.querySelectorAll(".tab").forEach((tab) => (tab.onclick = () => {
  document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("on", t === tab));
  document.querySelectorAll(".pane").forEach((p) => p.classList.toggle("on", p.id === `pane-${tab.dataset.pane}`));
  // Settings get the whole console; the capsule above still says what the run is doing.
  body.classList.toggle("pane-rules", tab.dataset.pane === "rules");
  body.classList.toggle("pane-display", tab.dataset.pane === "display");
  placeInk();
  if (tab.dataset.pane === "rules") loadPolicy();
  if (tab.dataset.pane === "activity") { const log = $("log"); log.scrollTop = log.scrollHeight; }
}));

$("btnSize").onclick = () => { S.openedForAsk = false; setSize(!S.open); };
$("btnClose").onclick = () => post("/window", { do: "close" });
$("btnStop").onclick = () => { post("/stop"); };
$("btnTake").onclick = () => { if (S.run && !S.ended) post("/hold", { held: !S.held }); };
$("steer").onsubmit = (ev) => {
  ev.preventDefault();
  const text = $("steerInput").value.trim();
  if (!text || !S.run || S.ended) return;
  post("/steer", { text });
  $("steerInput").value = "";
  const form = $("steer");
  form.classList.remove("sent"); void form.offsetWidth; form.classList.add("sent");
};
$("btnCopy").onclick = () => navigator.clipboard && navigator.clipboard.writeText($("answerText").textContent);
$("bar").addEventListener("dblclick", (ev) => { if (!ev.target.closest("button")) $("btnSize").click(); });

document.addEventListener("keydown", (ev) => {
  if (ev.target.tagName === "INPUT" && ev.key !== "Escape") return;
  const r = S.ask && S.ask.r, key = ev.key.toLowerCase();
  if (r) {
    const yesNo = r.kind === "approval" || r.kind === "handover" || isYesNo(r);
    if (yesNo && (key === "y" || key === "enter")) return answerYes(true);
    if (yesNo && (key === "n" || key === "escape")) return answerYes(false);
    if (r.kind === "choice" && /^[1-9]$/.test(key) && r.options[Number(key) - 1]) return reply(r.options[Number(key) - 1]);
    return;
  }
  if (key === "e") $("btnSize").click();
  if (key === "h" && S.run && !S.ended) $("btnTake").click();
  if (key === "t" && S.run && !S.ended) {
    ev.preventDefault();
    const focusSteer = () => { document.querySelector('.tab[data-pane="activity"]').click(); $("steerInput").focus(); };
    if (S.open) focusSteer(); else { setSize(true); setTimeout(focusSteer, 420); }
  }
  if (key === "s" && (body.classList.contains("state-working"))) $("btnStop").click();
});

// --------------------------------------------------------------- connect

async function start() {
  applySettings(false);
  const got = await call("/snapshot?since=0");
  (got.events || []).forEach((e) => apply(e, true));
  budgets();
  const stream = () => {
    const src = new EventSource(`/stream?token=${TOKEN}&since=${S.seq}`);
    src.onmessage = (m) => apply(JSON.parse(m.data), false);
    src.onerror = () => { src.close(); setTimeout(stream, 1000); };
  };
  stream();
  let open = false;
  try { open = localStorage.getItem("cuse.open") === "1"; } catch (e) { /* no storage */ }
  setTimeout(() => { if (open || S.ask) setSize(true, !!S.ask && !open); }, 350);
  loadPolicy();
}
start();
