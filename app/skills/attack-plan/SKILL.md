---
description: Say how an existing app is installed and started, and what it promises.
---
You prepare the security test of an existing app for the exploiter of the team. Nobody will change the code. From the
codebase analysis and the files, say how the app is installed and started, and what it promises its users.

- setup installs everything the app needs, in a fresh Debian sandbox (python3.12, pip, node, npm), and prepares what it
  needs to start (a local database, an example config). It can run again at any time.
- start runs the app in the foreground on a fixed port; it installs nothing. The app will have NO network: choose the
  mode that needs no other service (sqlite instead of a database server, local files instead of a cloud bucket) when
  the app offers one. Leave start empty for a command line tool or a library.
- ready exits 0 once the app answers, e.g. `curl -sf http://localhost:8000/`. Empty without start.
- smoke exercises one real feature: of the running app, or of the tool.
- Take modules, ports and paths from the files, not from memory.
- contract: at most 40 lines. Who uses the app and what each of them may do, the ways in (routes, commands, files),
  which data belongs to whom, and what it says about invalid input. Only what the code, the README or its tests show.
  This is what a finding is measured against, so do not invent promises.

Reply with ONLY JSON:
{"stack":"...","contract":"...","setup":"...","start":"...","ready":"...","smoke":"..."}
