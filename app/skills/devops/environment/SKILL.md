---
description: A package, tool or runtime is missing (ModuleNotFoundError, command not found), or the app starts in dev but not in prod.
tools: write_playbook
jobs: work
---
What you install by hand is gone with the sandbox. Two files make it last, and you do not need anyone else for this:
- A package the project imports (Python, JavaScript, Go): its dependency file (requirements.txt, pyproject.toml,
  package.json, go.mod). Loopsmith installs those files in every sandbox before the tests, the checks and the app's
  start, so adding the package there with edit_file is the whole fix: run what failed again.
- Anything else (an OS package, a runtime, a command-line tool, a database): the project's Ansible playbooks.

- A dev sandbox (your commands, run_tests) is the base image (Debian; python3.12, pip, node, npm, git,
  build-essential, chromium, curl, ansible-core) plus ansible/base.yml and ansible/dev.yml.
- A prod sandbox (run_app) is the base image plus ansible/base.yml and ansible/prod.yml: no dev.yml.
1. Find what provides what is missing: the import or command in the failure. A package the project imports goes
   into its dependency file (see above) and you are done. A module of the project itself that is "missing" is a
   wrong path or import: fix the code instead.
2. For anything else, read the playbook it belongs in: base.yml for what the app needs everywhere, dev.yml for what
   only tests and builds need, prod.yml for what only the running app needs.
3. Save the WHOLE playbook with write_playbook, existing tasks included, with the package in it. Every play:
   `hosts: localhost`, `connection: local`. Each task runs in a new shell: a task that only runs cd or source
   changes nothing (use `args: chdir:`), and /workspace is the project already (never clone it).
4. base and dev are run when they are saved: a playbook that fails is not saved, and the answer holds ansible's
   error. A package of Debian's own sources has Debian's name (`apt-cache policy <name>` prints nothing for a
   name they lack); one from another source needs a task that adds the source first.
5. Your next command runs in a sandbox rebuilt from it. Run what failed again, then go on with your task.
