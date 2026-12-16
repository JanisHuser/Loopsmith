---
description: A package, tool or runtime is missing (ModuleNotFoundError, command not found), or the app starts in dev but not in prod.
tools: write_playbook
jobs: work
---
The sandbox is built from the project's Ansible playbooks. What you install by hand is gone with the sandbox, so the
playbooks are the fix. You do not need anyone else for this.

- A dev sandbox (your commands, run_tests) is the base image (Debian; python3.12, pip, node, npm, git,
  build-essential, chromium, curl, ansible-core) plus ansible/base.yml and ansible/dev.yml.
- A prod sandbox (run_app) is the base image plus ansible/base.yml and ansible/prod.yml: no dev.yml.
1. Find the package that provides what is missing: the import or command in the failure, the dependency files
   (requirements.txt, pyproject.toml, package.json). Add it to the dependency file when the project needs it there.
   A module of the project itself that is "missing" is a wrong path or import: fix the code instead.
2. Read the playbook it belongs in: base.yml for what the app needs everywhere, dev.yml for what only tests and
   builds need, prod.yml for what only the running app needs.
3. Save the WHOLE playbook with write_playbook, existing tasks included, with the package in it. Name packages in
   the playbook itself, not through requirements.txt. Every play: `hosts: localhost`, `connection: local`.
4. Your next command runs in a sandbox rebuilt from it. Run what failed again, then go on with your task.
