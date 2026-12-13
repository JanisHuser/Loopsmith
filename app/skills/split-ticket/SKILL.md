---
description: Your ticket is too big for one run, or holds several independent pieces of work.
tools: split_ticket
jobs: work
---
Keep the part you can finish now, and hand the rest to follow-up tickets. Nothing is lost: the follow-ups serve the
same requirements, start after yours, and whatever waited for your ticket waits for them too.

1. Choose the piece to keep: what you have done or nearly done, working and testable on its own.
2. Call split_ticket with `keep` (what this ticket now covers, one "done when" note per line) and `rest` (one follow-up
   per line, in the order to build them: "Title: what to do, in which files"). At most 4.
3. Finish the piece you kept as usual. QA judges your ticket by `keep`.
A ticket can be split once. Do not split to avoid a failing test: what fails in your piece is yours to fix.
