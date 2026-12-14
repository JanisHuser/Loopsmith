# Plugins

Loopsmith is the core: it orders the work, keeps the project and checks the results. Everything else can be borrowed.
A plugin lends any of these parts:

| Part | In the plugin | What the core does with it |
| --- | --- | --- |
| Agents | `agents()` → `{role: class}` | The class takes the role. It must be a subclass of the built-in agent |
| Skills | a `skills/<name>/SKILL.md` folder | New skills, or other instructions for a built-in one (its tools and jobs stay) |
| Context (input) | `context(run, role)` → text | Added to the system prompt of every agent, chats included (at most 8000 characters) |
| Source (input, tickets) | `read(run)` → `Import` | Requirements, stories and tickets are checked and saved, on the user's click |
| Sink (output) | `write(run)` → `{path: text}` | Written to the plugin's `folder` and committed at every delivery, or on "Export now" |

Roles: thinker, realist, architect, verifier, builder, reviewer, qa, scrum, supervisor, analyst. The designer, the
DevOps and merge agents and the chat agents cannot be replaced yet; they do get a plugin's context.

Plugins are switched on per project: the project's name → **Plugins**.

## Writing one

A folder with a `plugin.py`, in `app/plugins/<name>/` (built in) or `<data>/plugins/<name>/` (installed; restart
Loopsmith to load it). `<name>` is lower case letters, digits and `_`.

```python
from app.agents.reviewer import Reviewer
from app.core.plugins import Import, Option, Plugin, Requirement, Run


class Strict(Reviewer):
    skills = (*Reviewer.skills, "house-rules")  # skills/house-rules/SKILL.md of this plugin


class House(Plugin):
    title = "House rules"
    description = "Our reviewer and our backlog."
    folder = "docs/house"  # where write() may write
    options = {"team": Option("Team", "", "whose backlog to take")}

    def agents(self):
        return {"reviewer": Strict}

    def context(self, run: Run, role: str) -> str:
        return "Amounts are in cents." if role == "builder" else ""

    def read(self, run: Run) -> Import:
        return Import([Requirement("backlog-7", "Adds numbers", ["Adding 2 and 3 prints 5"])])

    def write(self, run: Run) -> dict[str, str]:
        return {"status.md": "\n".join(r["title"] for r in run.project["requirements"])}


plugin = House()
```

Override only what the plugin lends. Its other modules are imported relatively (`from . import parser`).

## Rules

- **A plugin returns data, the core saves it.** `run.project` is a copy.
- **A plugin is code with all of Loopsmith's rights.** Install only what you have read. A project's repository can never
  bring one, because agents write there.
- **No secrets in options**: they are stored with the project. Use Loopsmith's settings (`config`).
- **An import updates, it never duplicates or deletes.** Items are matched by their `key`. An unchanged requirement keeps
  its check and verdict, a changed one is verified again, and what the source no longer has is only reported. Importing
  requirements needs a stopped loop. Tickets join the feature being built and wait when there is none.
- **A failing plugin does not stop the loop.** Its error is an event of the project and the built-in part is used.
- `context()` runs for every agent: keep it fast and off the network.
- Two plugins cannot take the same role in one project.

## Built in

**CompanyGraph** ([meta-model](https://github.com/companygraph/meta-model)). *Import*: requirements, and use cases as user
stories (their guarantees become a requirement), for one product or all. *Context*: the rules those requirements follow,
standing decisions on the product's features, and the terms they use. *Export*: `docs/companygraph/model/`, one page per
requirement with its level. `Verified` needs a passed acceptance test that is pushed to GitHub, linked at its commit;
without a link anyone can open it says `Passed`. A requirement that came from an instance keeps its id. The instance
itself is never written to. The export holds only the types it needs; it is meant to be merged into an instance, where
`companygraph check` judges it.

**GitHub issues**. *Import*: open issues with a label (default `loopsmith`) as tickets. Nothing is changed on GitHub. The
label matters: anyone can open an issue on a public repository, and its text reaches agents that write code.
