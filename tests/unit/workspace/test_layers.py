"""app/workspace/layers.py: the code of a system's stubs against the layers of its file."""
from app.workspace import layers

LINES = ["api", "domain", "storage, files"]


def write(ws, **files):
    for name, text in files.items():
        f = ws / (name.replace("__", "/") + ".py")
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text)


def test_a_file_imports_from_its_own_layer_and_those_below(tmp_path):
    write(tmp_path, src__app__api__routes="from ..domain.scale import scale\nimport os\nimport domain_events\n",
          src__app__domain__scale="from app.storage import recipes\nfrom ..files import disk\n",
          src__app__storage__recipes="from app.files import disk\n", src__app__files__disk="")
    files = [f"src/app/{x}.py" for x in ("api/routes", "domain/scale", "storage/recipes", "files/disk")]
    assert layers.problems(files, tmp_path, LINES) == []


def test_an_import_from_a_layer_above_is_named_with_both_layers(tmp_path):
    write(tmp_path, app__api__routes="def add(): ...\n", app__domain__scale="from app.api.routes import add\n",
          app__storage__recipes="from ..domain import scale\n")
    up, too = layers.problems(["app/domain/scale.py", "app/storage/recipes.py"], tmp_path, LINES)
    assert up.startswith("app/domain/scale.py (layer domain) imports app.api.routes.add from the layer api above it")
    assert too.startswith("app/storage/recipes.py (layer storage, files) imports app.domain.scale from the layer dom")


def test_a_stub_outside_every_layer_is_named_with_the_layers(tmp_path):
    write(tmp_path, app__helpers="x = 1\n", app__domain="x = 1\n")
    (one,) = layers.problems(["app/helpers.py", "app/domain.py"], tmp_path, LINES)  # a module may be a layer too
    assert one.startswith("app/helpers.py is in no layer of its system") and "api; domain; storage, files" in one
    assert layers.problems(["app/helpers.py"], tmp_path, []) == []  # a system without layers has no such rule
