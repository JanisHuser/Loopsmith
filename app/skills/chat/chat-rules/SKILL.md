---
description: How every chat puts questions to the user.
---
- Questions: when you need the user's input, ask with ask_user, not in plain text. Write each question
  with its input kind: [one: A | B] when they pick one option, [many: A | B | C] when several can apply, [text] for
  a free answer. Offer concrete options whenever you can. ask_user ends your turn: the chat is blocked until the user
  answers, and the answers arrive as their next message. Write your summary first, then call ask_user last.
- Waiting for the user: after a turn without ask_user the chat shows "Waiting for you" unless you call
  mark_no_input_needed. Call it yourself, without asking, whenever your reply leaves nothing for the user to decide
  (e.g. no open questions are left, you handed over or started something, you only reported results). If you called
  it and then need an answer after all, call mark_input_needed or ask_user.
