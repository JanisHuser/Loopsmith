"""What the exploiter attacks and how (pure functions over the project dict, no LLM): the Exploitation tab.

p["attack_plan"]: {methods: [id], target: {}}. Without it: every method, against the project's own app.
  target    the honeypot. {}: the app as the plan starts it. Else another service of the same repository:
            {name, setup, start, ready, contract}. It is always started in the arena (app/workspace/arena.py); an
            address of something that runs elsewhere cannot be given, as the arena has no network.
  methods   each one is a hunt of its own, with its own skill (skills/attacker/attack-<method>), and a lane on the tab

p["attacks"][workspace]["lanes"]: {method: {stage, detail, at}}, how far each method got in the last attack there.
"""
import hashlib
import json
import time

METHODS = {
    "access": ("Access", "Other users' data, missing logins, roles sent by the client"),
    "injection": ("Injection", "SQL, shell, template, script and path input"),
    "logic": ("Business logic", "Amounts, skipped steps, repeated and parallel requests"),
    "robustness": ("Robustness", "Malformed, huge and empty input that breaks the app"),
    "leaks": ("Leaks", "Secrets, stack traces and foreign data in what the app shows"),
}
TARGET_KEYS = ("name", "setup", "start", "ready", "contract")
WAITING, HUNT, CONFIRM = "waiting", "hunt", "confirm"
ENDED = ("clean", "exploited", "incomplete", "unavailable")  # the other stages are still to come or running
WORKS = ("open", "noted")


def of(p: dict) -> dict:
    plan = p.get("attack_plan") or {}
    chosen = plan.get("methods")
    return {"methods": [m for m in METHODS if chosen is None or m in chosen], "target": plan.get("target") or {}}


def change(p: dict, methods: list[str], target: dict) -> None:
    """Save the user's choice. What held before was attacked in another way, so it is attacked again."""
    if unknown := [m for m in methods if m not in METHODS]:
        raise ValueError(f"unknown attack method {unknown[0]!r}; use {', '.join(METHODS)}")
    if not methods:
        raise ValueError("choose at least one attack method, or switch the exploiter off")
    given = {k: str(target.get(k) or "").strip() for k in TARGET_KEYS} if target else {}
    if given and not given["start"]:
        raise ValueError("say how the service is started, or attack the project's own app")
    p["attack_plan"] = {"methods": [m for m in METHODS if m in methods], "target": given}
    for rec in (p.get("attacks") or {}).values():
        rec["hunts"] = 0


def commands(p: dict, target: dict) -> dict[str, str]:
    """How `target` is installed and started."""
    if target:
        return {k: target.get(k, "") for k in ("setup", "start", "ready")}
    plan = p.get("plan") or {}
    run = plan.get("run") or {}
    return {"setup": str(plan.get("setup_command") or "").strip(),
            **{k: str(run.get(k) or "").strip() for k in ("start", "ready")}}


def contract(p: dict, target: dict) -> str:
    """What a finding is measured against."""
    own = str((p.get("plan") or {}).get("contract") or "")
    if not target:
        return own
    said = target.get("contract") or "(nothing written down for it: go by the project's contract and the code)"
    return f"THE ATTACKED SERVICE {target.get('name', '')}:\n{said}\n\nTHE PROJECT:\n{own}"


def stamp(p: dict, code: str) -> str:
    """The code together with how it is attacked: only when both are the same it need not be attacked again."""
    if not code:
        return ""
    how = hashlib.sha256(json.dumps(of(p), sort_keys=True).encode()).hexdigest()[:12]
    return f"{code}:{how}"


# ---- the lanes
def begin(p: dict, where: str) -> None:
    now = round(time.time(), 1)
    rec = p.setdefault("attacks", {}).setdefault(where, {"status": "", "code": "", "detail": "", "hunts": 0, "at": now})
    rec["lanes"] = {m: {"stage": WAITING, "detail": "", "at": now} for m in of(p)["methods"]}


def move(p: dict, where: str, method: str, stage: str, detail: str = "") -> None:
    lane = (((p.get("attacks") or {}).get(where) or {}).get("lanes") or {}).get(method)
    if lane is not None:
        lane.update(stage=stage, detail=detail[:400] or lane["detail"], at=round(time.time(), 1))


def settle(p: dict, where: str, status: str) -> None:
    """The attack is over, also when it was stopped or failed: no lane goes on looking as if it ran."""
    for lane in (((p.get("attacks") or {}).get(where) or {}).get("lanes") or {}).values():
        if lane["stage"] not in ENDED:
            lane.update(stage=status, at=round(time.time(), 1))


def progress(p: dict) -> list[dict]:
    """The lanes of every attacked workspace, the latest first: {where, status, detail, at, done, lanes: [{method,
    stage, detail, exploits}]}. A broken lane whose exploits no longer work is "fixed"."""
    out = []
    for where, rec in (p.get("attacks") or {}).items():
        feature = "" if where == "main" else where
        lanes = []
        for m, lane in (rec.get("lanes") or {}).items():
            found = [x for x in p.get("exploits") or [] if x.get("method") == m and x["feature"] == feature]
            stage = lane["stage"]
            if any(x["status"] in WORKS for x in found) and stage in ENDED:
                stage = "exploited"
            elif stage == "exploited":
                stage = "fixed"
            lanes.append({"method": m, "stage": stage, "detail": lane["detail"],
                          "exploits": [{"id": x["id"], "title": x["title"], "status": x["status"]} for x in found]})
        out.append({"where": where, "status": rec["status"], "detail": rec["detail"], "at": rec["at"], "lanes": lanes,
                    "done": sum(x["stage"] in (*ENDED, "fixed") for x in lanes)})
    return sorted(out, key=lambda r: -r["at"])
