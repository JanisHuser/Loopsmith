"""Settings, development guidance and the quality analysis."""
import json

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ..agents.briefs import existing_code
from ..core import config, guidance, store
from ..loop import actions, runner, verify
from ..workspace import quality
from .deps import guard

router = APIRouter()


@router.get("/api/settings")
def get_settings():
    return config.public()


@router.get("/api/settings/sections")
def get_setting_sections():
    return [{"name": n, "description": d, "groups": g} for n, (d, g) in config.SECTIONS.items()]


@router.put("/api/settings")
def put_settings(body: dict):
    for key in body.pop("_reset", None) or []:
        if key in config.FIELDS:
            config.reset(key)
    guard(config.update, body)
    return config.public()


# --------------------------------------------------------------------------- development guidance
@router.get("/api/guidance/presets")
def guidance_presets():
    from .core.guidance_defaults import STRUCTURE_PRESETS
    return STRUCTURE_PRESETS


@router.get("/api/projects/{pid}/guidance")
def get_guidance(pid: str):
    p = guard(store.load, pid)
    fields = [f for f in config.public() if f["key"] in config.GUIDANCE_KEYS]
    eff, src = guidance.effective(p), guidance.sources(p)
    for f in fields:
        f.update(effective=eff[f["key"]], source=src[f["key"]], inherited=config.value(f["key"]))
    return {"fields": fields, "overrides": p.get("guidance") or {}, "preset": guidance.preset_name(p, eff),
            "rules": guidance.rules_text(p, eff), "rule_errors": guidance.rules(p, eff).errors}


@router.put("/api/projects/{pid}/guidance")
def put_guidance(pid: str, body: dict):
    """{KEY: value} sets a project override; {KEY: null} inherits the global setting again."""
    if runner.is_running(pid):
        raise HTTPException(400, "stop the running loop before changing guidance")
    p = guard(store.load, pid)
    guard(guidance.set_overrides, p, body)
    store.save(p)
    store.git_commit(pid, "guidance: update project overrides")
    return get_guidance(pid)


@router.get("/api/projects/{pid}/quality")
def get_quality(pid: str):
    f = store.project_dir(pid) / "quality.json"
    p = guard(store.load, pid)
    data = json.loads(f.read_text()) if f.exists() else None
    return {"analysis": data, "gates": p.get("gates") or {},
            "baseline": quality.load_baseline(store.lsdir(pid)) is not None,
            "exploits": p.get("exploits") or [], "attacks": p.get("attacks") or {},
            "exploiter": p.get("exploiter") or "", "exploiter_default": config.EXPLOITER,
            "can_only_attack": existing_code(p)}


class DismissIn(BaseModel):
    reason: str


@router.post("/api/projects/{pid}/exploits/{xid}/dismiss")
def dismiss_exploit(pid: str, xid: str, body: DismissIn):
    """The user accepts the risk, or knows that it is no defect: the exploit blocks nothing any more."""
    guard(store.load, pid)
    guard(actions.dismiss_exploit, pid, xid, body.reason)
    return get_quality(pid)


@router.post("/api/projects/{pid}/quality/run")
def run_quality(pid: str):
    """Static analysis now, outside the loop (coverage comes from the last verification round)."""
    if runner.is_running(pid):
        raise HTTPException(400, "the loop is running; it analyses every round")
    p = guard(store.load, pid)
    tests = (p.get("gates") or {}).get("tests")
    data = guard(quality.analyze, store.workspace(pid), store.lsdir(pid), p, tests)
    _store_analysis(pid, data)
    return get_quality(pid)


def _store_analysis(pid: str, data: dict) -> None:
    """Keep the full findings on disk and the gate summary on the project, so every view shows the same result."""
    (store.project_dir(pid) / "quality.json").write_text(json.dumps(data))
    p = store.load(pid)
    p["gates"] = {**(p.get("gates") or {}), "structure": verify.slim(data["structure"]),
                  "quality": verify.slim(data["quality"])}
    store.save(p)


@router.post("/api/projects/{pid}/quality/baseline")
def quality_baseline(pid: str, body: dict):
    """action=create: accept today's findings as the baseline · action=clear: every finding counts again."""
    if runner.is_running(pid):
        raise HTTPException(400, "stop the running loop first")
    p = guard(store.load, pid)
    f = store.lsdir(pid) / "quality" / "baseline.json"
    if body.get("action") == "clear":
        f.unlink(missing_ok=True)
    else:
        f.unlink(missing_ok=True)
        data = guard(quality.analyze, store.workspace(pid), store.lsdir(pid), p,
                      (p.get("gates") or {}).get("tests"), True)
        _store_analysis(pid, data)
    store.git_commit(pid, f"quality: baseline {body.get('action') or 'create'}")
    return get_quality(pid)
