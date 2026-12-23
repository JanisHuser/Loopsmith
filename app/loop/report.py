"""Reports in the project's .loopsmith/: the verification report (REPORT.md) and a QA report per requirement."""
from ..core import store, usage
from ..project import exploits, feature_plan

GATES: tuple[str, ...] = ("tests", "run", "structure", "quality")


def qa_report(pid: str, req: dict, result: dict) -> None:
    """Per-story QA report, versioned in .loopsmith/qa/<id>.md."""
    chk, v = result.get("check"), result.get("verdict") or {}
    lines = [f"# QA report {req['id']}: {req['title']}", "", f"Outcome: **{result['outcome']}** "
             f"(iteration {result['iteration']})", ""]
    if chk:
        lines += ["## Acceptance check", "", f"`{(req.get('check') or {}).get('command', '')}` -> exit {chk['exit']}",
                  "", "```", chk["output"][-2000:], "```", ""]
    if v:
        lines += ["## Review", "", v.get("evidence", "")]
        if v.get("repro_steps"):
            lines += ["", "Steps to reproduce:", *[f"{i}. {s}" for i, s in enumerate(v["repro_steps"], 1)]]
        if v.get("fix_instructions"):
            lines += ["", f"Fix: {v['fix_instructions']}"]
        if v.get("missing"):
            lines += ["", f"Missing to verify: {v['missing']}"]
    d = store.lsdir(pid) / "qa"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{req['id']}.md").write_text("\n".join(lines) + "\n")


def _gate_detail(k: str, r: dict) -> str:
    if k == "tests":
        return ((r.get("output", "") if r.get("skipped") else f"`{r.get('command', '')}`")
                + (f" · coverage {r['coverage']}%" if r.get("coverage") is not None else ""))
    if k == "run":
        return r.get("detail", "")
    what = "violations" if k == "structure" else "findings"
    return f"gate {r.get('gate')} · {r.get('new', 0)} new / {r.get('total', 0)} {what}"


def history_line(h: dict) -> str:
    """One verification round: what it was, the requirements it judged and its gates. A round of the architecture
    or of one ticket judges no requirement; "0 passed, failing: none" said nothing about it."""
    head = f"- {h['label']} (iteration {h['iteration']}): " if h.get("label") else f"- iteration {h['iteration']}: "
    judged = [*h.get("passed", []), *h.get("failed", [])]
    if not judged:
        verdict = "no requirement in scope"
    else:
        verdict = (f"passing {', '.join(h['passed']) or 'none'}"
                   + (f", failing {', '.join(h['failed'])}" if h.get("failed") else ""))
    gates = [f"{k} {'✅' if v else '❌'}" for k, v in (h.get("gates") or {}).items() if v is not None]
    return head + verdict + (f" · gates: {' '.join(gates)}" if gates else "")


def _num(n: int) -> str:  # 533'848
    return f"{n:,}".replace(",", "'")


def write_report(pid: str) -> None:
    p = store.load(pid)
    u = usage.summary(pid)
    lines = [f"# Verification report — {p['name']}", "",
             f"Iteration {p['iteration']} · status **{p['status']}**", "",
             "| Req | Title | Check | Review | Result |", "|---|---|---|---|---|"]
    for r in p["requirements"]:
        res = r.get("result") or {}
        chk = res.get("check")
        v = res.get("verdict")
        chk_txt = "—" if not chk else ("pass" if chk["passed"] else f"fail (exit {chk['exit']})")
        lines.append(f"| {r['id']} | {r['title']} | {chk_txt} | "
                     f"{'—' if not v else ('pass' if v.get('passed') else 'fail')} | "
                     f"{'✅' if res.get('passed') else ('❌' if res else '⏳')} |")
    if (p.get("plan") or {}).get("features"):
        lines += ["", "## Features", "", *[f"- {x}" for x in feature_plan.summary(p["plan"]).splitlines()]]
    gates = p.get("gates") or {}
    lines += ["", "## Gates", "", "| Gate | Result | Detail |", "|---|---|---|"]
    for k in GATES:
        g = gates.get(k)
        if not g:
            lines.append(f"| {k} | — | not run |")
            continue
        res = "skipped" if g.get("skipped") or g.get("passed") is None else ("✅ pass" if g["passed"] else "❌ fail")
        lines.append(f"| {k} | {res} | {_gate_detail(k, g)} |")
    goals = (gates.get("quality") or {}).get("goals") or []
    if goals:
        lines += ["", "### Quality goals", "", "| Goal | Target | Actual | |", "|---|---|---|---|"]
        lines += [f"| {x['label']} | {x['target']} | {'—' if x['actual'] is None else x['actual']} | "
                  f"{'skipped' if x['skipped'] else ('✅' if x['passed'] else '❌')} {x['note']} |" for x in goals]
    lines += exploits.report_lines(p)
    lines += ["", "## History", ""]
    lines += [history_line(h) for h in p["history"]]
    t = u["total"]
    lines += ["", "## Token usage", "",
              f"{t['calls']} LLM calls · {_num(t['prompt'])} prompt + {_num(t['completion'])} completion tokens · "
              f"{t['ms'] / 60000:.1f} min · est. cost {t['cost']['total']} {u['currency']}", ""]
    (store.lsdir(pid) / "REPORT.md").write_text("\n".join(lines) + "\n")


def proposal(p: dict) -> str:
    """The text of a pull request: the stories that were delivered, each with its requirements."""
    titles = {r["id"]: r["title"] for r in p["requirements"]}
    done = [f for f in (p.get("plan") or {}).get("features") or [] if f["status"] == "done" and f["requirements"]]
    lines = [line for f in done for line in (f"## {f['goal']}", *(f"- {titles[r]}" for r in f["requirements"]
                                                                 if r in titles), "")]
    return "\n".join(lines) or "No story is delivered yet.\n"
