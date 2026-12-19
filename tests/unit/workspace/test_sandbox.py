"""Sandbox image handling: use a local image, pull a registry image, build otherwise. No Docker needed."""
import pytest

from app.workspace import sandbox


class FakeImages:
    def __init__(self, local=(), pullable=(), build_fails=False):
        self.local, self.pullable, self.build_fails = set(local), set(pullable), build_fails
        self.pulled, self.built = [], []

    def get(self, name):
        if name not in self.local:
            raise LookupError(name)

    def pull(self, name):
        if name not in self.pullable:
            raise RuntimeError("pull denied")
        self.pulled.append(name)
        self.local.add(name)

    def build(self, path, tag, **_):
        if self.build_fails:
            raise RuntimeError("build broke")
        self.built.append(tag)
        self.local.add(tag)


class FakeClient:
    def __init__(self, images):
        self.images = images


@pytest.fixture
def images(monkeypatch):
    def use(image, **kw):
        monkeypatch.setenv("SANDBOX_IMAGE", image)
        fake = FakeImages(**kw)
        monkeypatch.setattr(sandbox, "_docker", lambda: FakeClient(fake))
        return fake
    return use


@pytest.mark.parametrize("image,expected", [
    ("ghcr.io/owner/loopsmith-sandbox:latest", True),
    ("localhost:5000/loopsmith-sandbox", True),
    ("registry:5000/sandbox:1", True),
    ("loopsmith-sandbox:3", False),
    ("someone/loopsmith-sandbox:3", False),
])
def test_from_registry(image, expected):
    assert sandbox._from_registry(image) is expected


def test_local_image_is_used_as_is(images):
    fake = images("loopsmith-sandbox:3", local={"loopsmith-sandbox:3"})
    sandbox.ensure_image()
    assert fake.pulled == [] and fake.built == []
    assert sandbox.IMAGE_STATE["status"] == "ready"


def test_registry_image_is_pulled(images):
    name = "ghcr.io/owner/loopsmith-sandbox:latest"
    fake = images(name, pullable={name})
    sandbox.ensure_image()
    assert fake.pulled == [name] and fake.built == []
    assert sandbox.IMAGE_STATE["status"] == "ready"


def test_failed_pull_falls_back_to_build(images):
    name = "ghcr.io/owner/loopsmith-sandbox:latest"
    fake = images(name)
    sandbox.ensure_image()
    assert fake.built == [name]
    assert sandbox.IMAGE_STATE["status"] == "ready"


def test_local_tag_is_built_never_pulled(images):
    fake = images("loopsmith-sandbox:3", pullable={"loopsmith-sandbox:3"})
    sandbox.ensure_image()
    assert fake.pulled == [] and fake.built == ["loopsmith-sandbox:3"]


def test_build_failure_is_reported(images):
    images("loopsmith-sandbox:3", build_fails=True)
    with pytest.raises(sandbox.SandboxError, match="build broke"):
        sandbox.ensure_image()
    assert sandbox.IMAGE_STATE["status"] == "error"


# ---- creating sandboxes: Terraform or the Docker SDK, playbooks, the provisioned image ------------------------------

class FakeContainer:
    def __init__(self, name, labels, image, home):
        self.name, self.labels, self.image, self.status, self.home = name, labels, image, "created", home
        self.removed, self.ran = False, []

    def start(self):
        self.status = "running"

    def remove(self, force=False):
        self.removed = True
        self.home.pop(self.name, None)

    def exec_run(self, cmd, **_):
        self.ran.append(cmd)
        return type("R", (), {"exit_code": 0, "output": b""})()


class FakeContainers:
    def __init__(self):
        self.by_name = {}

    def get(self, name):
        import docker
        if name not in self.by_name:
            raise docker.errors.NotFound(name)
        return self.by_name[name]

    def create(self, image, name, labels, **_):
        self.by_name[name] = FakeContainer(name, labels, image, self.by_name)

    def list(self, all=False, filters=None):
        return list(self.by_name.values())


class FakeProvider:
    def __init__(self, containers, exec_code=0):
        self.containers, self.exec_code = containers, exec_code
        self.images, self.execs, self.removed = set(), [], []

    def exec(self, name, argv, workdir=None, env=None, timeout=None):
        self.execs.append((name, argv[-1]))
        return self.exec_code, "ok"

    def snapshot(self, name, tag):
        self.images.add(tag)
        return "sha256:x"

    def image_exists(self, tag):
        return tag in self.images

    def remove_image(self, tag):
        self.removed.append(tag)
        self.images.discard(tag)

    def list_images(self, prefix):
        return sorted(t for t in self.images if t.startswith(prefix))


@pytest.fixture
def box(tmp_path, monkeypatch):
    """A project with playbooks; Docker and the provider are fakes, terraform is not installed."""
    from app.core import store
    from app.workspace import playbooks, provision
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path)
    ws = tmp_path / "p1" / "workspace"
    for k in ("base", "dev"):
        playbooks.playbook_paths(ws)[k].parent.mkdir(parents=True, exist_ok=True)
        playbooks.playbook_paths(ws)[k].write_text(f"- hosts: localhost\n  connection: local\n# {k}\n")
    containers = FakeContainers()
    fake = FakeProvider(containers)
    monkeypatch.setattr(sandbox, "_docker", lambda: type("C", (), {"containers": containers})())
    monkeypatch.setattr(sandbox, "ensure_image", lambda: None)
    monkeypatch.setattr(provision, "get", lambda name=None: fake)
    monkeypatch.setattr(sandbox, "uses_terraform", lambda: False)
    monkeypatch.setattr(sandbox, "DATA_HOST_PATH", "/data")
    monkeypatch.setattr(store, "emit", lambda *a, **k: None)
    return ws, containers, fake


def test_the_first_sandbox_applies_the_playbooks_and_caches_the_image(box):
    _ws, _containers, fake = box
    c = sandbox.ensure("p1")
    tag = c.labels["loopsmith.env"]
    assert tag.startswith("loopsmith-env/p1:dev-") and c.image == sandbox.config.SANDBOX_IMAGE
    assert fake.execs == [("loopsmith-sbx-p1", sandbox.playbooks.apply_command(("base", "dev")))]
    assert fake.images == {tag} and c.status == "running"
    sandbox.reset("p1")
    c2 = sandbox.ensure("p1")  # a new container starts from the cached image, no Ansible run
    assert c2.image == tag and len(fake.execs) == 1


def test_changed_playbooks_replace_the_sandbox_and_prune_the_old_image(box):
    ws, _containers, fake = box
    old = sandbox.ensure("p1")
    (ws / "ansible" / "dev.yml").write_text("- hosts: localhost\n  connection: local\n# more\n")
    new = sandbox.ensure("p1")
    assert old.removed and new is not old and new.labels["loopsmith.env"] != old.labels["loopsmith.env"]
    assert fake.images == {new.labels["loopsmith.env"]} and old.labels["loopsmith.env"] in fake.removed


def test_failed_playbooks_are_not_run_again_until_they_change(box):
    ws, _containers, fake = box
    fake.exec_code = 2
    c = sandbox.ensure("p1")
    tag = c.labels["loopsmith.env"]
    assert c.status == "running" and fake.images == {sandbox.playbooks.failed_tag(tag)}  # never as the good image
    # the sandbox remembers it, so a run that fails there can say the playbooks are why
    assert sandbox.PROVISION_NOTE in fake.execs[-1][1] and "failed (exit 2)" in fake.execs[-1][1]
    runs = len(fake.execs)
    sandbox.reset("p1")
    again = sandbox.ensure("p1")  # a leaf's next sandbox: from where they stopped, no Ansible run
    assert again.image == sandbox.playbooks.failed_tag(tag) and len(fake.execs) == runs
    fake.exec_code = 0
    (ws / "ansible" / "dev.yml").write_text("- hosts: localhost\n  connection: local\n# fixed by DevOps\n")
    fixed = sandbox.ensure("p1")  # changed playbooks: they run, are cached, and the failed image goes
    assert fixed.image == sandbox.config.SANDBOX_IMAGE and len(fake.execs) == runs + 1
    assert fake.images == {fixed.labels["loopsmith.env"]} and sandbox.playbooks.failed_tag(tag) in fake.removed


def test_a_leaf_with_broken_playbooks_does_not_evict_the_features_image(box):
    """The recipe manager: TKT-11's clone had a broken base.yml. Its failed image and the feature's good one replaced
    each other, and every new sandbox of either ran the playbooks again."""
    ws, _containers, fake = box
    leaf = ws.parent / "features" / "F0" / "leaves" / "TKT-11" / "workspace"
    (leaf / "ansible").mkdir(parents=True)
    for k in ("base", "dev"):
        (leaf / "ansible" / f"{k}.yml").write_text((ws / "ansible" / f"{k}.yml").read_text())
    (leaf / "ansible" / "base.yml").write_text("- hosts: localhost\n  connection: local\n# broken by a leaf\n")
    good = sandbox.ensure("p1").labels["loopsmith.env"]
    fake.exec_code = 2
    bad = sandbox.ensure("p1", "F0.TKT-11").labels["loopsmith.env"]
    assert fake.images == {good, sandbox.playbooks.failed_tag(bad)}  # both kept
    runs = len(fake.execs)
    sandbox.reset("p1")
    sandbox.reset("p1", "F0.TKT-11")
    assert sandbox.ensure("p1").image == good and sandbox.ensure("p1", "F0.TKT-11").image.endswith("-failed")
    assert len(fake.execs) == runs  # no playbook ran again
    import shutil
    shutil.rmtree(leaf.parent)  # the leaf is closed: its image is no longer in use
    fake.exec_code = 0
    (ws / "ansible" / "dev.yml").write_text("- hosts: localhost\n  connection: local\n# changed\n")
    sandbox.reset("p1")
    now = sandbox.ensure("p1").labels["loopsmith.env"]
    assert fake.images == {now}


def test_the_prod_profile_has_its_own_sandbox_once_prod_yml_exists(box):
    ws, _containers, fake = box
    with sandbox.profile("prod"):
        assert sandbox.ensure("p1").name == "loopsmith-sbx-p1"  # no prod.yml: the dev sandbox stands in
    (ws / "ansible" / "prod.yml").write_text("- hosts: localhost\n  connection: local\n# prod\n")
    with sandbox.profile("prod"):
        c = sandbox.ensure("p1")
    assert c.name == "loopsmith-sbx-p1-prod" and c.labels["loopsmith.env"].startswith("loopsmith-env/p1:prod-")
    assert fake.execs[-1] == (c.name, sandbox.playbooks.apply_command(("base", "prod")))
    with pytest.raises(ValueError), sandbox.profile("staging"):
        pass


def test_with_terraform_the_sandbox_is_applied_and_destroyed_through_its_state(box, monkeypatch):
    _ws, containers, _fake = box
    calls = []

    def apply(provider, spec, root):
        calls.append(("apply", spec.name, spec.image))
        (root / spec.name).mkdir(parents=True, exist_ok=True)
        (root / spec.name / sandbox.tf.CONFIG_FILE).write_text("{}")
        containers.create(spec.image, spec.name, spec.labels)

    monkeypatch.setattr(sandbox, "uses_terraform", lambda: True)
    monkeypatch.setattr(sandbox.tf, "apply", apply)
    monkeypatch.setattr(sandbox.tf, "destroy", lambda name, root: calls.append(("destroy", name)))
    sandbox.ensure("p1", "F1")
    assert calls == [("apply", "loopsmith-sbx-p1-f1", sandbox.config.SANDBOX_IMAGE)]
    s = sandbox.spec("p1", "F1", "dev", "img", "tag")
    assert s.mounts == [{"type": "bind", "source": "/data/projects/p1/features/F1/workspace", "target": "/workspace"}]
    sandbox.reset("p1", "F1")
    assert ("destroy", "loopsmith-sbx-p1-f1") in calls


def test_reset_with_images_drops_the_provisioned_images(box):
    _ws, _containers, fake = box
    tag = sandbox.ensure("p1").labels["loopsmith.env"]
    sandbox.reset("p1", images=True)
    assert tag in fake.removed and fake.images == set()


def test_reset_can_throw_away_only_the_prod_sandbox(box):
    ws, _containers, _fake = box
    (ws / "ansible" / "prod.yml").write_text("- hosts: localhost\n  connection: local\n# prod\n")
    dev = sandbox.ensure("p1")
    with sandbox.profile("prod"):
        prod = sandbox.ensure("p1")
    sandbox.reset("p1", profiles=("prod",))
    assert prod.removed and not dev.removed


def test_a_prod_sandbox_lives_for_one_use(box):
    from app.workspace import leases
    ws, containers, _fake = box
    (ws / "ansible" / "prod.yml").write_text("- hosts: localhost\n  connection: local\n# prod\n")
    leases._boxes.clear()
    with sandbox.profile("prod"):
        old = sandbox.ensure("p1")  # left from before: the use starts without it
    with sandbox.fresh_prod(ws):
        assert old.removed and "loopsmith-sbx-p1-prod" not in containers.by_name
        c = sandbox.ensure("p1")
        assert c.name == "loopsmith-sbx-p1-prod"
        assert [h["label"] for r in leases.snapshot("p1") for h in r["holders"]] == ["run gate"]
    assert c.removed and "loopsmith-sbx-p1-prod" not in containers.by_name
    assert all(not r["holders"] for r in leases.snapshot("p1"))
    leases._boxes.clear()


def test_without_prod_yml_the_dev_sandbox_stands_in_and_is_kept(box):
    ws, _containers, _fake = box
    with sandbox.fresh_prod(ws):
        c = sandbox.ensure("p1")
    assert c.name == "loopsmith-sbx-p1" and not c.removed


# ---- the console and ports inside a sandbox --------------------------------------------------------------------------

def test_terminal_output_is_shown_as_plain_text():
    raw = ("Script started on 2026-12-13 17:00:00+00:00 [TERM=\"xterm\"]\r\n\x1b[32mINFO\x1b[0m: up\r\n"
           "10%\r55%\r100%\r\n\x1b]0;title\x07done\r\nScript done on 2026-12-13 17:00:01+00:00\r\n")
    assert sandbox.plain_text(raw) == "INFO: up\n100%\ndone\n"


def test_the_apps_output_is_read_from_a_running_sandbox_only(monkeypatch):
    class C:
        def exec_run(self, cmd, **_):
            assert sandbox.APP_OUTPUT in cmd[-1]
            return type("R", (), {"exit_code": 0, "output": b"hello\r\n"})()

    monkeypatch.setattr(sandbox, "_running", lambda pid, box="", prof="dev": C())
    assert sandbox.app_output("p1", sandbox.DEMO) == "hello\n"

    def gone(*_):
        raise sandbox.SandboxError("sandbox not started")
    monkeypatch.setattr(sandbox, "_running", gone)
    assert sandbox.app_output("p1", sandbox.DEMO) == ""
    with pytest.raises(sandbox.SandboxError):  # never makes a sandbox for a console command
        sandbox.run_in_running("p1", "ls", 5, sandbox.DEMO)


def test_listing_the_sandboxes_does_not_list_images(box, monkeypatch):
    _ws, _containers, fake = box
    sandbox.ensure("p1")
    monkeypatch.setattr(fake, "list_images", lambda prefix: pytest.fail("the page polls this: no image listing"))
    assert [b["name"] for b in sandbox.boxes("p1")] == ["loopsmith-sbx-p1"]


def test_a_sandbox_terraform_cannot_destroy_is_removed_all_the_same(box, monkeypatch, tmp_path):
    _ws, containers, _fake = box
    c = sandbox.ensure("p1")
    state = sandbox.state_root("p1") / c.name
    state.mkdir(parents=True)
    (state / sandbox.tf.CONFIG_FILE).write_text("{}")

    def broken(*_):
        raise sandbox.SandboxError("Required plugins are not installed")
    monkeypatch.setattr(sandbox, "uses_terraform", lambda: True)
    monkeypatch.setattr(sandbox.tf, "destroy", broken)
    sandbox.reset("p1")
    assert c.removed and c.name not in containers.by_name and not state.exists()


class NetContainer:
    name, status = "box", "running"

    def __init__(self, *networks):
        self.attrs = {"NetworkSettings": {"Networks": {n: {} for n in networks}}}

    def reload(self):
        pass


class NetDocker:
    """One container, and networks it can be taken off (not "host")."""
    def __init__(self, container):
        self.container, self.containers, self.networks = container, self, self
        self._net = ""

    def get(self, name):
        self._net = name
        return self.container if name.startswith("loopsmith-sbx") else self

    def disconnect(self, c, force):
        if self._net != "host":
            c.attrs["NetworkSettings"]["Networks"].pop(self._net)


def use_docker(monkeypatch, container):
    client = NetDocker(container)
    monkeypatch.setattr(sandbox, "_docker", lambda: client)


def test_a_sandbox_that_is_cut_off_stays_so_when_it_is_made_again(monkeypatch):
    monkeypatch.setattr(sandbox, "_cut_off", set())
    monkeypatch.setattr(sandbox.playbooks, "env_tag", lambda *a: "")
    monkeypatch.setattr(sandbox, "_current", lambda c, tag: True)
    first = NetContainer("bridge", "other")
    use_docker(monkeypatch, first)
    sandbox.cut_off("p", "attack", "prod")
    assert sandbox._networks(first) == {}
    again = NetContainer("bridge")  # dev: a command changed the playbooks
    use_docker(monkeypatch, again)
    assert sandbox._networks(sandbox.ensure("p", "attack", "dev")) == {}
    sandbox.allow_network("p", "attack")
    fresh = NetContainer("bridge")
    use_docker(monkeypatch, fresh)
    assert sandbox._networks(sandbox.ensure("p", "attack", "dev"))


def test_a_network_that_cannot_be_cut_is_an_error(monkeypatch):
    monkeypatch.setattr(sandbox, "_cut_off", set())
    use_docker(monkeypatch, NetContainer("host"))
    with pytest.raises(sandbox.SandboxError, match="network"):
        sandbox.cut_off("p", "attack", "dev")


def test_the_arena_is_a_workspace_of_its_own():
    for sid, box in (("", "attack"), ("F2", "attack-F2")):
        assert sandbox.arena_box(sid) == box and sandbox.is_arena(box)
        assert sandbox.key_for(sandbox.workspace_dir("p", box)) == ("p", box)
    assert not sandbox.is_arena("F2") and not sandbox.is_arena("")
