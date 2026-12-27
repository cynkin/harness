"""Every limit in cuse, editable in Settings › Limits (docs/designs/limits.md).

One catalogue, `CATALOG`, holds each cap with its default, group, unit and a plain description.
Code reads a limit with `get(config, key)`:

    cap = limits.get(ctx.config, "files.read_lines")
    if cap and n > cap: ...

- A missing setting gives the catalogue default, which is today's module constant, so a cuse.toml
  without the key behaves exactly as before.
- `off` entries: 0 means "no limit" and `get` returns None.
- `zero_max` entries (caps that protect the PC from outside requests): 0 means the built-in
  maximum (the ceiling), never unlimited.
- `floor` / `ceiling` are enforced on read and on save. Security counters have a floor (0 never
  means unlimited guesses); the gate's own input caps and thresholds may only move stricter.

Modules without a config at hand read `get(None, key)`: that is the config the run or the app
set with `set_current` (loop.run and the app do), else the default. `get_default(key)` ignores
settings altogether.
"""
from __future__ import annotations

from dataclasses import dataclass, field

KiB, MiB, GiB = 1024, 1024 ** 2, 1024 ** 3

UNITS = ("count", "chars", "tokens", "bytes", "seconds", "ms", "px", "ratio", "percent", "switch", "usd",
         "choice")

RUN = "Run"
MODEL = "Model calls"
CONTEXT = "Context and memory"
FILES = "Files and search"
WEB = "Web and browser"
APPS = "Apps and sight"
SHELL = "Shell and code"
AGENTS = "Sub-agents and plans"
REVIEW = "Review"
SCHEDULE = "Schedule"
PHONE = "Phone, Telegram and the pane"
SERVER = "App server"
SAFETY = "Safety counters"
GROUPS = (RUN, MODEL, CONTEXT, FILES, WEB, APPS, SHELL, AGENTS, REVIEW, SCHEDULE, PHONE, SERVER, SAFETY)


@dataclass(frozen=True)
class Limit:
    key: str
    default: object                 # int, float, or str (unit "choice")
    group: str
    unit: str
    text: str                       # one line, plain words
    off: bool = False               # 0 means "no limit"
    floor: float | None = None
    ceiling: float | None = None
    note: str = ""                  # why a floor or ceiling, or when it takes effect
    zero_max: bool = False          # 0 means the ceiling (the built-in maximum), not unlimited
    choices: tuple = field(default=())

    @property
    def kind(self) -> type:
        if self.unit == "choice":
            return str
        return float if isinstance(self.default, float) else int

    def as_dict(self) -> dict:
        return {"key": self.key, "default": self.default, "group": self.group, "unit": self.unit,
                "text": self.text, "off": self.off, "floor": self.floor, "ceiling": self.ceiling,
                "note": self.note, "zero_max": self.zero_max, "choices": list(self.choices),
                "type": self.kind.__name__}


STRICTER_UP = "The gate's own input: it may only be raised (stricter)."
STRICTER_DOWN = "The gate's own input: it may only be lowered (stricter)."
GUESSES = "A security counter: 0 never means unlimited guesses."
OUTSIDE = "Protects the PC from outside requests: 0 means the built-in maximum, not unlimited."
WALL = ("A wall of the run_code sandbox: the program cannot start other processes, which would run "
        "unseen by the gate (run-code.md). Fixed at 1.")
NEXT_RUN = ""


def _L(key, default, group, unit, text, **kw) -> Limit:
    return Limit(key, default, group, unit, text, **kw)


_ENTRIES = [
    # ---- Run
    _L("steps", 0, RUN, "count", "Steps (model calls) one run may take.", off=True),
    _L("seconds", 0, RUN, "seconds", "How long one run may last.", off=True),
    _L("tokens", 2_000_000, RUN, "tokens", "New tokens one run may use (cache hits not counted).", off=True),
    _L("cost", 2.00, RUN, "usd", "The most one run may spend, in US dollars.", off=True),
    _L("limit_by", "cost", RUN, "choice", "What caps a run's spend: cost, tokens, or both (whichever comes first).",
       choices=("tokens", "cost", "both")),
    _L("cache.warm_seconds", 0.0, MODEL, "seconds", "While a run waits, ping the cache of an OpenAI or Anthropic main model this often (0: never).", off=True),
    _L("cache.warm_max", 3, MODEL, "count", "Cache pings in one wait at most."),
    _L("cache.warm_min_tokens", 4000, MODEL, "tokens", "Ping only when the prompt is at least this long."),
    _L("run.note_wait", 1, RUN, "switch",
       "A note waits until the current plan step ends; \"send now\" delivers it at once (1 on, 0 off: every note at the next step)."),
    _L("run.note_wait_steps", 20, RUN, "count", "Steps a note may wait for its plan step to end before it is delivered anyway.", off=True),
    _L("run.steer", 1, RUN, "switch", "A note sent during a reply's calls skips its remaining actions (1 on, 0 off)."),
    _L("goal.rounds", 0, RUN, "count", "Rounds a request may take toward its goal; later rounds share the dollar cap.",
       off=True),
    _L("goal.fresh", 0, RUN, "switch", "With rounds: each later round starts a new session, handed the last answer (1 on, 0 off)."),
    _L("goal.fresh_chars", 16_000, RUN, "chars", "Characters of the last round's answer a fresh round is handed."),
    _L("run.durable", 0, RUN, "switch", "Log each call before it runs; a resume after a crash reruns reads and marks the rest interrupted (1 on, 0 off)."),
    _L("run.program_full_auto", 0, RUN, "switch", "A program driving cuse (SDK or RPC) may start a run in full auto (off: it is refused)."),
    _L("approval_seconds", 300, RUN, "seconds", "How long a question to you waits; unanswered counts as no."),
    _L("run.parallel_workers", 4, RUN, "count", "Maximum simultaneous tool calls per reply.", floor=1, ceiling=32),
    _L("parallel", 1, RUN, "switch", "Run several tools of one reply together (off: only those marked safe)."),
    _L("keep_awake", 1, RUN, "switch", "Keep the PC awake while a run works."),
    _L("run.drift_every", 25, RUN, "count", "Steps between asking the checker whether the work still serves the request.", off=True),
    _L("run.read_streak", 12, RUN, "count", "Replies in a row that only read, with no plan, before a reminder to get what is missing or finish.", off=True),
    _L("run.blocked_stalls", 2, RUN, "count", "Times stuck with next to nothing new achieved in between before the reminder says to finish as \"cannot\" if no tool can do the blocked part.", off=True),
    _L("run.blocked_moves", 2, RUN, "count", "New actions that worked between two such times that count as real progress and start the count again."),
    _L("run.same_core", 3, RUN, "count", "The same note or plan call this many times running counts as stuck."),
    _L("run.max_silent", 3, RUN, "count", "Replies in a row without a tool call before the run gives up."),
    _L("run.replay_runs", 1, RUN, "switch", "A task done before (same words, finish checked) first replays its actions without the model (1 on, 0 off)."),
    _L("run.finish_with_list", 1, RUN, "switch", "The prompt tells the model to send finish in the same reply after a do_steps list when the outcome is predictable (1 on, 0 off)."),
    _L("run.text_finish", 1, RUN, "switch", "A reply with an answer and no tool, after an action, is a finish attempt, checked as any finish (1 on, 0 off)."),
    _L("run.replay_finish", 1, RUN, "switch", "After a replay that ran through, cuse sends the finish itself (checked as any finish); the model is called only if the check refuses (1 on, 0 off)."),
    _L("run.short_plans", 1, RUN, "switch", "The prompt asks for a plan only when a task needs more than one do_steps list or about six steps (1), instead of for any task of several steps (0)."),
    _L("run.read_proof", "shadow", RUN, "choice", "A finish after a press on an app window whose answer's values all show in what that press brought into the window: shadow works the proof out and logs it while the model check decides; on lets the proof stand in for the check; off skips it.",
       choices=("off", "shadow", "on")),
    _L("run.gate_early", 1, RUN, "switch", "The permission check's questions for every action of one reply are asked together; each decision still comes in order and changes in nothing (1 on, 0 off)."),
    _L("run.early_done", 0, RUN, "switch", "After an action that changed the window, Jev checks whether the goal is done while the model writes its next reply; a sure yes ends the run there and that reply never runs (1 on, 0 off)."),
    _L("run.early_done_sure", 0.9, RUN, "ratio", "Jev's yes that the goal is done ends the run early at this confidence or above.", floor=0.5),
    _L("run.early_done_wait", 0.5, RUN, "seconds", "Most time a reply waits for the early done check after it arrives; a later answer is not used."),
    _L("run.max_refusals", 2, RUN, "count", "Finish refusals sent back to the model; the next finish ends the run."),
    _L("run.max_rounds", 2, RUN, "count", "Finishes the review or the code checks may turn down; the last ends it as doubted."),
    _L("run.same_view", 4, RUN, "count", "The same screen this many times in the recent window counts as stuck."),
    _L("run.unchanged", 3, RUN, "count", "Actions in a row that changed nothing before the run counts as stuck."),
    _L("run.open_again", 30, RUN, "seconds", "The same web address opened again within this many seconds counts as stuck (a reminder, never a stop).", off=True),
    _L("run.retype", 3, RUN, "count", "The same text typed this many times in a run, by any typing tool, counts as stuck (a reminder, never a stop). Two is common: a password and its confirm field.", off=True),
    _L("run.refused_turns", 3, RUN, "count", "Replies in a row whose every action the permission check or the person refused before the run counts as stuck.", off=True),
    _L("run.retries", 3, RUN, "count", "Tries again when no model could be reached."),
    _L("run.retry_wait", 30, RUN, "seconds", "Wait between those tries."),
    _L("run.stop_wait", 5.0, RUN, "seconds", "Time a stopping run gets to close its browsers and write its end."),
    _L("run.ask_options", 6, RUN, "count", "Choices offered at most in one question to you."),
    # ---- Model calls
    _L("step_tokens", 16_000, MODEL, "tokens", "The longest reply a model may write in one step."),
    _L("tool_loading", "auto", MODEL, "choice", "How tools are offered: all at once, lazily, or chosen automatically.",
       choices=("auto", "lazy", "all")),
    _L("model.network_wait", 60.0, MODEL, "seconds", "How long a model call waits for the network to come back."),
    _L("model.lazy_tokens_hosted", 40_000, MODEL, "tokens", "Tool list size above which a hosted model gets tools lazily."),
    _L("model.advice_words", 120, MODEL, "count", "Words of advice the advisor gives a stuck run."),
    # ---- Context and memory
    _L("result_chars", 40_000, CONTEXT, "chars", "Characters kept of one tool result; the rest is filed."),
    _L("context.turn_chars", 120_000, CONTEXT, "chars",
       "Characters all the results of one reply may keep together; later ones are filed sooner.", off=True),
    _L("context.turn_floor", 4_000, CONTEXT, "chars", "Characters a result keeps however little of the reply's budget is left."),
    _L("export.result_chars", 4_000, CONTEXT, "chars", "Characters of one tool result in a session's HTML export.", off=True),
    _L("devtools.body_chars", 20_000, CONTEXT, "chars", "Characters of one response body browser_devtools shows."),
    _L("devtools.keep_events", 400, CONTEXT, "count", "Console and network events kept per tab for browser_devtools."),
    _L("catalog.max_bytes", 40 * 1024 * 1024, MODEL, "bytes", "Largest Models.dev download `cuse providers refresh` takes."),
    _L("catalog.fetch_seconds", 60.0, MODEL, "seconds", "How long `cuse providers refresh` waits for Models.dev."),
    _L("push.send_seconds", 15.0, PHONE, "seconds", "How long a push notice may take to send."),
    _L("push.goal_chars", 120, PHONE, "chars", "Characters of the goal a push notice shows."),
    _L("devtools.headers", 0, CONTEXT, "switch",
       "browser_devtools shows a response's request and response headers, cookies included (1 on, 0 off)."),
    _L("schedule.ask", 1, SCHEDULE, "switch",
       "A scheduled or automation run asks the owner in the app when it needs a yes (1), or refuses at once (0)."),
    _L("schedule.ask_seconds", 3600.0, SCHEDULE, "seconds", "How long an unattended run waits for the owner's answer before it is a no."),
    _L("automations.own_writes", 1, SCHEDULE, "switch",
       "A run's own writes that would set off an automation ask the owner first (1), or are taken in silently (0)."),
    _L("automations.max_body", 1_000_000, SCHEDULE, "bytes", "Largest webhook body an automation takes.", off=True),
    _L("automations.mail_take", 5, SCHEDULE, "count", "Mails taken per look at an automation's mailbox."),
    _L("automations.poll_seconds", 2.0, SCHEDULE, "seconds", "How often an automation's folder is looked at."),
    _L("automations.settle_seconds", 5.0, SCHEDULE, "seconds", "Quiet needed after a change before an automation runs."),
    _L("automations.gap_seconds", 60.0, SCHEDULE, "seconds", "Least time between two runs of one automation."),
    _L("automations.max_files", 20_000, SCHEDULE, "count", "Files one automation looks at."),
    _L("automations.max_runs_per_hour", 6, SCHEDULE, "count", "Automation runs in one hour, all of them together.", off=True),
    _L("automations.trigger_chars", 16_000, SCHEDULE, "chars", "Characters of a webhook body or a mail given to its run."),
    _L("automations.max_queued", 20, SCHEDULE, "count", "Webhook calls and mails waiting for their run."),
    _L("automations.mail_poll_seconds", 60.0, SCHEDULE, "seconds", "How often a mail automation's mailbox is looked at."),
    _L("context_tokens", 256_000, CONTEXT, "tokens", "Context size; older results are shortened above it."),
    _L("context.compact_at_pct", 80, CONTEXT, "percent", "Compact a chat when its context passes this share of the size.",
       floor=50, ceiling=95, note="Runs, sub-agents and side chats (compaction-next.md)."),
    _L("context.keep", 12, CONTEXT, "count", "Newest messages never shortened nor summarised."),
    _L("context.trim_over", 8192, CONTEXT, "chars", "An older result longer than this is trimmed.", off=True),
    _L("context.trim_head", 4096, CONTEXT, "chars", "Characters kept from the start of a trimmed result."),
    _L("context.trim_tail", 1024, CONTEXT, "chars", "Characters kept from the end of a trimmed result."),
    _L("context.short_enough", 200, CONTEXT, "chars", "An older observation shorter than this is left alone."),
    _L("context.message_chars", 2000, CONTEXT, "chars", "Characters of one message the summary helper reads."),
    _L("context.instructions_chars", 8000, CONTEXT, "chars", "Characters read of each CUSE.md, AGENTS.md or CLAUDE.md.", off=True),
    _L("context.command_chars", 20_000, CONTEXT, "chars", "Characters of a custom slash command's text.", off=True),
    _L("skills.memory_chars", 2500, CONTEXT, "chars", "Characters of MEMORY.md read at run start.", off=True),
    _L("skills.index_lines", 40, CONTEXT, "count", "Skills listed in the index a run sees."),
    _L("skills.description_chars", 160, CONTEXT, "chars", "Characters of one skill's description."),
    _L("skills.skill_chars", 6000, CONTEXT, "chars", "Characters of one skill as read.", off=True),
    _L("skills.long_run", 15, CONTEXT, "count", "A run with more steps than this is worth a skill proposal."),
    _L("skills.failed_calls", 3, CONTEXT, "count", "Failed calls of one tool that are worth a skill proposal."),
    _L("search.result_chars", 2000, CONTEXT, "chars", "Characters of one past-session search result."),
    _L("search.text_chars", 8000, CONTEXT, "chars", "Characters indexed of any one row of a past session."),
    # ---- Files and search
    _L("files.read_lines", 400, FILES, "count", "Lines read_file gives when no limit is asked.", off=True),
    _L("files.line_chars", 2000, FILES, "chars", "One very long line (minified code) is cut here.", off=True),
    _L("files.list_entries", 300, FILES, "count", "Entries list_dir shows.", off=True),
    _L("files.find_results", 200, FILES, "count", "Results find_files gives.", off=True),
    _L("files.search_matches", 100, FILES, "count", "Matches search_text gives.", off=True),
    _L("files.search_file_bytes", 5_000_000, FILES, "bytes", "Bigger files are skipped by search_text.", off=True),
    _L("files.seconds", 30, FILES, "seconds", "find_files and search_text stop walking after this.", off=True),
    _L("files.span_lines", 10, FILES, "count", "Lines shown of one multiline match."),
    _L("files.context_max", 20, FILES, "count", "Context lines a search may ask for around a match."),
    _L("files.document_chars", 6000, FILES, "chars", "Characters read of a document (PDF, Word) as text.", off=True),
    _L("files.undo_bytes", 50 * MiB, FILES, "bytes", "Bigger files are not copied for undo before a change.", off=True),
    _L("files.diff_bytes", 2 * MiB, FILES, "bytes", "Bigger files show no line diff in the app's Changes."),
    _L("files.compare_bytes", 50 * MiB, FILES, "bytes", "Bigger files are compared by size, not by hash.", off=True),
    _L("artifacts.max_bytes", 0, FILES, "bytes", "Largest page the publish tool writes.", off=True),
    # ---- Web and browser
    _L("bot_checks", 1, WEB, "switch", "No effect in this edition: CAPTCHAs and bot checks always go to you."),
    _L("web.page_chars", 5000, WEB, "chars", "Characters of a page's text web_fetch gives per call.", off=True),
    _L("web.empty", 200, WEB, "chars", "Less page text than this: the page is read again in a browser."),
    _L("web.short_links", 20, WEB, "count", "A page with no more links than this lists them all."),
    _L("web.file_links", 10, WEB, "count", "Links to files listed of one page."),
    _L("web.answer_chars", 60_000, WEB, "chars", "Characters of a page's text the helper reads to answer.", off=True),
    _L("web.read_chars", 3000, WEB, "chars", "Characters of a page's text the reader keeps.", off=True),
    _L("web.max_links", 40, WEB, "count", "Links the reader keeps of one page.", off=True),
    # research-pane.md: web_crawl and web_extract
    _L("web.crawl_pages", 25, WEB, "count", "Most pages one web_crawl reads.", floor=1, ceiling=200),
    _L("web.crawl_depth", 2, WEB, "count", "Most link levels one web_crawl follows from its start.", floor=0, ceiling=5),
    _L("web.crawl_delay", 1.0, WEB, "seconds", "Wait between two requests of a crawl (a site's Crawl-delay may raise it).",
       floor=0.0, ceiling=30.0),
    _L("web.crawl_seconds", 180, WEB, "seconds", "Longest one web_crawl may take.", floor=5, ceiling=1800),
    _L("web.crawl_excerpt", 240, WEB, "chars", "Characters of each crawled page shown in the result."),
    _L("web.extract_pages", 20, WEB, "count", "Most pages one web_extract reads.", floor=1, ceiling=100),
    _L("web.extract_rows", 500, WEB, "count", "Rows of a dataset kept in the run's log and the pane (the files keep all).",
       floor=10, ceiling=5000),
    _L("web.extract_shown", 15, WEB, "count", "Rows of a dataset shown to the model in the result."),
    _L("browser.max_controls", 150, WEB, "count", "Controls listed of one page; more are cut by distance from the view.", off=True),
    _L("browser.value_chars", 80, WEB, "chars", "Characters of a field's value as listed."),
    _L("browser.options", 15, WEB, "count", "A dropdown's options shown; the rest are counted."),
    _L("browser.new_shown", 25, WEB, "count", "New controls named after an action."),
    _L("browser.text_both", 3000, WEB, "chars", "Page text shown beside the controls."),
    _L("browser.text_only", 8000, WEB, "chars", "Page text shown when only the text is asked."),
    _L("browser.frame_timeout", 3, WEB, "seconds", "How long one frame of a page gets to answer."),
    _L("browser.pointer_cap", 0.3, WEB, "seconds", "Most time the visible pointer adds to one action."),
    _L("browser.stale_seconds", 900, WEB, "seconds", "A hidden browser older than this is a leftover and is closed."),
    _L("media.tts_chars", 10_000, WEB, "chars", "Most characters one speak call may turn into speech."),
    _L("media.asr_bytes", 8 * MiB, WEB, "bytes", "Largest audio file transcribe sends."),
    _L("media.ocr_bytes", 100 * MiB, WEB, "bytes", "Largest document read_document sends."),
    _L("media.ocr_chars", 100_000, WEB, "chars", "Characters of a document's text read_document gives per call.", off=True),
    _L("media.timeout_seconds", 180, WEB, "seconds", "How long one speech or document request may take."),
    _L("media.ocr_usd_per_1000_pages", 0.225, WEB, "usd", "Price of reading 1,000 document pages (DeepSeek OCR)."),
    _L("media.tts_usd_per_10000_chars", 0.45, WEB, "usd", "Price of 10,000 characters of speech (DeepSeek TTS)."),
    _L("media.asr_usd_per_hour", 0.116, WEB, "usd", "Price of an hour of transcribed audio (DeepSeek ASR)."),
    _L("documents.timeout_seconds", 120, FILES, "seconds", "How long one LibreOffice or pandoc conversion may take."),
    _L("documents.render_pages", 4, FILES, "count", "Pages render_document shows in one call."),
    _L("documents.render_scale", 1.5, FILES, "ratio", "Size of a rendered page (1 = 72 dots per inch)."),
    _L("documents.text_chars", 20_000, FILES, "chars", "Characters of a document or sheet the document tools give.", off=True),
    _L("documents.bytes", 100 * MiB, FILES, "bytes", "Largest file the document tools take.", off=True),
    _L("voice.seconds", 60.0, WEB, "seconds", "Longest /voice recording; Ctrl+C ends it sooner (speech recognition takes 120 at most)."),
    # ---- Apps and sight
    _L("driver_images", 1, APPS, "switch", "Send screenshots to a main model that can read pictures."),
    _L("apps.open_wait", 45.0, APPS, "seconds", "Time an opened app has to show its window."),
    _L("apps.close_wait", 2.0, APPS, "seconds", "Time a closed app has to go."),
    _L("apps.settle_cap", 2.5, APPS, "seconds", "Most time a read after an action waits for the window to settle."),
    _L("apps.unchanged_wait", 1.0, APPS, "seconds", "Least time a read waits while the window still looks as before."),
    _L("app.saved_file_wait", 1.0, APPS, "seconds", "Most time to wait, after a file dialog closed on a full path, for that file to appear before saying it is not there."),
    _L("app.type_max_chars", 4000, APPS, "chars", "Most characters one app_type call types."),
    _L("app.dialog_read_seconds", 0.8, APPS, "seconds", "Most time the read of a dialog an action opened takes before what was read so far is returned."),
    _L("apps.poll", 0.15, APPS, "seconds", "How often a settling window is read."),
    _L("apps.settle_signals", 1, APPS, "switch", "A settling window keeps being read while it says it is working (a progress bar moving, a chat still writing), up to the settle cap (1 on, 0 off)."),
    _L("apps.loading_question", 1, APPS, "switch", "At the settle cap, a window still changing for no reason its read gives is put to Jev once: still loading? (1 on, 0 off; never a chat model)."),
    _L("apps.loading_sure", 0.7, APPS, "ratio", "Jev's yes to \"still loading?\" marks the read as loading at this confidence or above."),
    _L("apps.value_wait", 1.0, APPS, "seconds", "Most time a typed field is read back until it holds the text."),
    _L("apps.reads_kept", 8, APPS, "count", "Recent window reads kept to name what changed."),
    _L("apps.label_options", 40, APPS, "count", "Controls the decision model chooses among for a label no control matches exactly."),
    _L("apps.max_controls", 400, APPS, "count", "Controls listed of one window.", off=True),
    _L("apps.full_controls", 5000, APPS, "count", "Controls listed by a full read (app_read full=true).", off=True),
    _L("apps.value_chars", 80, APPS, "chars", "Characters of a control's value as listed."),
    _L("apps.options", 15, APPS, "count", "A list's options shown; the rest are counted."),
    _L("apps.new_shown", 25, APPS, "count", "New controls named after an action."),
    _L("apps.text_both", 3000, APPS, "chars", "Window text shown beside the controls."),
    _L("apps.text_only", 8000, APPS, "chars", "Window text shown when only the text is asked."),
    _L("apps.field_text", 3000, APPS, "chars", "Characters of a long field's whole value (a document)."),
    _L("apps.terminal_lines", 40, APPS, "count", "A terminal's last lines, read as its value."),
    _L("apps.max_depth", 14, APPS, "count", "How deep the window's control tree is read."),
    _L("apps.page_depth", 30, APPS, "count", "How deep a web page inside an app is read."),
    _L("apps.offscreen_cap", 20, APPS, "count", "Controls out of view that are still listed."),
    _L("apps.offscreen_per_region", 10, APPS, "count", "Of those, at most this many from one region."),
    _L("apps.snapshots_kept", 3, APPS, "count", "Window snapshots kept for comparing."),
    _L("apps.pattern_wait", 3.0, APPS, "seconds", "Time a control's action gets to answer."),
    _L("apps.bulk_wait", 4.0, APPS, "seconds", "Time the fast tree read gets before the slow walk reads the window."),
    _L("apps.msaa_wait", 3.0, APPS, "seconds", "Time the older accessibility read gets."),
    _L("apps.msaa_cap", 400, APPS, "count", "Controls the older accessibility read lists."),
    _L("apps.msaa_depth", 25, APPS, "count", "How deep the older accessibility read goes."),
    _L("apps.handover_quiet", 1.5, APPS, "seconds", "Time without your input before the agent may act again."),
    _L("apps.own_input", 0.35, APPS, "seconds", "Input this soon after the agent's own counts as the agent's."),
    _L("apps.clipboard_chars", 20_000, APPS, "chars", "Characters read from the clipboard.", off=True),
    _L("apps.notes", 1, APPS, "switch", "Your notes for an app (notes/apps/<app>.md in the home folder) are shown to the model while that app is worked in (1 on, 0 off)."),
    _L("apps.notes_chars", 1500, APPS, "chars", "Characters of one app's notes shown to the model; the rest is cut.", floor=100),
    _L("device.elicit_wait", 300, APPS, "seconds", "Time you have to answer a permission question in an MCP client."),
    _L("mcp_server.event_chars", 2000, APPS, "chars", "Characters of one field of a session event that cuse's MCP server returns."),
    _L("mcp_server.runs", 2, APPS, "count", "Runs cuse's MCP server may have going at once.", floor=1),
    _L("sight.long_edge", 1568, APPS, "px", "Longest edge of a screenshot sent to the main model."),
    _L("sight.model_width", 1280, APPS, "px", "Widest picture sent to a vision model."),
    _L("sight.settle", 0.45, APPS, "seconds", "Most time a window may take to settle after an action before it is looked at again."),
    _L("sight.poll", 0.06, APPS, "seconds", "How often a settling window is captured; it is looked at once two captures agree."),
    _L("sight.settle_signals", 1, APPS, "switch", "A caret blinking does not count as the window changing, and a small area still turning (a spinner) keeps it settling, up to sight.settle (1 on, 0 off)."),
    _L("sight.list_max", 40, APPS, "count", "Numbered regions listed in a reply."),
    _L("sight.text_first", 1, APPS, "switch", "A question to look or screen_read is answered from the window's text and marks, without the vision model, unless it asks how something looks (colour, shape, picture) or no text was read (1 on, 0 off)."),
    _L("sight.jev", 1, APPS, "switch", "Jev finds targets on screen: from the window's list, then on its picture (1 on, 0 off)."),
    _L("sight.jev_sure", 0.5, APPS, "ratio", "Jev's answer about where a target is, taken at this confidence or above."),
    _L("sight.answer_tokens", 400, APPS, "tokens", "Room for a vision model's description."),
    _L("sight.pick_tokens", 64, APPS, "tokens", "Room for a vision model's pick of a mark or a point."),
    _L("sight.unsure", 60, APPS, "percent", "A mark chosen with less certainty than this, with a rival named, is not acted on."),
    _L("sight.watch_max", 120.0, APPS, "seconds", "Longest a screen watch may last."),
    _L("sight.watch_min_ms", 100, APPS, "ms", "Shortest interval between two looks of a watch."),
    _L("sight.max_marks", 60, APPS, "count", "Numbers drawn on one screenshot."),
    _L("sight.password_wait", 2.0, APPS, "seconds", "Time the password-field search gets before a shot counts as unchecked."),
    _L("sight.first_frame", 1.0, APPS, "seconds", "Time a window capture waits for its first frame."),
    _L("sight.look_tokens", 200, APPS, "tokens", "Room for the answer of a look at the screen."),
    _L("sight.recheck", 60, APPS, "seconds", "Wait before a vision host that did not answer is asked again."),
    # ---- Shell and code
    _L("run_code", 1, SHELL, "switch", "Offer run_code to large models when the sandbox is on."),
    _L("code_calls", 200, SHELL, "count", "Tool calls one run_code program may make."),
    _L("code_seconds", 300, SHELL, "seconds", "How long one run_code program may run."),
    _L("shell.default_timeout", 60, SHELL, "seconds", "How long a shell command runs when no timeout is asked."),
    _L("shell.max_timeout", 600, SHELL, "seconds", "The longest timeout a shell command may ask for."),
    _L("sandbox.docker_network", 0, SHELL, "switch", "The Docker sandbox's commands may use the network (1 on, 0 off)."),
    _L("sandbox.docker_pids", 512, SHELL, "count", "Most processes one Docker sandbox command may run at once."),
    _L("terminal.most", 4, SHELL, "count", "Terminals (terminal_open) one run may have open at once.", off=True),
    _L("terminal.wait_seconds", 10, SHELL, "seconds", "How long terminal_send waits for a command when no wait is asked."),
    _L("terminal.max_wait", 120, SHELL, "seconds", "The longest wait terminal_send or terminal_read may ask for."),
    _L("terminal.ask_program_input", 1, SHELL, "switch", "Ask before text is typed into a program running in a terminal (1 on, 0 off)."),
    _L("shell.output_chars", 40_000, SHELL, "chars", "Characters of a command's output kept from one call.", off=True),
    _L("code.memory_bytes", 512 * MiB, SHELL, "bytes", "Memory a run_code program may use.", floor=64 * MiB,
       note="A job needs at least 64 MB."),
    _L("code.processes", 1, SHELL, "count", "Processes a run_code program may run.", floor=1, ceiling=1,
       note=WALL),
    _L("code.lines", 20, SHELL, "count", "Call lines shown in a run_code result."),
    _L("code.line_chars", 160, SHELL, "chars", "Characters of each of those lines."),
    _L("code.stderr_chars", 2000, SHELL, "chars", "Characters of stderr shown when a program fails."),
    _L("code.keep_bytes", 4_000_000, SHELL, "bytes", "Bytes of a program's output kept (the rest counted, its tail kept)."),
    _L("code.tail_bytes", 65_536, SHELL, "bytes", "Bytes of the output's tail kept."),
    _L("code.reply_chars", 8_000_000, SHELL, "chars", "Characters of one tool result handed to a program."),
    _L("sandbox.processes", 64, SHELL, "count", "Processes a sandboxed command may run at once.", floor=1,
       note="A job needs at least one process."),
    _L("sandbox.memory_bytes", 2 * GiB, SHELL, "bytes", "Memory a sandboxed command may use.", floor=64 * MiB,
       note="A job needs at least 64 MB."),
    _L("elevated.ask_seconds", 0, SHELL, "seconds", "How long the one admin question waits; unanswered then counts as no (off: as long as any question).",
       off=True),
    _L("elevated.program_yes", 0, SHELL, "switch", "A program driving cuse (SDK or RPC) may answer the admin question itself (off: only a person; full auto needs no answer)."),
    _L("elevated.idle", 600, SHELL, "seconds", "The admin helper ends after this long without a command."),
    _L("elevated.lifetime", 1800, SHELL, "seconds", "The admin helper ends after this long, whatever happens."),
    _L("elevated.output_chars", 20_000, SHELL, "chars", "Characters of an admin command's output."),
    _L("elevated.timeout", 300, SHELL, "seconds", "How long one admin command may run."),
    _L("elevated.device_text", 4000, SHELL, "chars", "Characters typed into an admin window in one call."),
    _L("elevated.device_wait", 90, SHELL, "seconds", "Time the admin helper waits on its worker for one call."),
    _L("elevated.accept_wait", 60, SHELL, "seconds", "Time the admin helper waits for cuse to connect."),
    _L("hooks.note_chars", 1000, SHELL, "chars", "Characters of a hook's output or reason."),
    _L("hooks.result_chars", 4000, SHELL, "chars", "Characters of a tool result handed to an after_tool hook."),
    _L("mcp.start_seconds", 15, SHELL, "seconds", "Time an MCP server gets to start."),
    _L("mcp.idle_seconds", 600, SHELL, "seconds", "An MCP server unused this long is stopped (started again on use).", off=True),
    _L("mcp.restarts", 3, SHELL, "count", "Restarts of an MCP server that died, per run."),
    _L("mcp.call_seconds", 60, SHELL, "seconds", "How long one MCP tool call may take."),
    _L("mcp.description_chars", 300, SHELL, "chars", "Characters of an MCP tool's description."),
    _L("mcp.schema_bytes", 4096, SHELL, "bytes", "Bytes of an MCP tool's input schema."),
    _L("mcp.login_seconds", 300, SHELL, "seconds", "How long an MCP sign-in waits for the browser's answer."),
    _L("mcp.http_seconds", 15, SHELL, "seconds", "How long one request of an MCP sign-in may take."),
    # ---- Sub-agents and plans
    _L("tasks", 20, AGENTS, "count", "Background tasks one run may start."),
    _L("tasks.wait_seconds", 60.0, AGENTS, "seconds", "How long task_wait waits when the model does not say."),
    _L("tasks.wait_max_seconds", 600.0, AGENTS, "seconds", "The longest task_wait may wait at once."),
    _L("team.max_items", 200, AGENTS, "count", "Items one session's shared task board may hold."),
    _L("plan_first", 0, AGENTS, "switch", "The first call of a run must be update_plan."),
    _L("replay", 1, AGENTS, "switch", "Offer saved step lists (macros) to replay."),
    _L("agents.at_once", 3, AGENTS, "count", "Sub-agents running at once.", floor=1),
    _L("agents.child_steps", 30, AGENTS, "count", "Steps one sub-agent may take."),
    _L("agents.stagger_seconds", 20, AGENTS, "seconds", "Longest a parallel sub-agent waits for the first one's cache.",
       off=True),
    _L("agents.chain_max", 6, AGENTS, "count", "Steps one delegate chain may have.", floor=1),
    _L("agents.chain_carry_chars", 8000, AGENTS, "chars", "Characters of a step's answer carried into the next as {prev}.",
       off=True),
    _L("agents.loop_max", 8, AGENTS, "count", "Rounds one delegate loop may run at most.", floor=1),
    _L("learn.on", 1, AGENTS, "switch", "After a done run, one cheap call saves a memory or skill worth keeping."),
    _L("learn.max_writes", 3, AGENTS, "count", "Memories and skills the learning pass may save per run.", floor=1),
    _L("curator.unused_days", 60, AGENTS, "count", "Days unused before the tidy pass archives a skill.", off=True),
    _L("run.auto_checkpoint", 1, AGENTS, "switch", "Mark a checkpoint at the start of every follow-up."),
    _L("model.repeat_window", 120, AGENTS, "chars", "Length of a fragment the repetition guard watches.", floor=20),
    _L("model.repeat_times", 6, AGENTS, "count", "Repeats in a row of that fragment that cut a reply.", off=True),
    _L("model.empty_expensive_tokens", 4000, AGENTS, "tokens",
       "An empty reply that used this many tokens is tried again only once.", off=True),
    _L("workflow.max_stages", 8, AGENTS, "count", "Stages in one workflow.", floor=1),
    _L("workflow.max_tasks", 24, AGENTS, "count", "Sub-agents one workflow may start in all.", floor=1),
    _L("workflow.answer_chars", 4000, AGENTS, "chars", "Characters of an earlier answer put into a later task.",
       floor=200),
    _L("plan.max_rows", 500, AGENTS, "count", "Rows one run_plan may go through."),
    _L("plan.max_inline", 20, AGENTS, "count", "Rows given inline to run_plan."),
    _L("plan.max_steps", 30, AGENTS, "count", "Steps in one run_plan."),
    _L("plan.max_depth", 3, AGENTS, "count", "How deep run_plans may nest."),
    _L("plan.max_calls", 3000, AGENTS, "count", "Tool calls one run_plan may make."),
    _L("plan.pattern_chars", 200, AGENTS, "chars", "Characters of a pattern in a run_plan check."),
    _L("plan.search_chars", 20_000, AGENTS, "chars", "Characters a run_plan check searches."),
    _L("steps.max_steps", 25, AGENTS, "count", "Steps in one do_steps list."),
    _L("steps.max_rows", 200, AGENTS, "count", "Rows one do_steps list may go through."),
    _L("steps.line_chars", 160, AGENTS, "chars", "Characters of a step's result kept in the summary."),
    _L("steps.opening_look", 1, AGENTS, "switch", "A run with window tools starts with the open windows listed (1 on, 0 off)."),
    _L("steps.opening_read", "named", AGENTS, "choice", "A run with window tools also starts with one window read: the one the goal names by its title (named), that one or else the first listed (front), or none (off).",
       choices=("off", "named", "front")),
    _L("steps.unchanged_goes_on", 1, AGENTS, "switch", "A step of the model's own do_steps list that changed nothing, asked for nothing (no expect) and is not the last lets the list go on (1) instead of stopping it (0); a replayed step always stops."),
    _L("steps.expect_sure", 0.8, AGENTS, "ratio", "How sure the decision model must be that a step's expected words are on screen in meaning, when they are not there word for word."),
    _L("jev.exec_sure", 0.8, AGENTS, "ratio", "How sure the decision model must be of the action a step in words asks for before it is done ([driver] jev)."),
    _L("jev.exec_options", 40, AGENTS, "count", "Actions the decision model chooses among for one step in words; the controls nearest the step's words first."),
    _L("jev.co_max", 10, AGENTS, "count", "Plan steps in a row the decision model may do before the main model is asked again ([driver] jev = \"co\")."),
    _L("milestones.min_share", 5, AGENTS, "count", "Steps a milestone always gets."),
    # ---- Review
    _L("review", 0, REVIEW, "switch", "Write an acceptance list and review the result before finishing."),
    _L("review.steps", 5, REVIEW, "count", "Replies the reviewer gets; the last only for the verdict."),
    _L("review.fork_steps", 3, REVIEW, "count", "Replies a forked reviewer gets."),
    _L("review.result_chars", 6000, REVIEW, "chars", "Characters of one tool result as the reviewer reads it."),
    _L("review.answer_chars", 3000, REVIEW, "chars", "Characters of the run's answer the reviewer reads."),
    _L("review.files_listed", 30, REVIEW, "count", "Changed files listed for the reviewer."),
    _L("review.scan_entries", 5000, REVIEW, "count", "Entries of the working folder looked at for changed files."),
    _L("review.check_timeout", 60, REVIEW, "seconds", "How long one run_check command of the reviewer may take."),
    _L("review.inline_files", 4, REVIEW, "count", "Small written files shown in the reviewer's briefing."),
    _L("review.inline_chars", 3000, REVIEW, "chars", "Characters of each of those files."),
    _L("review.quick_files", 6, REVIEW, "count", "Files the quick check reads."),
    _L("review.quick_chars", 2500, REVIEW, "chars", "Characters of each file the quick check reads."),
    _L("review.jev_met", 0.9, REVIEW, "ratio", "Confidence the quick check needs to call a line met.", floor=0.9, ceiling=1.0,
       note="It may only be raised (stricter)."),
    _L("verify.surface_chars", 4000, REVIEW, "chars", "Characters of the screen the finish check reads."),
    _L("verify.question_chars", 6000, REVIEW, "chars", "Characters of the whole finish-check question."),
    _L("verify.files", 2, REVIEW, "count", "Files the finish check reads."),
    _L("verify.result_chars", 500, REVIEW, "chars", "Characters of one tool result the finish check reads."),
    _L("verify.results", 4, REVIEW, "count", "Tool results the finish check reads."),
    _L("verify.snippet", 80, REVIEW, "chars", "Characters either side of a value found in a result."),
    _L("verify.jev_no", 0.2, REVIEW, "ratio", "A yes-probability under this is a confident no from the finish check.",
       floor=0.2, ceiling=1.0, note="It may only be raised (stricter)."),
    _L("acceptance.max_lines", 10, REVIEW, "count", "Lines in a run's acceptance list."),
    _L("acceptance.line_chars", 300, REVIEW, "chars", "Characters of one acceptance line."),
    # ---- Schedule
    _L("schedule.max_chain", 24, SCHEDULE, "count", "Runs that schedule the next one in a row; the next is refused.", floor=1),
    _L("updates.every", 3 * 3600, SCHEDULE, "seconds", "Time between checks for a new cuse version."),
    _L("updates.timeout", 10, SCHEDULE, "seconds", "How long one update check may take."),
    # ---- Phone, Telegram and the pane
    _L("remote.body_cap", 32 * KiB, PHONE, "bytes", "Largest request the phone listener reads.", floor=4 * KiB,
       ceiling=1 * MiB, zero_max=True, note=OUTSIDE),
    _L("remote.pair_cap", 2 * KiB, PHONE, "bytes", "Largest pairing request the phone listener reads.", floor=1 * KiB,
       ceiling=16 * KiB, zero_max=True, note=OUTSIDE),
    _L("remote.connections", 8, PHONE, "count", "Phone connections handled at once; more are closed.", floor=1,
       ceiling=64, zero_max=True, note=OUTSIDE),
    _L("remote.seen_cap", 20_000, PHONE, "count", "Message nonces remembered against replays.", floor=1000,
       ceiling=200_000, zero_max=True, note=OUTSIDE),
    _L("remote.wait_seconds", 25.0, PHONE, "seconds", "How long the phone's long poll waits for news."),
    _L("remote.check_every", 0.5, PHONE, "seconds", "How often that long poll looks."),
    _L("remote.skew_ms", 120_000, PHONE, "ms", "A sealed message older or newer than this is dropped.", floor=1000,
       ceiling=120_000, note="A replay window: it may only be narrowed."),
    _L("remote.text_chars", 10_000, PHONE, "chars", "Characters of a note or an answer from the phone."),
    _L("remote.string_chars", 20_000, PHONE, "chars", "Characters of one string in an event, as the phone gets it."),
    _L("devices.pair_seconds", 120.0, PHONE, "seconds", "How long a pairing code lasts."),
    _L("devices.confirm_seconds", 120.0, PHONE, "seconds", "How long a pairing waits for its confirmation at the PC."),
    _L("devices.lock_first", 60.0, PHONE, "seconds", "First lock-out of a phone after failed unseals; it doubles each time."),
    _L("devices.lock_max", 3600.0, PHONE, "seconds", "Longest lock-out of a phone."),
    _L("devices.seen_every", 60.0, PHONE, "seconds", "A phone's last-seen time is written at most this often."),
    _L("telegram.message_chars", 4000, PHONE, "chars", "Characters of one Telegram message; longer ones are split.",
       floor=100, ceiling=4096, note="Telegram's own limit is 4096."),
    _L("telegram.answer_chars", 0, PHONE, "chars", "Characters of a run's answer sent to Telegram (0: all of it, in parts).", off=True),
    _L("telegram.button_chars", 190, PHONE, "chars", "Characters of the note shown after a button press.", floor=1,
       ceiling=200, note="Telegram's own limit is 200."),
    _L("telegram.poll_seconds", 25.0, PHONE, "seconds", "Telegram's long poll for new messages."),
    _L("telegram.send_seconds", 20.0, PHONE, "seconds", "How long sending one Telegram message may take."),
    _L("telegram.keep", 500, PHONE, "count", "Sent messages remembered, so replies find their run."),
    _L("telegram.option_buttons", 8, PHONE, "count", "Choices shown as buttons on a question."),
    _L("pane.fps", 8, PHONE, "count", "Frames per second the browser pane shows."),
    _L("pane.max_side", 1280, PHONE, "px", "Longest side of a browser pane frame."),
    _L("pane.quality", 60, PHONE, "percent", "JPEG quality of a browser pane frame.", floor=1, ceiling=100),
    _L("pane.wheel_cap", 2000, PHONE, "px", "Most one wheel turn in the pane scrolls."),
    _L("pane.idle_seconds", 600, PHONE, "seconds", "The pane's own browser (no run going) closes after this long unwatched.",
       floor=30, ceiling=86400),
    # ---- App server
    _L("server.body_cap", 1 * MiB, SERVER, "bytes", "Largest request the app's server reads.", floor=64 * KiB,
       ceiling=64 * MiB, zero_max=True, note=OUTSIDE + " Takes effect at once."),
    _L("server.file_cap", 200 * KiB, SERVER, "bytes", "Bytes of a text file the app shows.", off=True,
       note="Takes effect at once."),
    _L("server.image_cap", 5 * MiB, SERVER, "bytes", "Largest picture the app shows.", off=True, note="Takes effect at once."),
    _L("server.doc_cap", 50 * MiB, SERVER, "bytes", "Largest PDF the app shows.", off=True, note="Takes effect at once."),
    _L("server.attachment_bytes", 0, SERVER, "bytes", "Largest file attached in the composer.", off=True,
       note="Takes effect at once."),
    _L("server.keepalive", 15.0, SERVER, "seconds", "How often the event stream says it is alive."),
    _L("server.runs_at_once", 3, SERVER, "count", "Tasks the app runs at once; more wait.", note="Takes effect at once."),
    _L("keys.max_body_mb", 32, SERVER, "count", "Largest request body (MB) the key service sends for a run. Written into the key service at install (`cuse keys install`); takes effect on reinstall.",
       floor=1, ceiling=256),
    _L("keys.timeout_seconds", 600, SERVER, "seconds", "Longest the key service waits for one provider call. Written into the key service at install (`cuse keys install`); takes effect on reinstall.",
       floor=5, ceiling=3600),
    _L("keys.max_streams", 16, SERVER, "count", "Streams the key service carries at once. Written into the key service at install (`cuse keys install`); takes effect on reinstall.",
       floor=1, ceiling=64),
    _L("keys.idle_frame_seconds", 120, SERVER, "seconds", "Silence on a stream before the key service drops it. Written into the key service at install (`cuse keys install`); takes effect on reinstall.",
       floor=5, ceiling=600),
    # ---- Safety counters
    _L("devices.max_unseal_fails", 5, SAFETY, "count", "Failed unseals before a phone is locked out for a while.",
       floor=1, note=GUESSES),
    _L("devices.confirm_tries", 3, SAFETY, "count", "Wrong fingerprint letters at the PC before a pairing is cancelled.",
       floor=1, note=GUESSES),
    _L("devices.max_proof_fails", 5, SAFETY, "count", "Wrong phone passwords before risky answers from it are off.",
       floor=1, note=GUESSES),
    _L("devices.max_pair_fails", 5, SAFETY, "count", "Wrong pairing claims before every pending code is cancelled.",
       floor=1, note=GUESSES),
    _L("devices.min_password", 8, SAFETY, "chars", "Shortest phone password.", floor=8, note="Never below 8."),
    _L("devices.phone_iterations", 600_000, SAFETY, "count", "Key-stretching rounds of the phone's password.",
       floor=600_000, note="May be raised, never lowered below 600,000."),
    _L("devices.pbkdf2_iterations", 600_000, SAFETY, "count", "Key-stretching rounds of the PC's password check.",
       floor=600_000, note="May be raised, never lowered below 600,000."),
    _L("gate.goal_sure", 0.7, SAFETY, "ratio", "Confidence the checker needs to let a goal's words allow an asked kind.",
       floor=0.7, ceiling=1.0, note=STRICTER_UP),
    _L("gate.raise_at", 0.5, SAFETY, "ratio", "Confidence at which the checker's yes raises an action to ask.",
       floor=0.0, ceiling=0.5, note=STRICTER_DOWN),
    _L("gate.script_chars", 200_000, SAFETY, "chars", "Characters of a script the permission check reads to judge it.", off=True,
       floor=200_000, note=STRICTER_UP + " 0 reads all of it."),
    _L("gate.pure_read_chars", 4000, SAFETY, "chars", "A longer command is never judged read-only.", floor=0,
       ceiling=4000, note=STRICTER_DOWN),
    _L("gate.near_words", 12, SAFETY, "count", "Words next to a screen target the permission check reads.", floor=12,
       note=STRICTER_UP),
    _L("gate.typed_chars", 2000, SAFETY, "chars", "Characters typed into an admin window judged together.", off=True,
       floor=2000, note=STRICTER_UP + " 0 keeps all of it."),
    _L("gate.provenance_tokens", 50_000, SAFETY, "tokens", "Tokens of outside text remembered per source to trace secrets.",
       off=True, floor=50_000, note=STRICTER_UP + " 0 keeps all of it."),
    _L("gate.outside_chars", 1_000_000, SAFETY, "chars", "Characters of page text kept to tell a file a page named.",
       off=True, floor=1_000_000, note=STRICTER_UP + " 0 keeps all of it."),
    _L("gate.copied_files", 2000, SAFETY, "count", "Files of a packed folder judged when its archive is given to a page.",
       off=True, floor=2000, note=STRICTER_UP + " 0 judges all of them."),
    _L("gate.provenance_min", 8, SAFETY, "chars", "Shorter pieces of outside text are not traced.", floor=1, ceiling=8,
       note=STRICTER_DOWN),
    _L("gate.scan_entries", 300_000, SAFETY, "count", "Entries of the working folder checked for credential files before run_code.",
       off=True, floor=300_000, note=STRICTER_UP + " 0 checks all of them."),
]

CATALOG: dict[str, Limit] = {}
for _e in _ENTRIES:
    assert _e.key not in CATALOG, _e.key
    assert _e.group in GROUPS and _e.unit in UNITS, _e.key
    CATALOG[_e.key] = _e
del _e

def flatten(table: dict, prefix: str = "") -> dict:
    """A [limits] table with its dotted keys as one key each: `files.read_lines = 5` typed by hand
    (a TOML sub-table) and `"files.read_lines" = 5` (as Settings writes it) read the same."""
    out = {}
    for k, v in (table or {}).items():
        name = f"{prefix}{k}"
        if isinstance(v, dict):
            out.update(flatten(v, name + "."))
        else:
            out[name] = v
    return out


# ---------------------------------------------------------------- the process-wide config

_current = None


def set_current(config) -> None:
    """The config deep modules read when they have none at hand (loop.run and the app set it)."""
    global _current
    _current = config


def current():
    return _current


# ---------------------------------------------------------------- reading

def get_default(key: str):
    """The catalogue default, settings ignored. None for an off entry whose default is 0."""
    return _apply(CATALOG[key], CATALOG[key].default)


def raw(config, key: str):
    """The setting as written (or the default), unclamped; for the settings page."""
    lim = CATALOG[key]
    table = getattr(config, "limits", None) if config is not None else None
    if isinstance(table, dict) and key in table:
        return table[key]
    return lim.default


def get(config, key: str):
    """The limit `key` for `config` (None: the current config, else the default).

    The written value, coerced to the entry's type, kept within floor and ceiling; a value of the
    wrong type gives the default. An `off` entry at 0 gives None ("no limit"); a `zero_max` entry
    at 0 gives its ceiling."""
    lim = CATALOG[key]
    if config is None:
        config = _current
    value = raw(config, key)
    return _apply(lim, _coerce(lim, value))


def value(config, key: str):
    """As `get`, but an off entry at 0 gives 0 rather than None (Config.limit's old contract)."""
    got = get(config, key)
    return 0 if got is None else got


def _coerce(lim: Limit, v):
    if lim.kind is str:
        v = str(v).lower() if isinstance(v, str) else lim.default
        return v if not lim.choices or v in lim.choices else lim.default
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return lim.default
    if v < 0:
        return lim.default
    return float(v) if lim.kind is float else int(v)


def _apply(lim: Limit, v):
    if lim.kind is str:
        return v
    if v == 0:
        if lim.off:
            return None
        if lim.zero_max and lim.ceiling is not None:
            return lim.kind(lim.ceiling)
    if lim.floor is not None and v < lim.floor:
        v = lim.floor
    if lim.ceiling is not None and v > lim.ceiling:
        v = lim.ceiling
    return lim.kind(v)


# ---------------------------------------------------------------- checking a value to save

def check(key: str, v):
    """The value to write for `key`, or ValueError in plain words."""
    lim = CATALOG.get(key)
    if lim is None:
        raise ValueError(f"limits.{key} is not a limit cuse knows")
    if lim.kind is str:
        if not isinstance(v, str) or (lim.choices and v.lower() not in lim.choices):
            raise ValueError(f"limits.{key} must be one of {', '.join(lim.choices)}")
        return v.lower()
    if lim.kind is int:
        if isinstance(v, float) and v.is_integer():
            v = int(v)
        if isinstance(v, bool) or not isinstance(v, int):
            raise ValueError(f"limits.{key} must be a whole number")
    elif isinstance(v, bool) or not isinstance(v, (int, float)):
        raise ValueError(f"limits.{key} must be a number")
    else:
        v = float(v)
    if v < 0:
        raise ValueError(f"limits.{key} cannot be below 0")
    if v == 0 and (lim.off or lim.zero_max):
        return v
    if lim.floor is not None and v < lim.floor:
        raise ValueError(f"limits.{key} cannot be below {_num(lim.floor)}" + (f" ({lim.note})" if lim.note else ""))
    if lim.floor is None and v == 0 and lim.unit != "switch":
        raise ValueError(f"limits.{key} must be above 0")
    if lim.ceiling is not None and v > lim.ceiling:
        raise ValueError(f"limits.{key} cannot be above {_num(lim.ceiling)}" + (f" ({lim.note})" if lim.note else ""))
    return v


def _num(x) -> str:
    return f"{int(x):,}" if float(x).is_integer() else str(x)


def problems(table: dict) -> list[str]:
    """One sentence per bad entry of a [limits] table (unknown keys included)."""
    out = []
    for key, v in (table or {}).items():
        try:
            check(key, v)
        except ValueError as e:
            out.append(str(e))
    return out


def catalog_json(config=None) -> dict:
    """The catalogue with the current values, for GET /api/limits."""
    items = []
    for lim in CATALOG.values():
        d = lim.as_dict()
        d["value"] = raw(config, lim.key) if config is not None else lim.default
        d["set"] = d["value"] != lim.default        # written in cuse.toml with another value
        d["effective"] = get(config, lim.key) if config is not None else get_default(lim.key)
        items.append(d)
    return {"groups": list(GROUPS), "limits": items}
