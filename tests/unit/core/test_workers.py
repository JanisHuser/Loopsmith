import threading
import time

import pytest

from app.core import config, workers

MAC = "http://mac.local:8080/v1"


def test_parse_reads_one_worker_per_line_with_options():
    ws = workers.parse(f"""
        # the Mac
        {MAC}/  model=qwen roles=ask,review slots=2 key=s3cret
        https://gpu.example/v1
    """)
    assert ws[0] == workers.Worker(url=MAC, model="qwen", key="s3cret", roles=("ask", "review"), slots=2)
    assert ws[1] == workers.Worker(url="https://gpu.example/v1")
    assert ws[0].think and not workers.parse(f"{MAC} think=off")[0].think


@pytest.mark.parametrize("line, msg", [
    ("mac.local:8080", "http"),
    (f"{MAC} colour=red", "unknown option"),
    (f"{MAC} slots=0", "at least 1"),
    (f"{MAC} roles=cooking", "unknown role"),
    (f"{MAC} think=maybe", "on or off"),
])
def test_parse_refuses_bad_lines(line, msg):
    with pytest.raises(ValueError, match=msg):
        workers.parse(line)


def test_the_settings_page_refuses_a_bad_worker_list():
    with pytest.raises(ValueError, match="unknown option"):
        config.update({"LLM_WORKERS": f"{MAC} colour=red"})
    config.update({"LLM_WORKERS": MAC})
    assert config.LLM_WORKERS == MAC


def test_the_pool_is_the_default_server_then_the_extra_ones_each_once(monkeypatch):
    monkeypatch.setenv("LLM_PARALLEL", "2")
    monkeypatch.setenv("LLM_WORKERS", f"{MAC}\n{config.LLM_BASE_URL} roles=ask\n{MAC} slots=3")
    pool = workers.pool()
    assert [w.url for w in pool] == [config.LLM_BASE_URL, MAC]
    assert pool[0].slots == 2 and not pool[0].roles


def test_a_bad_list_from_the_environment_leaves_only_the_default(monkeypatch):
    monkeypatch.setenv("LLM_WORKERS", "nonsense")
    assert [w.url for w in workers.pool()] == [config.LLM_BASE_URL]
    assert "http" in workers.status()["error"]


def test_roles_map_to_the_models_per_role_groups():
    assert workers.group_of("builder:T3") == "builder"
    assert workers.group_of("chat-ask") == "ask"
    assert workers.group_of("qa") == "review"
    w = workers.Worker(url=MAC, roles=("ask",))
    assert w.accepts("chat-ask") and not w.accepts("builder:T1") and workers.Worker(url=MAC).accepts("anything")


def test_acquire_takes_the_least_busy_free_worker_and_none_when_all_are_full(monkeypatch):
    monkeypatch.setenv("LLM_PARALLEL", "1")
    monkeypatch.setenv("LLM_WORKERS", f"{MAC} slots=2")
    first = workers.try_acquire("builder")
    second = workers.try_acquire("builder")
    third = workers.try_acquire("builder")
    assert [first.url, second.url, third.url] == [config.LLM_BASE_URL, MAC, MAC]
    assert workers.try_acquire("builder") is None
    workers.release(first)
    assert workers.try_acquire("builder").url == config.LLM_BASE_URL


def test_an_unlimited_default_still_spreads_calls_over_the_others(monkeypatch):
    monkeypatch.setenv("LLM_PARALLEL", "0")
    monkeypatch.setenv("LLM_WORKERS", MAC)
    assert workers.try_acquire(None).url == config.LLM_BASE_URL
    assert workers.try_acquire(None).url == MAC
    assert workers.try_acquire(None).url == config.LLM_BASE_URL  # the Mac's one slot is taken


def test_a_down_worker_is_used_only_when_every_able_one_is_down(monkeypatch):
    monkeypatch.setenv("LLM_PARALLEL", "0")
    monkeypatch.setenv("LLM_WORKERS", MAC)
    default, mac = workers.pool()
    workers.mark_down(default)
    assert workers.try_acquire(None).url == MAC
    assert workers.try_acquire(None) is None  # the Mac is full: wait for it rather than use the down server
    workers.mark_down(mac)
    assert workers.try_acquire(None).url == config.LLM_BASE_URL  # all down: try them anyway
    workers.mark_up(default)
    assert {w["url"]: w["down"] for w in workers.status()["workers"]} == {config.LLM_BASE_URL: False, MAC: True}


def test_skip_leaves_out_workers_that_already_failed_the_call(monkeypatch):
    monkeypatch.setenv("LLM_WORKERS", MAC)
    assert [w.url for w in workers.able(None, {config.LLM_BASE_URL})] == [MAC]
    assert workers.try_acquire(None, {config.LLM_BASE_URL, MAC}) is None


# --------------------------------------------------------------------------- live check for the Models page
def _fake_get(served):
    """httpx.get stand-in: `served` maps a base URL to its model ids, or to an exception it raises."""
    import httpx

    def get(url, headers=None, timeout=None):
        base = url.removesuffix("/models")
        got = served[base]
        if isinstance(got, Exception):
            raise got
        return httpx.Response(200, json={"data": [{"id": m} for m in got]}, request=httpx.Request("GET", url))
    return get


def test_probe_reports_each_server_its_models_per_role_and_what_is_missing(monkeypatch):
    import httpx
    monkeypatch.setenv("LLM_MODEL", "big")
    monkeypatch.setenv("LLM_WORKERS", f"{MAC} model=small roles=ask,review\nhttp://dead:1/v1")
    monkeypatch.setattr(workers.httpx, "get", _fake_get({
        config.LLM_BASE_URL: ["big"], MAC: ["other"], "http://dead:1/v1": httpx.ConnectError("refused")}))
    default, mac, dead = workers.probe()
    assert default["ok"] and default["default"] and default["missing"] == [] and default["models"]["builder"] == "big"
    assert mac["ok"] and mac["models"] == {"ask": "small", "review": "small"} and mac["missing"] == ["small"]
    assert not dead["ok"] and "refused" in dead["error"] and not dead["default"]



def test_a_leaf_worker_takes_the_leaf_calls(monkeypatch):
    monkeypatch.setenv("LLM_WORKERS", f"{MAC} model=coder-7b roles=leaf slots=2")
    assert workers.group_of("leaf:TKT-3") == "leaf"
    [_, mac] = workers.pool()
    assert mac.roles == ("leaf",) and mac.accepts("leaf:TKT-3") and not mac.accepts("builder:TKT-3")
    assert [w.url for w in workers.able("leaf:TKT-3")] == [config.LLM_BASE_URL, MAC]
    assert workers._role_of("leaf") == "leaf" and workers._role_of("builder") != "leaf"


def test_unserved_names_the_groups_whose_model_no_worker_runs(monkeypatch):
    monkeypatch.setenv("LLM_MODEL", "big")
    monkeypatch.setenv("MODEL_REVIEW", "judge")
    monkeypatch.setenv("MODEL_LEAF", "coder-7b")
    monkeypatch.setenv("LLM_WORKERS", f"{MAC} model=small roles=ask,review")
    # the default server names no model: it runs whatever a call asks for
    assert workers.unserved() == []
    # told what the servers have: the default only "big", the Mac only its "small"
    available = {config.LLM_BASE_URL: ["big"], MAC: ["small"]}
    assert workers.unserved(workers.GROUPS, available) == ["leaf", "review"]
    # a server that was not reachable serves nothing
    assert workers.unserved(("planning",), {MAC: ["small"]}) == ["planning"]


def test_a_worker_with_a_model_serves_only_the_groups_with_that_model(monkeypatch):
    monkeypatch.setenv("LLM_MODEL", "big")
    monkeypatch.setenv("MODEL_REVIEW", "judge")
    w = workers.Worker(url=MAC, model="judge", roles=("review", "ask"))
    assert workers.serves(w, "review") and not workers.serves(w, "ask") and not workers.serves(w, "builder")
    assert workers.serves(workers.Worker(url=MAC), "builder", ["big"])
    assert not workers.serves(workers.Worker(url=MAC), "review", ["big"])


# --------------------------------------------------------------------------- providers and context windows
def test_a_worker_names_its_provider(monkeypatch):
    (w,) = workers.parse("https://api.anthropic.com/v1 provider=anthropic roles=planning key=sk")
    assert w.provider == "anthropic" and w.roles == ("planning",)
    assert workers.parse(MAC)[0].provider == "openai"
    with pytest.raises(ValueError, match="unknown provider"):
        workers.parse(f"{MAC} provider=gemini")
    monkeypatch.setenv("LLM_PROVIDER", "anthropic")
    assert workers.pool()[0].provider == "anthropic"


def test_windows_are_asked_only_when_switched_on(monkeypatch):
    from app.core import providers
    asked = []
    monkeypatch.setattr(providers, "window", lambda p, w, key, model, timeout=3: asked.append(model) or 32768)
    assert workers.windows("builder:T1") == [None] and asked == []
    monkeypatch.setenv("CONTEXT_FROM_SERVER", "true")
    monkeypatch.setenv("LLM_MODEL", "qwen")
    assert workers.windows("builder:T1") == [32768] and asked == ["qwen"]


# --------------------------------------------------------------------------- slots per model, runs placed on one server
GPU_8B = "qwen3-8b"


def _router(monkeypatch, parallel=2):
    """The default server says its 8b preset runs `parallel` calls at once (llama-server's router)."""
    from app.core import providers
    monkeypatch.setenv("CONTEXT_FROM_SERVER", "true")
    asked = []

    def slots(provider, w, key, model, timeout=3):
        asked.append((w.url, model))
        n = parallel if w.url == config.LLM_BASE_URL and model == GPU_8B else None
        with providers._lock:
            providers._slots[(w.url, model)] = (0, n)
        return n
    monkeypatch.setattr(providers, "slots", slots)
    monkeypatch.setattr(providers, "window", lambda *a, **k: None)
    return asked


def test_a_model_with_slots_of_its_own_counts_its_calls_apart(monkeypatch):
    _router(monkeypatch)
    monkeypatch.setenv("LLM_PARALLEL", "1")
    gpu = workers.pool()[0]
    first = workers.try_acquire("leaf:T1", model=GPU_8B)
    assert first and workers.try_acquire("leaf:T2", model=GPU_8B) is None  # not asked yet: the server's one slot
    workers.release(first, GPU_8B, "leaf:T1")
    workers.model_slots(gpu, GPU_8B)  # asked (probe, placement, a run's step)
    a = workers.try_acquire("leaf:T1", model=GPU_8B)
    b = workers.try_acquire("leaf:T2", model=GPU_8B)
    assert a and b and workers.try_acquire("leaf:T3", model=GPU_8B) is None  # 2 of 2
    assert workers.try_acquire("builder:T4", model="qwen3-coder-30b") is None  # the server's 1 slot: 2 calls run
    [row] = workers.status()["workers"]
    assert row["busy"] == 2 and row["per_model"] == [{"model": GPU_8B, "busy": 2, "slots": 2, "own": True, "runs": 0}]
    workers.release(a, GPU_8B, "leaf:T1")
    assert workers.try_acquire("leaf:T3", model=GPU_8B)


def test_acquire_never_asks_a_server(monkeypatch):
    asked = _router(monkeypatch)
    workers.try_acquire("leaf:T1", model=GPU_8B)
    assert asked == []


def test_a_run_is_placed_on_the_default_server_first_then_on_the_mac(monkeypatch):
    _router(monkeypatch)
    monkeypatch.setenv("LLM_WORKERS", f"{MAC} model=qwen3:8b-ctx32k roles=leaf,ask,review slots=1")
    with workers.placed("leaf:T1", GPU_8B) as a, workers.placed("leaf:T2", GPU_8B) as b, \
            workers.placed("leaf:T3", GPU_8B) as c, workers.placed("leaf:T4", GPU_8B) as d:
        assert [p.worker.url for p in (a, b, c)] == [config.LLM_BASE_URL, config.LLM_BASE_URL, MAC]
        assert d.worker.url == config.LLM_BASE_URL  # all full: it waits for a slot on the default
        rows = {r["url"]: r["per_model"] for r in workers.status()["workers"]}
        assert rows[MAC] == [{"model": "qwen3:8b-ctx32k", "busy": 0, "slots": 1, "own": False, "runs": 1}]
    assert all(r["runs"] == 0 for row in workers.status()["workers"] for r in row["per_model"])


def test_a_role_the_mac_does_not_take_stays_on_the_default(monkeypatch):
    monkeypatch.setenv("LLM_PARALLEL", "1")
    monkeypatch.setenv("LLM_WORKERS", f"{MAC} roles=leaf")
    with workers.placed("builder:T1") as a, workers.placed("builder:T2") as b:
        assert a.worker.url == b.worker.url == config.LLM_BASE_URL


def test_the_loop_can_keep_a_run_off_the_slow_worker(monkeypatch):
    monkeypatch.setenv("LLM_PARALLEL", "1")
    monkeypatch.setenv("LLM_WORKERS", f"{MAC} roles=leaf")
    with workers.placed("leaf:T1"):
        with workers.placed("leaf:T2", default_only=True) as kept:
            assert kept.worker.url == config.LLM_BASE_URL
        with workers.only_default(), workers.placed("leaf:T3") as kept:
            assert kept.worker.url == config.LLM_BASE_URL and kept.default_only
        with workers.placed("leaf:T4") as free:
            assert free.worker.url == MAC


def test_a_down_mac_gets_no_new_runs_and_a_run_moves_off_it(monkeypatch):
    monkeypatch.setenv("LLM_PARALLEL", "1")
    monkeypatch.setenv("LLM_WORKERS", f"{MAC} roles=leaf")
    with workers.placed("leaf:T1"), workers.placed("leaf:T2") as p:
        assert p.worker.url == MAC
        workers.mark_down(p.worker)
        assert workers.move(p, p.worker) and p.worker.url == config.LLM_BASE_URL and p.moves == 1
        with workers.placed("leaf:T3") as q:
            assert q.worker.url == config.LLM_BASE_URL
        workers.mark_down(p.worker)
        assert workers.move(p, p.worker) and p.worker.url == MAC  # both down: the other one is tried anyway
    with workers.placed("leaf:T4", default_only=True) as only:
        assert not workers.move(only, only.worker)


def _held_elsewhere(role: str) -> threading.Event:
    """A run of `role` placed in another thread (another lane), until the returned event is set."""
    placed, done = threading.Event(), threading.Event()

    def run():
        with workers.placed(role):
            placed.set()
            done.wait(5)
    threading.Thread(target=run, daemon=True).start()
    assert placed.wait(5)
    return done


def _wait_for(cond) -> bool:
    deadline = time.time() + 5
    while time.time() < deadline:
        if cond():
            return True
        time.sleep(0.01)
    return False


def _runs_on(url: str) -> int:
    return sum(m["runs"] for r in workers.status()["workers"] if r["url"] == url for m in r["per_model"])


def test_a_run_on_the_mac_moves_to_the_default_once_a_slot_frees_there(monkeypatch):
    monkeypatch.setenv("LLM_PARALLEL", "1")
    monkeypatch.setenv("LLM_WORKERS", f"{MAC} model=small roles=leaf")
    other = _held_elsewhere("leaf:T1")
    with workers.placed("leaf:T2") as p:
        assert p.worker.url == MAC
        assert not workers.promote(p)  # the default's slot is T1's
        other.set()
        assert _wait_for(lambda: workers.promote(p))
        assert p.worker.url == config.LLM_BASE_URL and p.moves == 1
        assert (_runs_on(config.LLM_BASE_URL), _runs_on(MAC)) == (1, 0)
        assert not workers.promote(p)  # on the default it stays
        with workers.placed("leaf:T3") as q:
            assert q.worker.url == MAC  # the Mac's slot is free again
    assert _wait_for(lambda: _runs_on(config.LLM_BASE_URL) + _runs_on(MAC) == 0)


def test_a_down_default_takes_no_run_up(monkeypatch):
    monkeypatch.setenv("LLM_PARALLEL", "1")
    monkeypatch.setenv("LLM_WORKERS", f"{MAC} roles=leaf")
    other = _held_elsewhere("leaf:T1")
    with workers.placed("leaf:T2") as p:
        assert p.worker.url == MAC
        other.set()
        assert _wait_for(lambda: _runs_on(config.LLM_BASE_URL) == 0)
        default = next(w for w in workers.pool() if workers.is_default(w))
        workers.mark_down(default)
        assert not workers.promote(p) and p.worker.url == MAC
        workers.mark_up(default)
        assert workers.promote(p)


def test_a_placement_covers_the_calls_of_its_role_only():
    with workers.placed("leaf:T1") as p:
        assert workers.placement_for("leaf:T1") is p
        assert workers.placement_for("verifier") is None
        with workers.placed("verifier") as inner:
            assert workers.placement_for("verifier") is inner and workers.placement_for("leaf:T1") is None
        assert workers.placement_for("leaf:T1") is p
    assert workers.placement_for("leaf:T1") is None
