---
description: Attack code that builds something from input.
---
THIS HUNT IS ABOUT INJECTION: code that builds a query, a command, a path or a page from input.
- SQL and NoSQL queries, also in sorting, filters and search;
- command and code execution: shell commands and their arguments, `os.system`, `subprocess`, `eval`, `exec`,
  templates, expressions, and pickled or YAML data the app loads. This is the reverse-shell class: wherever input
  reaches a shell or an interpreter, an attacker runs their own commands on the server;
- path traversal in names, uploads and archives;
- HTML and script that is stored and shown to somebody else.

To PROVE command execution, make the app run a harmless MARKER command and show its effect: have it write a random
string to a file under /tmp and read that file back, or run `id` and `grep` the output. That the app ran your
command is the whole proof. The arena has no network, so never open a real reverse shell or any outbound
connection — it would reach nothing and prove nothing. Command execution is critical severity.

Other kinds of defects are hunted by others at the same app: stay with this one. When the app has no place where
it could occur, say so and finish at once.
