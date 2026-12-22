from app.loop import fixing

READONLY_LOG = "OSError: [Errno 30] Read-only file system: '.loopsmith/budgets'"


def test_a_write_into_loopsmith_gets_a_root_cause_hint():
    req = {"id": "REQ-1", "title": "t", "acceptance_criteria": [], "check": {"command": "pytest"}}
    text = fixing.fix_instruction(req, {"check": {"exit": 1, "output": READONLY_LOG}})
    assert fixing.PROTECTED_HINT in text


def test_the_run_gate_hint_shows_only_for_writes_into_loopsmith(monkeypatch):
    monkeypatch.setattr(fixing.phases, "summary", lambda kind, gate: gate)
    assert fixing.PROTECTED_HINT in fixing.gate_instruction("run", {"run": READONLY_LOG}, {"id": "p"})
    other = "OSError: [Errno 30] Read-only file system: '/usr/lib/x'"
    assert fixing.PROTECTED_HINT not in fixing.gate_instruction("run", {"run": other}, {"id": "p"})
