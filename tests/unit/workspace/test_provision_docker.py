"""Docker provider: Terraform rendering, exec/snapshot/images against a fake client, and the registry. No Docker."""
from types import SimpleNamespace

import pytest
from docker import errors

from app.workspace import provision
from app.workspace.provision import SandboxError, SandboxSpec
from app.workspace.provision.docker import PROVIDER_SOURCE, PROVIDER_VERSION, DockerProvider, size_mb


def _container(tf):
    return tf["resource"]["docker_container"]["sandbox"]


def spec(**kw):
    base = dict(name="loopsmith-sbx-p1-f2", image="loopsmith-sandbox:3",
                mounts=[{"type": "volume", "source": "loopsmith-data", "target": "/workspace",
                         "subpath": "projects/p1/features/f2"}],
                labels={"loopsmith.project": "p1", "loopsmith.feature": "f2"}, env={"CI": "1", "TERM": "dumb"})
    base.update(kw)
    return SandboxSpec(**base)


def test_render_pins_the_provider_and_keeps_the_container_running():
    tf = DockerProvider().render(spec())
    assert tf["terraform"]["required_providers"]["docker"] == {"source": PROVIDER_SOURCE, "version": PROVIDER_VERSION}
    assert tf["provider"] == {"docker": {}}
    c = _container(tf)
    assert c["name"] == "loopsmith-sbx-p1-f2"
    assert c["image"] == "loopsmith-sandbox:3"
    assert c["must_run"] is True and c["init"] is True
    assert c["working_dir"] == "/workspace"
    assert "command" not in c  # the image's CMD starts the desktop


def test_render_volume_mount_with_subpath_is_read_write():
    (m,) = _container(DockerProvider().render(spec()))["mounts"]
    assert m == {"type": "volume", "source": "loopsmith-data", "target": "/workspace",
                 "volume_options": [{"subpath": "projects/p1/features/f2"}]}
    assert "read_only" not in m


def test_render_bind_mount_and_read_only_only_when_asked():
    mounts = [{"type": "bind", "source": "/data/projects/p1/clone", "target": "/workspace"},
              {"type": "bind", "source": "/data/cache", "target": "/cache", "read_only": True}]
    rendered = _container(DockerProvider().render(spec(mounts=mounts)))["mounts"]
    assert rendered == [{"type": "bind", "source": "/data/projects/p1/clone", "target": "/workspace"},
                        {"type": "bind", "source": "/data/cache", "target": "/cache", "read_only": True}]


def test_render_rejects_subpath_on_bind_and_unknown_types():
    with pytest.raises(SandboxError):
        DockerProvider().render(spec(mounts=[{"type": "bind", "source": "/x", "target": "/w", "subpath": "a"}]))
    with pytest.raises(SandboxError):
        DockerProvider().render(spec(mounts=[{"type": "tmpfs", "source": "", "target": "/w"}]))


def test_render_labels_and_env_are_sorted_and_stable():
    c = _container(DockerProvider().render(spec(env={"Z": "1", "A": "x=y"})))
    assert c["env"] == ["A=x=y", "Z=1"]
    assert c["labels"] == [{"label": "loopsmith.feature", "value": "f2"}, {"label": "loopsmith.project", "value": "p1"}]


def test_render_limits():
    c = _container(DockerProvider().render(spec(cpus=1.5, memory="6g", shm_size="256m", hostname="sandbox")))
    assert c["cpus"] == "1.5" and c["memory"] == 6144 and c["shm_size"] == 256 and c["hostname"] == "sandbox"
    bare = _container(DockerProvider().render(spec(init=False)))
    assert bare["init"] is False
    assert not {"cpus", "memory", "shm_size", "hostname"} & set(bare)


@pytest.mark.parametrize("size,mb", [("6g", 6144), ("512m", 512), ("512MB", 512), ("1.5G", 1536),
                                     ("2097152k", 2048), ("1073741824", 1024)])
def test_size_mb(size, mb):
    assert size_mb(size) == mb


def test_size_mb_rejects_garbage():
    with pytest.raises(SandboxError):
        size_mb("lots")


# ---- SDK side ----------------------------------------------------------------------------------------------------

class ExecResult:
    def __init__(self, code, output):
        self.exit_code, self.output = code, output


class FakeImage:
    def __init__(self, id_, tags):
        self.id, self.tags = id_, tags


class FakeContainer:
    def __init__(self, status="running", code=0, output=b"ok"):
        self.status, self.code, self.output = status, code, output
        self.calls, self.commits = [], []

    def exec_run(self, cmd, workdir=None, environment=None):
        self.calls.append((cmd, workdir, environment))
        return ExecResult(self.code, self.output)

    def commit(self, repository, tag):
        self.commits.append((repository, tag))
        return FakeImage("sha256:abc", [f"{repository}:{tag}"])


class FakeContainers:
    def __init__(self, items):
        self.items = items

    def get(self, name):
        if name not in self.items:
            raise errors.NotFound(name)
        return self.items[name]


class FakeImages:
    def __init__(self, images):
        self.images, self.removed, self.asked = images, [], []

    def get(self, tag):
        if not any(tag in i.tags for i in self.images):
            raise errors.ImageNotFound(tag)

    def remove(self, tag, force=False):
        self.get(tag)
        self.removed.append(tag)

    def listed(self, filters):
        """The API's one request: what matches the filter, untagged images with RepoTags None."""
        self.asked.append(filters)
        return [{"Id": i.id, "RepoTags": i.tags or None} for i in self.images]


class FakeClient:
    def __init__(self, containers=None, images=()):
        self.containers = FakeContainers(containers or {})
        self.images = FakeImages(list(images))
        self.api = SimpleNamespace(images=self.images.listed)  # client.images.list() would inspect every image


def provider(**kw):
    client = FakeClient(**kw)
    return DockerProvider(client_factory=lambda: client), client


def test_exec_wraps_in_timeout_and_decodes():
    c = FakeContainer(output=b"hello \xff")
    p, _ = provider(containers={"sbx": c})
    code, out = p.exec("sbx", ["bash", "-lc", "make"], workdir="/workspace", env={"CI": "1"}, timeout=30)
    assert code == 0 and out.startswith("hello ")
    assert c.calls == [(["timeout", "-k", "5", "30", "bash", "-lc", "make"], "/workspace", {"CI": "1"})]


def test_exec_without_timeout_and_timed_out_note():
    c = FakeContainer(code=124, output=b"")
    p, _ = provider(containers={"sbx": c})
    assert p.exec("sbx", ["true"])[0] == 124
    assert c.calls[0][0] == ["true"]
    assert "timed out after 5s" in p.exec("sbx", ["sleep", "9"], timeout=5)[1]


def test_exec_missing_or_stopped_sandbox():
    p, _ = provider(containers={"stopped": FakeContainer(status="exited")})
    with pytest.raises(SandboxError, match="does not exist"):
        p.exec("nope", ["true"])
    with pytest.raises(SandboxError, match="not running"):
        p.exec("stopped", ["true"])


def test_snapshot_commits_with_repo_and_tag():
    c = FakeContainer()
    p, _ = provider(containers={"sbx": c})
    assert p.snapshot("sbx", "localhost:5000/loopsmith-env-p1:abc") == "sha256:abc"
    assert p.snapshot("sbx", "loopsmith-env-p1") == "sha256:abc"
    assert c.commits == [("localhost:5000/loopsmith-env-p1", "abc"), ("loopsmith-env-p1", "latest")]
    assert p.snapshot("gone", "x:1") is None


def test_images():
    p, client = provider(images=[FakeImage("1", ["loopsmith-env-p1:a", "loopsmith-env-p1:b"]),
                                 FakeImage("2", ["other:1"]), FakeImage("3", [])])
    assert p.image_exists("loopsmith-env-p1:a") and not p.image_exists("loopsmith-env-p1:zzz")
    assert p.list_images("loopsmith-env-") == ["loopsmith-env-p1:a", "loopsmith-env-p1:b"]
    assert client.images.asked == [{"reference": "loopsmith-env-*"}]
    p.remove_image("other:1")
    p.remove_image("missing:1")  # no error
    assert client.images.removed == ["other:1"]


# ---- registry ----------------------------------------------------------------------------------------------------

def test_registry_returns_the_docker_provider():
    assert provision.names() == ["docker"]
    assert isinstance(provision.get("docker"), DockerProvider)
    assert provision.get() is provision.get("docker")  # default from the SANDBOX_PROVIDER setting, one instance


def test_registry_unknown_provider():
    with pytest.raises(SandboxError, match="unknown sandbox provider"):
        provision.get("kubernetes")
