import pytest

from app.core import store
from app.workspace import clones, idle, leases, sandbox

BOXES = [("p1", "", "dev", "loopsmith-sbx-p1"), ("p1", "", "prod", "loopsmith-sbx-p1-prod"),
         ("p1", "F1", "dev", "loopsmith-sbx-p1-f1"), ("p1", "F1", "prod", "loopsmith-sbx-p1-f1-prod"),
         ("p1", sandbox.DEMO, "dev", "loopsmith-sbx-p1-demo")]


@pytest.fixture
def reaper(monkeypatch):
    leases._boxes.clear()
    removed: list[tuple] = []
    monkeypatch.setattr(sandbox, "enabled", lambda: True)
    monkeypatch.setattr(sandbox, "existing", lambda: list(BOXES))
    monkeypatch.setattr(sandbox, "reset", lambda pid, sid="", images=False, profiles=(): removed.append(
        (sid, profiles)))
    monkeypatch.setattr(clones, "exists", lambda pid, sid: True)
    monkeypatch.setattr(store, "emit", lambda *a, **k: None)
    monkeypatch.setenv("SANDBOX_IDLE_MINUTES", "10")
    yield removed
    leases._boxes.clear()


def test_the_main_sandbox_and_leftover_prod_ones_go_once_idle_features_and_the_demo_stay(reaper):
    assert idle.reap(now=1000) == []  # first seen: counts as used now
    assert idle.reap(now=1000 + 599) == []
    gone = idle.reap(now=1000 + 600)
    assert gone == ["loopsmith-sbx-p1", "loopsmith-sbx-p1-prod", "loopsmith-sbx-p1-f1-prod"]
    assert reaper == [("", ("dev",)), ("", ("prod",)), ("F1", ("prod",))]
    assert not any(b.removing for b in leases._boxes.values())


def test_a_sandbox_left_behind_by_a_feature_that_ended_goes_too(reaper, monkeypatch):
    monkeypatch.setattr(clones, "exists", lambda pid, sid: False)
    idle.reap(now=1000)
    gone = idle.reap(now=2000)
    assert "loopsmith-sbx-p1-f1" in gone and "loopsmith-sbx-p1-demo" not in gone


def test_a_sandbox_in_use_is_never_removed(reaper):
    idle.reap(now=0)
    with leases.acting_as("p1", "chat"), leases.use("loopsmith-sbx-p1", "p1", "", "dev", "ls"):
        assert "loopsmith-sbx-p1" not in idle.reap(now=10_000)


def test_zero_minutes_keeps_them(reaper, monkeypatch):
    monkeypatch.setenv("SANDBOX_IDLE_MINUTES", "0")
    idle.reap(now=0)
    assert idle.reap(now=10_000) == [] and reaper == []


def test_a_failed_removal_is_tried_again_later(reaper, monkeypatch):
    def fail(*a, **k):
        raise RuntimeError("docker unreachable")
    monkeypatch.setattr(sandbox, "reset", fail)
    idle.reap(now=0)
    assert idle.reap(now=10_000) == []
    assert not any(b.removing for b in leases._boxes.values())
