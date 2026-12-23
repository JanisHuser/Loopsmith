"""Tool-calling agent loop tuned for slow, small local models.

Two modes:
  task  – autonomous; runs until a terminal tool (finish / submit_verdict) is called.
  chat  – conversational; runs tools until the model answers in plain text or puts questions to the user (ask_user),
          then hands back to the user.
"""
import json
import re
import time
import uuid
from contextlib import ExitStack
from dataclasses import dataclass, field

from ..core import config, llm, store, swap, usage, workers
from ..project import ticket_failures
from ..workspace import leases
from .tools import ToolBox

NUDGE = ("You did not call a tool. Continue working by calling a tool. "
         "When the task is fully done and verified, call `{term}`.")
# An 8B called its skill (`design-stubs`) as a tool. Ollama drops a call of a tool that was not offered, so the reply
# arrived empty, four times, and the run ended without a word of why.
EMPTY = ("Your last reply was empty: it called a tool you do not have, or nothing at all. A skill is the text you work "
         "by, not a tool. Your tools are: {tools}. Call one of them now.")
CUT_OFF = ("Your last reply was cut off at the output limit before it called a tool: it was too long. Do not send it "
           "again. Call one tool now, with a short reply. A long file does not fit in one reply: create it with "
           "write_file holding its first part, then add the rest with edit_file, one part per step.")
MALFORMED = ("Your last reply contained a tool call the server could not parse: it was malformed, or it was cut off "
             "at the output limit. Call the tool again: write every parameter exactly once and close each one; list "
             "values are plain text, one item per line. A long file does not fit in one reply: create it with "
             "write_file holding its first part, then add the rest with edit_file, one part per step.")
INVALID_ARGS = ("error: the arguments of this {name} call were not valid JSON, so nothing was run: they were "
                "malformed, or cut off at the output limit because the call was too long. Do not send the same "
                "call again. {how}")
INVALID_HOW = {
    "edit_file": "`old` needs only the few lines you change, never the whole file: make several small edits, one per "
                 "step.",
    "write_file": "Write the first part of the file with write_file, then add the rest with edit_file, one part per "
                  "step.",
    "replace_lines": "Replace fewer lines in one call: one function or one block.",
}
# How the servers reject a reply whose tool call they cannot parse (HTTP 500): Ollama's and llama.cpp's wording.
MALFORMED_ERRORS = ("XML syntax error", "Failed to parse tool call")
MALFORMED_RETRIES = 2
WRAP_UP = ("{left} tool steps left before your step limit. Start nothing new: make what you changed work, then call "
           "`{term}` and say what is done and what is still open.")
LAST_CALL = ("Step limit reached. Call `{term}` now: report what is done, what you verified and what is still open. "
             "The next run continues from your report and your changes.")
CHECKPOINT = ("CHECKPOINT ({why}). Do not call a tool now. Reply in plain text, short and concrete, under these "
              "headings:\n"
              "Goal: what this task is about, in one line.\n"
              "Changes made: one line per file you changed and what you changed.\n"
              "Verified: what you ran (tests, checks, the app) and the result.\n"
              "Key facts: what you learned that you would otherwise read again (paths, functions, line ranges, "
              "commands, errors, decisions).\n"
              "Next steps: numbered, what is still open and how you will do it.")
ROUND_END = "the step limit of round {n} of {rounds} is reached: this summary replaces the conversation so far"
NEXT_ROUND = ("Round {n} of {rounds}: you have {limit} more tool steps. Go on with the next steps of your checkpoint; "
              "when the task is done and verified, call `{term}`.")
CONTEXT_FULL = "your context is 90% full: this summary replaces the conversation so far"
STEPS_LEFT = "{left} tool steps left: this summary is handed to whoever continues the work"
COMPACTED = ("Your conversation was compacted to save context. Your own checkpoint of the work so far:\n\n"
             "{summary}\n\nContinue from it with the next step. Read a file again only when you need its exact "
             "lines.")


@dataclass(frozen=True)
class Texts:
    """What a run is told when its steps or its context run out."""
    checkpoint: str = CHECKPOINT
    compacted: str = COMPACTED
    wrap_up: str = WRAP_UP
    last_call: str = LAST_CALL


WORK = Texts()
# A judge changes nothing and nobody continues its run: with the worker's texts above it took the ticket for its own
# work, started over after every compaction and ended without a verdict.
VERDICT = Texts(
    checkpoint=("CHECKPOINT ({why}). Do not call a tool now. Reply in plain text, short and concrete, under these "
                "headings:\n"
                "Question: what you have to decide, in one line.\n"
                "Checked: what you read and ran, and what it showed (files, lines, results).\n"
                "Speaks for it: the evidence that it is right.\n"
                "Speaks against it: the evidence that it is not, or \"nothing found\".\n"
                "Still to check: only what could change your decision, or \"nothing\"."),
    compacted=("Your conversation was compacted to save context. Your own notes so far:\n\n{summary}\n\nDo not start "
               "over: you have read the task and its thread, and nothing has changed since. You judge, you fix "
               "nothing. Check only what is still open in your notes, then give your decision. Your context will not "
               "be compacted again: when it is full, you decide on what you know."),
    wrap_up=("{left} tool steps left before your step limit. Look at nothing new: decide on what you know and call "
             "`{term}`."),
    last_call=("You have no steps left. Decide now on what you have seen and call `{term}`, the only tool you have. "
               "What you could not check, say in the evidence; it is no reason to reject work whose checks pass."))
VERDICT_CALLS = 3  # how often a judge is asked for its verdict at the end
COMPACT_AT = 0.9  # share of the context budget (llm.context_budget) at which a task summarises and drops its history
MIN_FREED = 0.25  # ... only when that frees at least this share of it (else it would compact at every step)
REPEATABLE = {"read_file", "list_files", "search", "run_tests", "run_quality", "run_checks", "read_task",
              "read_comments", "use_skill"}
SAME = "[same output as your earlier {name} call above: nothing changed]"
# A small model without thinking repeats a call word for word (TKT-38's worker sent one refused split_ticket nine times,
# TKT-21's listed one directory twenty times): the answer that did not help is not sent a third time unchanged.
STUCK_AT = 3
LAST_CALL_KEY = "\x00last"  # in a run's `seen`: the latest call and how often it came in a row
STUCK = ("\n\nYOU ARE REPEATING YOURSELF: this is the same {name} call for the {n}. time, word for word, with the "
         "same answer each time. Sending it again changes nothing. Take a different step now: do what the answer "
         "says, or start the work itself (write_file or edit_file on the task's files, then run_tests). An edit "
         "whose `old` is not found: copy one whole line from your latest read_file of that file as `old`, without "
         "its line number, and put that line plus what you add into `new`.")
SAME_FAILURE = ("\n\nTHE SAME FAILURE AS BEFORE ({n}. time in this run, nothing about it changed): what you changed "
                "since did not touch its cause, so do not make that change again. Look at the lines above that start "
                "with `E`: they give the error and the file and line it is in. A SyntaxError, ImportError or "
                "NameError is in the file it names (often the test file itself): read that line with read_file and "
                "correct it with replace_lines(path, start_line, end_line, new).")
# No progress ends a worker's run as a failure: two refused finishes in a row with the
# same failure keys, or IDLE_STEPS tool steps without a file change, a new test result or a new read.
NO_PROGRESS_ROLES = ("builder", "leaf")
IDLE_STEPS = 15
RESULT_TOOLS = ("run_tests", "run_checks", "run_command")
# Reading what the run has not seen yet is progress too, up to this many outputs: TKT-15's last rung oriented itself
# by reading twelve files it had not opened and was ended as idle after 26 seconds. Re-reads never count.
READ_TOOLS = ("read_file", "list_files", "search")
NEW_READS = 20
# What differs between two runs of the same tests without saying anything new: durations and clock times (TKT-11's
# worker ran the same failing test 35 times; "in 0.11s" / "in 0.12s" made each look like a new result), and where
# an object lies in memory (TKT-59's worker: 20 runs of one failing test, 19 "new" results, each with another
# "<UnitConverter object at 0x73674f4e4860>")
_TIMING = re.compile(r"\b\d+(?:\.\d+)?\s?(?:ms|s|sec|secs|seconds)\b|\(\d+:\d\d:\d\d\)|\b\d\d:\d\d:\d\d(?:\.\d+)?\b"
                     r"|(?<=\b0x)[0-9a-fA-F]{6,}\b|(?<=\bid=')\d+(?=')")  # a Mock's repr: <Mock name='m' id='139…'>
_TESTS_FAILED = re.compile(r"^(?:FAILED|ERROR) \S|\b\d+ (?:failed|errors?)\b|^not ok \d|^# fail [1-9]", re.MULTILINE)


@dataclass
class Progress:
    """Whether a worker's run still gets anywhere, told after every tool call (after())."""
    changes: int = 0  # the toolbox's count of file changes seen last
    refusals: int = 0  # ... and of refused finishes
    refused_keys: list[str] = field(default_factory=list)  # what the last refused finish was about
    idle: int = 0  # tool steps since the last file change or new test result
    results: set[int] = field(default_factory=set)  # the RESULT_TOOLS outputs seen (hashes, without timings)
    last: str = ""  # the latest test result, said when the run ends
    read: set[int] = field(default_factory=set)  # the READ_TOOLS outputs seen (hashes), at most NEW_READS
    failed: dict[int, int] = field(default_factory=dict)  # each failing test result seen, and how often

    def after(self, name: str, out: str, tools: ToolBox) -> str:
        """Why the run makes no progress after this call, "" while it does."""
        refusals = int(getattr(tools, "refusals", 0) or 0)
        if name == "finish" and refusals > self.refusals:
            refused = str(getattr(tools, "refused", "") or out)
            keys = ticket_failures.failure_keys(refused)
            if keys and keys == self.refused_keys:
                return (f"finish was refused twice in a row for the same reason ({', '.join(keys)}). Last "
                        f"refusal:\n{refused[-3000:]}")
            self.refused_keys = keys
        self.refusals = refusals
        changes = int(getattr(tools, "changes", 0) or 0)
        moved, self.changes = changes > self.changes, changes
        fresh = False
        if name in RESULT_TOOLS:  # new: not seen in this run before (a result it flips back to is not)
            before = len(self.results)
            self.results.add(hash((name, _TIMING.sub("", out))))
            fresh = len(self.results) > before
            self.last = f"{name}: {out[-1500:]}"
        learned = name in READ_TOOLS and self._new_read(out)
        self.idle = 0 if moved or fresh or learned else self.idle + 1
        if self.idle < IDLE_STEPS:
            return ""
        return (f"{IDLE_STEPS} tool steps without a file change, a new test result or anything new read."
                + (f" Latest test result:\n{self.last}" if self.last else " No tests were run."))

    def forgot(self) -> None:
        """The run's history was replaced by its checkpoint: what it read is gone from its context, so reading it
        again is finding out, not idling. Of the recipe manager's 73 runs ended as idle, 25 ended within 20 tool
        steps of a checkpoint; TKT-137's run was ended 80 seconds after its compaction, on the 15 reads and one
        test run it needed to see the code again. Test results stay seen: the same result twice says nothing new."""
        self.read.clear()
        self.idle = 0

    def same_result(self, name: str, out: str) -> str:
        """What a failing test result is given besides when the run has seen exactly this result before: of 335
        test runs of the recipe manager's 8B worker's runs 206 returned a result the run already had, mostly right
        after an edit that could not have changed it. "" for a new result or one that passed."""
        if name == "run_command":  # a test run by hand (the acceptance check is run that way)
            if out.startswith("exit code: 0") or not _TESTS_FAILED.search(out):
                return ""
        elif name not in ("run_tests", "run_checks") or "FAIL" not in out[:400]:
            return ""
        key = hash((name, _TIMING.sub("", out)))
        n = self.failed.get(key, 0) + 1
        self.failed[key] = n
        return SAME_FAILURE.format(n=n) if n > 1 else ""

    def _new_read(self, out: str) -> bool:
        """Whether this read showed something the run had not seen (not an error, not a re-read), while fewer than
        NEW_READS did."""
        if len(self.read) >= NEW_READS or out.startswith(("error", "already in your context", "[same output")):
            return False
        before = len(self.read)
        self.read.add(hash(out))
        return len(self.read) > before


def watches_progress(role: str, mode: str, terminal: str) -> bool:
    """The no-progress rule holds for workers' task runs (builder, leaf), not for judges or chats."""
    return mode == "task" and terminal == "finish" and (role or "").split(":")[0] in NO_PROGRESS_ROLES


def _malformed_tool_call(e: Exception) -> bool:
    """The server rejected the model's reply because it could not parse its tool call (malformed, or cut off at
    LLM_MAX_TOKENS in the middle of a long argument): the model is asked again instead of the run failing."""
    return isinstance(e, llm.LLMError) and any(m in str(e) for m in MALFORMED_ERRORS)


def _estimate_tokens(messages) -> int:
    return sum(len(json.dumps(m)) for m in messages) // 3


def _budget(budget: int | None) -> int:
    return int(config.CONTEXT_BUDGET) if budget is None else budget


def _compact(messages, budget: int | None = None):
    """Hard limit for every agent: elide old tool outputs when the conversation outgrows the context budget."""
    budget = _budget(budget)
    if _estimate_tokens(messages) < budget:
        return
    for m in messages[2:-8]:
        if m["role"] == "tool" and not m["content"].startswith("[elided"):
            m["content"] = "[elided to save context; re-run the tool if you need it again]"
            if _estimate_tokens(messages) < budget * 0.7:
                return


COMPACTED_MARK = COMPACTED.split(".")[0]


def _compacted(summary: str, tools: ToolBox, texts: Texts = WORK) -> dict:
    """The message that replaces the history: the agent's checkpoint, and the skills it loaded on the way."""
    skills = tools.loaded_text()
    return {"role": "user", "content": texts.compacted.format(summary=summary) + (f"\n\n{skills}" if skills else "")}


def _head(messages) -> int:
    """How many leading messages are the task itself (system prompt and task), kept by a compaction. An earlier
    compaction's checkpoint is not part of it: the next compaction replaces it (they would pile up otherwise)."""
    return next((i for i, m in enumerate(messages) if m["role"] not in ("system", "user")
                 or str(m.get("content") or "").startswith(COMPACTED_MARK)), len(messages))


def _checkpoint(pid: str, role: str, tag: dict, messages: list[dict], tools: ToolBox, model, meter: dict,
                why: str, texts: Texts = WORK) -> str:
    """Ask the agent for its checkpoint in plain text; '' when it gave none. Its tools stay offered, so the prompt
    prefix (and the server's prompt cache) stays the same, but a tool call in the reply is not run. The prompt and
    the reply stay in the conversation."""
    messages.append({"role": "user", "content": texts.checkpoint.format(why=why)})
    reply = _chat(pid, role, tag, messages, tools, model, meter)
    text = (reply.get("content") or "").strip()
    messages.append({"role": "assistant", "content": text or "(no checkpoint)"})
    if text:
        store.emit(pid, "checkpoint", text, role=role, **tag)
    return text


def _compact_with_summary(pid: str, role: str, tag: dict, messages: list[dict], tools: ToolBox, model,
                          meter: dict, budget: int | None = None, texts: Texts = WORK) -> str:
    """Once a task's conversation reaches COMPACT_AT of the context budget, the agent writes its checkpoint and the
    history after the task is replaced by it. Returns the checkpoint ('' when nothing was compacted)."""
    head, budget = _head(messages), _budget(budget)
    if _estimate_tokens(messages) < budget * COMPACT_AT or len(messages) - head < 2:
        return ""
    if _estimate_tokens(messages[head:]) < budget * MIN_FREED:
        return ""  # the task itself fills the context: a checkpoint frees too little (_compact elides outputs)
    summary = _checkpoint(pid, role, tag, messages, tools, model, meter, CONTEXT_FULL, texts)
    if not summary:
        del messages[-2:]  # no summary: _compact elides old outputs instead
        return ""
    messages[head:] = [_compacted(summary, tools, texts)]
    store.emit(pid, "info", "context compacted to the agent's checkpoint", role=role, **tag)
    return summary


BULKY_ARGS = ("content", "new", "old")  # write_file / edit_file payloads


FILE_WRITES = ("write_file", "edit_file", "replace_lines")


def _calls_by_id(messages) -> dict[str, tuple[str, dict]]:
    out = {}
    for m in messages:
        for c in m.get("tool_calls") or []:
            if c.get("id"):
                out[c["id"]] = (c["function"]["name"], _parse_args(c["function"].get("arguments")))
    return out


def _norm(path) -> str:
    p = str(path or "").strip().replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    return p


def _current_reads(messages) -> set[int]:
    """Indexes of the tool messages that hold the latest read of a file (per line range) which the agent has not
    written or edited since: what it would otherwise read again."""
    calls = _calls_by_id(messages)
    latest: dict[tuple, int] = {}
    for i, m in enumerate(messages):
        if m["role"] != "tool" or m["content"].startswith("["):
            continue
        name, args = calls.get(m.get("tool_call_id", ""), ("", {}))
        path = _norm(args.get("path"))
        if name == "use_skill":  # instructions, not output: they stay
            latest[(name, args.get("name"), None)] = i
        elif name == "read_file" and not m["content"].startswith("error"):
            latest[(path, args.get("start_line"), args.get("end_line"))] = i
        elif name in FILE_WRITES and not m["content"].startswith("error"):
            for key in [k for k in latest if k[0] == path]:
                del latest[key]
    return set(latest.values())


def context_split(messages) -> dict[str, int]:
    """How the prompt splits (estimated tokens): task and instructions, the agent's own replies and tool arguments,
    and each tool's outputs (app/core/usage.py)."""
    calls = _calls_by_id(messages)
    out: dict[str, int] = {}
    for m in messages:
        if m["role"] == "tool":
            key = calls.get(m.get("tool_call_id", ""), ("tool", {}))[0]
        elif m["role"] == "assistant":
            key = usage.REPLIES
        else:
            key = usage.INSTRUCTIONS
        out[key] = out.get(key, 0) + len(json.dumps(m)) // 3
    return out


def _elide_output(m: dict) -> None:
    first = m["content"].splitlines()[0][:160] if m["content"] else ""
    m["content"] = f"[earlier output, {len(m['content'])} chars, elided to save tokens; re-run if needed] {first}"


def _elide_payloads(m: dict) -> None:
    for c in m.get("tool_calls") or []:
        try:
            args = json.loads(c["function"].get("arguments") or "{}")
        except (json.JSONDecodeError, TypeError):
            continue
        changed = False
        for k in BULKY_ARGS:
            v = args.get(k)
            if isinstance(v, str) and len(v) > 300:
                args[k] = f"[{len(v.splitlines())} lines elided]"
                changed = True
        if changed:
            c["function"]["arguments"] = json.dumps(args)


def _lean(messages, keep_tail: int = 6, budget: int | None = None):
    """Token saver for the BUILDER only (never test-writers or reviewers).

    Every step re-sends the whole conversation, and old file contents dominate it: files the agent wrote (they sit
    in its own tool-call arguments), files it read, long command outputs. Once the history passes a soft threshold,
    shrink everything older than the last few messages to one-line summaries in ONE pass, except the latest read of
    each file the agent has not changed since (eliding those only made it read them again, and edit from memory).
    Those go too, oldest first, only while the history stays above the threshold. Doing it rarely and in bulk keeps
    the conversation prefix identical between passes, so the model server can reuse its prompt cache.
    """
    soft = int(_budget(budget) * 0.5)
    if _estimate_tokens(messages) < soft:
        return
    keep = _current_reads(messages)
    old = range(2, max(2, len(messages) - keep_tail))
    for i in old:
        m = messages[i]
        if m["role"] == "tool" and i not in keep and not m["content"].startswith("[") and len(m["content"]) > 400:
            _elide_output(m)
        elif m["role"] == "assistant":
            _elide_payloads(m)
    for i in sorted(keep):
        if _estimate_tokens(messages) < soft * 0.7:
            return
        if i in old and len(messages[i]["content"]) > 400:
            _elide_output(messages[i])


def _parse_args(raw) -> dict:
    if isinstance(raw, dict):
        return raw
    try:
        args = json.loads(raw or "{}")
    except json.JSONDecodeError:
        try:
            args = llm.extract_json(raw)
        except ValueError:
            args = None
    return args if isinstance(args, dict) else {"__invalid__": raw}


def _invalid_args(name: str) -> str:
    """What the agent is told when the arguments of its call could not be read: how to get there another way."""
    return INVALID_ARGS.format(name=name, how=INVALID_HOW.get(name, "Make the call shorter, or split it into several."))


def _repair_calls(messages: list[dict]) -> None:
    """Make the arguments of every tool call in the history a JSON object. llama.cpp parses them again on each
    request and answers HTTP 500 when one does not parse, so a single cut-off call would fail every later request of
    the conversation. Its tool result already tells the agent what went wrong."""
    for m in messages:
        for c in m.get("tool_calls") or []:
            raw = c["function"].get("arguments")
            try:
                valid = isinstance(json.loads(raw), dict)
            except (json.JSONDecodeError, TypeError):
                valid = False
            if not valid:
                args = _parse_args(raw)
                c["function"]["arguments"] = json.dumps({} if "__invalid__" in args else args)


def _chat(pid, role, tag, messages, tools: ToolBox, model, meter, only: str = "") -> dict:
    """One model call (only: offer just that tool). A reply with a malformed tool call is asked for again
    (MALFORMED_RETRIES times); the nudge is removed again afterwards so it never shows up in a stored chat."""
    schemas = [d for d in tools.schemas if d["function"]["name"] == only] if only else tools.schemas
    _repair_calls(messages)
    meter["context"] = context_split(messages)
    for attempt in range(MALFORMED_RETRIES + 1):
        try:
            reply = llm.chat(messages, tools=schemas, model=model, meter=meter)
        except llm.LLMError as e:
            if not _malformed_tool_call(e) or attempt == MALFORMED_RETRIES:
                raise
            store.emit(pid, "warn", f"malformed tool call, asking the model again ({attempt + 1}/{MALFORMED_RETRIES})",
                       role=role, **tag)
            messages.append({"role": "user", "content": MALFORMED})
            continue
        if attempt:
            messages[:] = [m for m in messages if m.get("content") != MALFORMED]
        return reply
    raise AssertionError("unreachable")


def loop(pid: str, role: str, messages: list[dict], tools: ToolBox, *, mode: str = "task",
         model: str | None = None, max_steps: int | None = None, should_stop=lambda: False,
         terminal: str = "finish", meter: dict | None = None, on_step=None, tag: dict | None = None,
         lean: bool = False, remind=None, last_call: bool = False, verdict: bool = False) -> dict:
    """Mutates `messages` in place. Returns {'ok', 'tool', 'result'} (and 'step_limit' when the run got there, and
    'checkpoint' when the agent wrote one).
    Checkpoints (tasks only): at COMPACT_AT of the context budget the agent summarises its work and the summary
    replaces its history. A task with last_call runs in rounds (AGENT_STEP_ROUNDS): at the end of each round but the
    last it writes its checkpoint, which replaces its history, and gets the step limit again; in the last round it
    writes its checkpoint (changes and next steps) at 90% of the limit and wraps up.
    remind(): called after every step; text it returns is put to the agent as a user message (e.g. a status update
    that is due). A task is told when its last steps begin (WRAP_UP); last_call: at the step limit it gets one more
    call that offers only the terminal tool, so the work so far is reported (and checked) instead of thrown away.
    verdict: the run is a judge's: it ends with its terminal tool whatever happens. Out of steps, out of context for the
    second time or no longer calling tools, it is offered only that tool (VERDICT_CALLS times).
    The run is a sandbox holder: its first command requests the sandbox of its workspace, which it keeps until the
    run ends (app/workspace/leases.py). It is placed on one model server for all its calls (core/workers.placed; the
    loop keeps it on the default server with workers.only_default())."""
    try:
        with ExitStack() as held:
            # The run stays on one model server (core/workers.py), placed before anything waits. On the one-model
            # server (core/swap.py) the whole run holds its model's turn, not each call; elsewhere it takes no turn.
            calls_as = (meter or {}).get("role") or role  # the role its calls carry (_loop's meter)
            spot = held.enter_context(workers.placed(calls_as, model or config.model_for(role), cancel=should_stop))
            turn = swap.take_turn(spot, meter) if spot else held.enter_context(
                swap.claim(role, model, meter, cancel=should_stop))
            held.enter_context(leases.acting_as(pid, role, should_stop))
            return _loop(pid, role, messages, tools, mode=mode, model=model if turn == (model or config.model_for(role))
                        else turn, max_steps=max_steps, should_stop=should_stop, terminal=terminal, meter=meter,
                        on_step=on_step, tag=tag, lean=lean, remind=remind, last_call=last_call, verdict=verdict)
    except swap.Cancelled:
        return {"ok": False, "tool": None, "result": "stopped while it waited for its model's turn"}


def wrap_up_at(limit: int) -> int:
    """How many steps before the limit a task writes its checkpoint and is told to wrap up: at 90% of the limit, at
    least 3 steps before it."""
    return max(3, limit // 10)


def _repeat(seen: dict, name: str, args: dict, out: str, message: dict) -> str:
    """The output to send back: a short pointer when a read-only call returns exactly what an earlier one did and
    that output is still in the conversation (not elided)."""
    if name not in REPEATABLE:
        return out
    key = f"{name}:{json.dumps(args, sort_keys=True, default=str)}"
    prev = seen.get(key)
    if prev is not None and prev["content"] == out and len(out) > 200:
        return SAME.format(name=name)
    seen[key] = message
    return out


def _stuck(seen: dict, name: str, args: dict, out: str) -> str:
    """What to add to a call's answer when the model sent the same call with the same answer STUCK_AT times in a
    row, or got the same error for the same call STUCK_AT times in this run (TKT-60's worker took turns between one
    refused edit and a re-read of the file, ten times); "" before that."""
    key = f"{name}:{json.dumps(args, sort_keys=True, default=str)}"
    last = seen.get(LAST_CALL_KEY) or {}
    n = last["n"] + 1 if last.get("key") == key and last.get("out") == out else 1
    errors = dict(last.get("errors") or {})
    if out.startswith("error"):
        errors[key] = (out, errors[key][1] + 1) if errors.get(key, ("", 0))[0] == out else (out, 1)
        n = max(n, errors[key][1])
    seen[LAST_CALL_KEY] = {"key": key, "out": out, "n": n, "errors": errors}
    return STUCK.format(name=name, n=n) if n >= STUCK_AT else ""


@dataclass
class _Run:
    """What one run carries across its rounds."""
    reports: bool  # it reports at its step limit (last_call): it writes checkpoints for the next run
    texts: Texts = WORK
    checkpoint: str = ""  # the agent's latest checkpoint
    compactions: int = 0
    nudges: int = 0
    seen: dict[str, dict] = field(default_factory=dict)  # read-only outputs already sent (_repeat)
    progress: Progress | None = None  # a worker's run: the no-progress rule

    def compacted(self, summary: str) -> None:
        self.checkpoint = summary
        self.compactions += 1
        self.forgot()

    def forgot(self) -> None:
        """The history is replaced by the checkpoint: the outputs a repeat pointed to are gone, and so is what the
        run had read."""
        self.seen.clear()
        if self.progress is not None:
            self.progress.forgot()

    def must_decide(self) -> bool:
        """A judge that filled its context twice would only read the same things again: its verdict now."""
        return self.texts is VERDICT and self.compactions > 1

    def silent(self, said: str) -> dict | None:
        """It stopped calling tools: the end of the run, but a judge is still asked for its verdict (None)."""
        if self.texts is VERDICT:
            return None
        return {"ok": False, "tool": None, "result": said or "agent stopped calling tools"}


def _loop(pid: str, role: str, messages: list[dict], tools: ToolBox, *, mode: str, model: str | None,
          max_steps: int | None, should_stop, terminal: str, meter: dict | None, on_step, tag: dict | None,
          lean: bool, remind, last_call: bool, verdict: bool) -> dict:
    tag = tag or {}
    meter = {"pid": pid, "role": role, **(meter or {})}
    limit = max_steps or config.MAX_AGENT_STEPS
    reports = last_call and mode == "task" and terminal in tools.names
    rounds = max(1, int(config.AGENT_STEP_ROUNDS)) if reports else 1
    state = _Run(reports, VERDICT if verdict else WORK,
                 progress=Progress() if watches_progress(role, mode, terminal) else None)
    for rnd in range(1, rounds + 1):
        done = _round(pid, role, messages, tools, mode=mode, model=model, limit=limit, should_stop=should_stop,
                      terminal=terminal, meter=meter, on_step=on_step, tag=tag, lean=lean, remind=remind,
                      final=rnd == rounds, state=state)
        if done is not None:
            return _with(state.checkpoint, done)
        if rnd < rounds and not should_stop():
            _next_round(pid, role, tag, messages, tools, model, meter, state, rnd, rounds, limit, terminal)
    for _ in range(VERDICT_CALLS if verdict else int(reports)):
        if should_stop():
            break
        final = _last_call(pid, role, tag, messages, tools, model, meter, terminal, state.texts)
        if final is not None:
            return _with(state.checkpoint, {**final, "step_limit": True})
    return _with(state.checkpoint, {"ok": False, "tool": None, "result": f"step limit ({limit * rounds}) reached",
                                       "step_limit": True})


def _next_round(pid: str, role: str, tag: dict, messages: list[dict], tools: ToolBox, model, meter: dict,
                state: _Run, rnd: int, rounds: int, limit: int, terminal: str) -> None:
    """A round's step limit is reached: the agent writes its checkpoint, its history is replaced by it, and it gets
    the step limit again. Without a checkpoint it goes on with its history as it is."""
    summary = _checkpoint(pid, role, tag, messages, tools, model, meter, ROUND_END.format(n=rnd, rounds=rounds))
    if summary:
        state.checkpoint = summary
        messages[_head(messages):] = [_compacted(summary, tools)]
        state.forgot()
    note = NEXT_ROUND.format(n=rnd + 1, rounds=rounds, limit=limit, term=terminal)
    messages.append({"role": "user", "content": note})
    store.emit(pid, "info", f"step limit of round {rnd}/{rounds} reached: "
                            f"{'compacted to its checkpoint, ' if summary else ''}{limit} more steps", role=role, **tag)


def _round(pid: str, role: str, messages: list[dict], tools: ToolBox, *, mode: str, model: str | None, limit: int,
           should_stop, terminal: str, meter: dict, on_step, tag: dict, lean: bool, remind, final: bool,
           state: _Run) -> dict | None:
    """Up to `limit` steps. The run's result once it ended (a terminal tool, a chat answer, a stop), None when the
    steps ran out. Only the final round is told to wrap up, at 90% of the limit; a run that reports at its step
    limit (last_call) writes its checkpoint there first."""
    budget = llm.context_budget(role)  # no more than the model servers keep
    for step in range(limit):
        if should_stop():
            return {"ok": False, "tool": None, "result": "stopped by user"}
        if final and mode == "task" and limit - step == wrap_up_at(limit) and terminal in tools.names:
            left = limit - step
            if state.reports:  # its next run continues from the checkpoint
                state.checkpoint = (_checkpoint(pid, role, tag, messages, tools, model, meter,
                                                   STEPS_LEFT.format(left=left)) or state.checkpoint)
            messages.append({"role": "user", "content": state.texts.wrap_up.format(left=left, term=terminal)})
        if lean:
            _lean(messages, budget=budget)
        if mode == "task" and (summary := _compact_with_summary(pid, role, tag, messages, tools, model, meter,
                                                                 budget, state.texts)):
            state.compacted(summary)
        _compact(messages, budget)
        if state.must_decide():
            return None
        reply = _chat(pid, role, tag, messages, tools, model, meter)
        cut = bool(reply.pop("cut_off", False))
        calls = reply.get("tool_calls") or []
        if reply["content"]:
            store.emit(pid, "agent", reply["content"], role=role, **tag)
        messages.append(reply)
        if on_step:
            on_step()
        if not calls:
            if mode == "chat":
                return {"ok": True, "tool": None, "result": reply["content"]}
            state.nudges += 1
            if state.nudges > 3:
                return state.silent(reply["content"])
            said = NUDGE.format(term=terminal) if reply["content"] else EMPTY.format(tools=", ".join(tools.names))
            messages.append({"role": "user", "content": CUT_OFF if cut else said})
            continue
        state.nudges = 0
        done = _run_calls(pid, role, tag, reply, calls, tools, messages, state.seen, on_step, meter, state.progress)
        if done is not None:  # task: finish / submit_verdict; chat: ask_user ends the turn
            return done
        note = remind() if remind else None
        if note:
            messages.append({"role": "user", "content": note})
    return None


def _with(checkpoint: str, res: dict) -> dict:
    """The run's result, with the agent's latest checkpoint when it wrote one (the next run continues from it)."""
    return {**res, "checkpoint": checkpoint} if checkpoint else res


def _run_calls(pid: str, role: str, tag: dict, reply: dict, calls: list[dict], tools: ToolBox, messages: list[dict],
               seen: dict, on_step, meter: dict, progress: Progress | None = None) -> dict | None:
    """Run the reply's tool calls in order; the result once a terminal tool succeeded, the toolbox ended the run, or
    the run makes no progress (progress), else None."""
    for call in calls:
        call.setdefault("id", uuid.uuid4().hex[:12])
        call.setdefault("type", "function")
        name = call["function"]["name"]
        args = _parse_args(call["function"].get("arguments"))
        if name == "finish" and not args.get("summary") and (reply["content"] or "").strip():
            # Some models write the report as text and call finish({}); take the text instead of looping forever.
            args = {k: v for k, v in args.items() if k != "__invalid__"} | {"summary": reply["content"].strip()}
        shown = {k: (v[:300] + "…" if isinstance(v, str) and len(v) > 300 else v) for k, v in args.items()}
        store.emit(pid, "tool", f"{name}({json.dumps(shown)})", role=role, tool=name, **tag)
        t0 = time.time()
        if "__invalid__" in args:
            out, done = _invalid_args(name), False
        else:
            out, done = tools.execute(name, args)
        ms = int((time.time() - t0) * 1000)
        store.emit(pid, "tool_result", out[:2000], role=role, tool=name, **tag)
        message = {"role": "tool", "tool_call_id": call["id"], "content": out}
        message["content"] = _repeat(seen, name, args, out, message) + _stuck(seen, name, args, out)
        if progress is not None:
            message["content"] += progress.same_result(name, out)
        messages.append(message)
        usage.record_tool(meter, tool=name, ms=ms, output=len(message["content"]) // 3, error=out.startswith("error"))
        if on_step:
            on_step()
        if done:
            return {"ok": True, "tool": name, "result": out}
        if getattr(tools, "ended", ""):  # the toolbox ended the run as failed (finish refused too often)
            return {"ok": False, "tool": name, "result": tools.ended}
        if progress is not None and (why := progress.after(name, out, tools)):
            store.emit(pid, "warn", f"no progress, the run ends: {why[:300]}", role=role, **tag)
            return {"ok": False, "tool": None, "result": f"no progress: {why}", "no_progress": True}
    return None


def _last_call(pid: str, role: str, tag: dict, messages: list[dict], tools: ToolBox, model: str | None,
               meter: dict, terminal: str, texts: Texts = WORK) -> dict | None:
    """The step limit is reached: one call offering only the terminal tool. Its result, or None when the model
    did not call it."""
    messages.append({"role": "user", "content": texts.last_call.format(term=terminal)})
    reply = _chat(pid, role, tag, messages, tools, model, meter, only=terminal)
    messages.append(reply)
    call = next((c for c in reply.get("tool_calls") or [] if c["function"]["name"] == terminal), None)
    if call is None:
        return None
    call.setdefault("id", uuid.uuid4().hex[:12])
    call.setdefault("type", "function")
    args = _parse_args(call["function"].get("arguments"))
    if terminal == "finish" and not args.get("summary") and (reply["content"] or "").strip():
        args = {k: v for k, v in args.items() if k != "__invalid__"} | {"summary": reply["content"].strip()}
    out, done = (_invalid_args(terminal), False) if "__invalid__" in args else tools.execute(terminal, args)
    store.emit(pid, "tool", f"{terminal}(…) at the step limit", role=role, tool=terminal, **tag)
    messages.append({"role": "tool", "tool_call_id": call["id"], "content": out})
    return {"ok": True, "tool": terminal, "result": out} if done else None


def run_agent(pid: str, role: str, system: str, task: str, tools: ToolBox, **kw) -> dict:
    messages = [{"role": "system", "content": system}, {"role": "user", "content": task}]
    return loop(pid, role, messages, tools, mode="task", **kw)
