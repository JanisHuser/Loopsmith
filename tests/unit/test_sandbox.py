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
