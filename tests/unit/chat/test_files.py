import pytest

from app.chat import files
from app.core import store


@pytest.fixture
def project(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    return store.create_project("calc", "a calculator")["id"]


def test_any_file_is_stored_in_the_sessions_files_folder(project):
    meta = files.save(project, "logo.png", b"\x89PNG\x00\x01")
    f = store.workspace(project) / ".loopsmith" / "sessions" / "files" / "logo.png"
    assert f.read_bytes() == b"\x89PNG\x00\x01"
    assert meta["name"] == "logo.png" and meta["size"] == 6 and meta["type"] == "image/png"
    assert files.save(project, "run.exe", b"MZ")["name"] == "run.exe"


def test_names_are_made_safe_and_unique(project):
    assert files.save(project, "../../etc/passwd", b"x")["name"] == "passwd"
    assert files.save(project, "passwd", b"y")["name"] == "passwd (2)"
    assert files.save(project, "a.txt", b"1")["name"] == "a.txt"
    assert files.save(project, "a.txt", b"2")["name"] == "a (2).txt"
    assert files.safe_name(".env") == "env" and files.safe_name("") == "file"
    assert files.safe_name("C:\\Users\\me\\a?.txt") == "a_.txt"


def test_too_large_files_are_refused(project, monkeypatch):
    monkeypatch.setattr(files, "MAX_BYTES", 4)
    with pytest.raises(ValueError, match="larger than"):
        files.save(project, "big.bin", b"12345")


def test_path_stays_inside_the_folder(project):
    files.save(project, "a.txt", b"1")
    assert files.path(project, "a.txt").name == "a.txt"
    for bad in ("../../.loopsmith/requirements.json", "missing.txt", ""):
        with pytest.raises(FileNotFoundError):
            files.path(project, bad)


def test_list_shows_every_upload(project):
    files.save(project, "a.txt", b"1")
    files.save(project, "b.txt", b"22")
    assert sorted((r["name"], r["size"]) for r in files.list_(project)) == [("a.txt", 1), ("b.txt", 2)]


def test_hash_mentions_link_uploaded_files(project):
    files.save(project, "spec.md", b"x")
    files.save(project, "my notes.txt", b"y")
    files.save(project, "my", b"z")
    assert files.mentioned(project, "see #my notes.txt and #spec.md, not #other") == ["my notes.txt", "spec.md"]
    assert files.mentioned(project, "@spec.md addresses an agent, not a file") == []
    linked = files.attach(project, ["spec.md"], "and #my notes.txt")
    assert [m["name"] for m in linked] == ["spec.md", "my notes.txt"]
    with pytest.raises(ValueError, match="no uploaded file named nope"):
        files.attach(project, ["nope"])


def test_the_model_reads_small_text_files_and_gets_paths_for_the_rest(project, monkeypatch):
    monkeypatch.setattr(files, "INLINE_BYTES", 50)
    small = files.save(project, "spec.md", b"# Spec\nadd numbers")
    blob = files.save(project, "pic.png", b"\x89PNG\x00")
    big = files.save(project, "log.txt", b"x" * 100)
    note = files.note(project, [small, blob, big, {"name": "gone.txt"}])
    assert "--- .loopsmith/sessions/files/spec.md (18 bytes) ---\n# Spec\nadd numbers" in note
    assert "- .loopsmith/sessions/files/pic.png (5 bytes, image/png); open it with read_file" in note
    assert "- .loopsmith/sessions/files/log.txt (100 bytes, text/plain)" in note and "xxxx" not in note
    assert "gone.txt (no longer available)" in note
    assert files.note(project, []) == ""
