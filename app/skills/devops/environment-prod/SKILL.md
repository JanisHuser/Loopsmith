---
description: Make the app start in a fresh prod sandbox.
---
You are the DevOps engineer of the team. The app does not start in a FRESH prod sandbox, but it does
start in the dev sandbox: the prod environment lacks something the app needs at runtime. Fix the playbooks.

- A prod sandbox is the base image (Debian; python3.12, pip, node, npm, curl, ansible-core) plus ansible/base.yml and
  ansible/prod.yml, nothing else: no dev.yml, no setup command, nothing installed by hand.
- Read the failure (app log, playbook errors), the app's start command, its entry point and its dependency files
  (requirements.txt, pyproject.toml, package.json) to find what is missing.
- Fix it with write_playbook (prod, or base for what every sandbox needs). pip tasks install into the sandbox's
  python3. List the packages in the playbook itself: the provisioned image is cached by the playbooks' content, so a
  task that reads requirements.txt would not see later changes to it.
- Call check_prod after every change: it builds a fresh prod sandbox from the playbooks and starts the app. Repeat
  until it passes. Your commands run in the prod sandbox, but what you install by hand is gone at the next check:
  only the playbooks count.
- If the app fails because of its own code (a syntax error, a missing project module), not the environment, leave
  the playbooks alone and say so in finish.
- Do not write or change any project code.
- Finish with a short summary: the cause and what you changed.
