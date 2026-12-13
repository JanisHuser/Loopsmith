"""Terraform apply/destroy: state dirs, command sequence, environment and error mapping. No terraform binary."""
import json

import pytest

from app.core import config
from app.workspace.provision import SandboxError, SandboxSpec, terraform
from app.workspace.provision.docker import DockerProvider


class FakeRunner:
    """Records every terraform call; `fail` maps a subcommand to (code, output) or an exception to raise."""

    def __init__(self, fail=None):
        self.calls, self.fail = [], fail or {}

    def __call__(self, argv, cwd, env, timeout):
        self.calls.append({"argv": argv, "cwd": cwd, "env": env, "timeout": timeout})
        result = self.fail.get(argv[1], (0, f"{argv[1]} ok"))
        if isinstance(result, Exception):
            raise result
        if argv[1] == "init":
            (cwd / ".terraform").mkdir(exist_ok=True)
        return result

    def subcommands(self):
        return [c["argv"][1] for c in self.calls]


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    monkeypatch.delenv(terraform.MIRROR_ENV, raising=False)
    monkeypatch.delenv("TF_CLI_CONFIG_FILE", raising=False)


def spec(name="loopsmith-sbx-p1-f2"):
    return SandboxSpec(name=name, image="loopsmith-sandbox:3",
                       mounts=[{"type": "bind", "source": "/data/p1", "target": "/workspace"}])


def test_apply_writes_config_then_inits_and_applies(tmp_path):
    run = FakeRunner()
    root = tmp_path / "state"
    d = terraform.apply(DockerProvider(), spec(), root, runner=run)
    assert d == root / "loopsmith-sbx-p1-f2"
    assert json.loads((d / "main.tf.json").read_text()) == DockerProvider().render(spec())
    assert [c["argv"] for c in run.calls] == [
        ["terraform", "init", "-input=false", "-no-color"],
        ["terraform", "apply", "-auto-approve", "-input=false", "-no-color"]]
    assert all(c["cwd"] == d for c in run.calls)
    env = run.calls[0]["env"]
    assert env["TF_IN_AUTOMATION"] == "1" and env["TF_INPUT"] == "0"
    assert env["TF_PLUGIN_CACHE_DIR"] == str(tmp_path / "data" / "terraform" / "plugin-cache")
    assert (tmp_path / "data" / "terraform" / "plugin-cache").is_dir()
    assert "TF_CLI_CONFIG_FILE" not in env


def test_binary_comes_from_the_setting(tmp_path, monkeypatch):
    monkeypatch.setenv("TERRAFORM_BIN", "/opt/tf/terraform")
    run = FakeRunner()
    terraform.apply(DockerProvider(), spec(), tmp_path, runner=run)
    assert {c["argv"][0] for c in run.calls} == {"/opt/tf/terraform"}


def test_mirror_writes_a_cli_config_for_the_required_providers(tmp_path, monkeypatch):
    monkeypatch.setenv(terraform.MIRROR_ENV, "/opt/terraform/mirror")
    run = FakeRunner()
    d = terraform.apply(DockerProvider(), spec(), tmp_path, runner=run)
    rc = run.calls[0]["env"]["TF_CLI_CONFIG_FILE"]
    assert rc == str(d / "terraform.rc")
    text = (d / "terraform.rc").read_text()
    assert 'path    = "/opt/terraform/mirror"' in text
    assert 'include = ["registry.terraform.io/kreuzwerker/docker"]' in text
    assert 'exclude = ["registry.terraform.io/kreuzwerker/docker"]' in text


def test_user_cli_config_wins_over_the_mirror(tmp_path, monkeypatch):
    monkeypatch.setenv(terraform.MIRROR_ENV, "/opt/terraform/mirror")
    monkeypatch.setenv("TF_CLI_CONFIG_FILE", "/home/me/.terraformrc")
    run = FakeRunner()
    d = terraform.apply(DockerProvider(), spec(), tmp_path, runner=run)
    assert run.calls[0]["env"]["TF_CLI_CONFIG_FILE"] == "/home/me/.terraformrc"
    assert not (d / "terraform.rc").exists()


def test_failed_init_stops_before_apply_with_output_tail(tmp_path):
    run = FakeRunner(fail={"init": (1, "x" * 5000 + "Error: provider not found")})
    with pytest.raises(SandboxError) as e:
        terraform.apply(DockerProvider(), spec(), tmp_path, runner=run)
    assert run.subcommands() == ["init"]
    msg = str(e.value)
    assert "terraform init failed (exit 1)" in msg and msg.endswith("Error: provider not found")
    assert len(msg) < 2100


def test_failed_apply(tmp_path):
    run = FakeRunner(fail={"apply": (1, "Error: image not found")})
    with pytest.raises(SandboxError, match=r"(?s)terraform apply failed.*image not found"):
        terraform.apply(DockerProvider(), spec(), tmp_path, runner=run)


def test_timeout_and_missing_binary(tmp_path):
    with pytest.raises(SandboxError, match="timed out"):
        terraform.apply(DockerProvider(), spec(), tmp_path, runner=FakeRunner(fail={"apply": TimeoutError("slow")}))
    with pytest.raises(SandboxError, match="terraform not found"):
        terraform.apply(DockerProvider(), spec(), tmp_path, runner=FakeRunner(fail={"init": FileNotFoundError()}))


def test_destroy_removes_the_state_dir(tmp_path):
    run = FakeRunner()
    d = terraform.apply(DockerProvider(), spec(), tmp_path, runner=run)
    assert terraform.destroy("loopsmith-sbx-p1-f2", tmp_path, runner=run) is True
    assert run.subcommands() == ["init", "apply", "destroy"]  # already initialised: no second init
    assert run.calls[-1]["argv"][1:] == ["destroy", "-auto-approve", "-input=false", "-no-color"]
    assert not d.exists()


def test_destroy_inits_when_the_working_dir_was_lost(tmp_path):
    run = FakeRunner()
    d = terraform.apply(DockerProvider(), spec(), tmp_path, runner=run)
    (d / ".terraform").rmdir()
    terraform.destroy("loopsmith-sbx-p1-f2", tmp_path, runner=run)
    assert run.subcommands() == ["init", "apply", "init", "destroy"]


def test_destroy_without_state_is_a_no_op(tmp_path):
    run = FakeRunner()
    assert terraform.destroy("never-created", tmp_path, runner=run) is False
    assert run.calls == []


def test_failed_destroy_keeps_the_state(tmp_path):
    ok = FakeRunner()
    d = terraform.apply(DockerProvider(), spec(), tmp_path, runner=ok)
    with pytest.raises(SandboxError, match="terraform destroy failed"):
        terraform.destroy("loopsmith-sbx-p1-f2", tmp_path, runner=FakeRunner(fail={"destroy": (1, "busy")}))
    assert (d / "main.tf.json").exists()


@pytest.mark.parametrize("bad", ["", "../escape", "a/b", ".hidden", "x" * 200])
def test_invalid_names_are_rejected(tmp_path, bad):
    with pytest.raises(SandboxError, match="invalid sandbox name"):
        terraform.destroy(bad, tmp_path, runner=FakeRunner())


def test_cli_config_and_sources():
    tf = {"terraform": {"required_providers": {"docker": {"source": "kreuzwerker/docker"},
                                               "x": {"source": "example.com/acme/x"}}}}
    assert terraform._sources(tf) == ["example.com/acme/x", "registry.terraform.io/kreuzwerker/docker"]
    assert terraform._sources({}) == []


def test_subprocess_runner_reports_output_and_timeouts(tmp_path):
    code, out = terraform.subprocess_runner(["sh", "-c", "echo out; echo err >&2; exit 3"], tmp_path, {}, 10)
    assert code == 3 and "out" in out and "err" in out
    with pytest.raises(TimeoutError):
        terraform.subprocess_runner(["sleep", "5"], tmp_path, {}, 1)


def test_the_lock_file_of_the_first_init_is_given_to_every_new_sandbox(tmp_path):
    """Without a lock file terraform unpacks the provider again, into the cache other sandboxes are running from."""
    seen = []

    def run(argv, cwd, env, timeout):
        if argv[1] == "init":
            lock = cwd / terraform.LOCK_FILE
            seen.append(lock.read_text() if lock.exists() else None)
            if lock.exists() and lock.read_text() == "stale":
                return 1, "checksum mismatch"
            lock.write_text("checksums")
        return 0, ""

    for n in ("a", "b"):
        terraform.apply(DockerProvider(), spec(n), tmp_path / "state", runner=run)
    assert seen == [None, "checksums"]
    (kept,) = (tmp_path / "data" / "terraform").glob("providers-*.lock.hcl")
    kept.write_text("stale")  # the cache holds another provider now: installed afresh, and that lock file is kept
    terraform.apply(DockerProvider(), spec("c"), tmp_path / "state", runner=run)
    assert seen[2:] == ["stale", None] and kept.read_text() == "checksums"
