# Open questions (proposal)

Status: proposal, nothing implemented. Part of the architecture change, see `README.md`.

What the proposal has not decided yet.

- A requirement whose result cannot be written as `given → result` (a look, a feeling of speed).
- A requirement that two stories need. It has one folder; does the second story link to it, or is it a story of
  its own?
- Work that serves no story (setup, the project's skeleton).
- UI work and anything else whose "done" cannot be written as a test keeps an LLM judge. How much of a typical
  project is that?
- Whether the ladder's step 3 and step 4 are in the right order: the big model once, or the small model with tools.
- Each step of the ladder runs once. The earlier text also said a step counts as progress only if the gate's
  failures changed; with single steps that rule changes nothing. Drop it, or let a step repeat while it progresses?
- Whether the Verifier needs the big model.
- Loopsmith's own file states `agents` below `loop` and `chat`, but two modules import upwards inside a tool
  (`agents/chat.py`, `agents/honeypot.py`: tools that start loop work). Loopsmith is existing code, so no check
  runs on it; either these tools move, or the rule allows an import inside a function.
- Two loops side by side is the expensive part of this change. If cloned and forked projects are rare enough,
  dropping them is cheaper than keeping today's loop alive.
- Decisions and their reasons (why SQLite, why three layers) have no place yet in a system file. A file per
  decision is the first thing that would grow long.
- How precise `Talks to` must be: "HTTP, JSON" or the endpoints themselves. The endpoints are stubs already.
