"""Files uploaded to a project's chats. Any kind of file is accepted. They form one pool per project, stored in the
project's repo under .loopsmith/sessions/files/, so they travel with the chats on GitHub.

A chat message links files by name (`files`: [{name, size, type}]): the ones the user attached to it, and every
uploaded file the text names as #name (@name addresses an agent), so a file uploaded once can be linked again in
any chat. The model sees the linked files as a note after the message's text: small text files are quoted in full,
every other file is named by its path so the agent can open it with read_file.
"""
import mimetypes
import re
from pathlib import Path

from ..core import store

FILES = f"{store.LS}/sessions/files"
MAX_BYTES = 50 * 1024 * 1024  # per file; the files are committed to the project's repo
INLINE_BYTES = 20_000  # text files up to this size are quoted in the model's message


def _dir(pid: str) -> Path:
    return store.workspace(pid) / FILES


def safe_name(name: str) -> str:
    """A plain file name: no folders, no leading dots, no control or path characters."""
    base = re.split(r"[\\/]", name or "")[-1].strip()
    base = re.sub(r"[\x00-\x1f<>:\"|?*]", "_", base).lstrip(".").strip()
    return base[:150] or "file"


def _unique(d: Path, name: str) -> str:
    if not (d / name).exists():
        return name
    stem, dot, ext = name.rpartition(".") if "." in name else (name, "", "")
    for n in range(2, 10_000):
        cand = f"{stem} ({n}){dot}{ext}"
        if not (d / cand).exists():
            return cand
    raise ValueError("too many files with this name")


def _meta(f: Path) -> dict:
    st = f.stat()
    return {"name": f.name, "size": st.st_size, "type": mimetypes.guess_type(f.name)[0] or "",
            "uploaded": round(st.st_mtime, 1)}


def save(pid: str, name: str, data: bytes) -> dict:
    """Store an uploaded file; a name that is taken gets a number. Returns its {name, size, type, uploaded}."""
    store.load(pid)  # no such project: FileNotFoundError
    if len(data) > MAX_BYTES:
        raise ValueError(f"the file is larger than {MAX_BYTES // (1024 * 1024)} MB")
    d = _dir(pid)
    d.mkdir(parents=True, exist_ok=True)
    f = d / _unique(d, safe_name(name))
    f.write_bytes(data)
    return _meta(f)


def list_(pid: str) -> list[dict]:
    """Every uploaded file, newest first."""
    d = _dir(pid)
    rows = [_meta(f) for f in d.iterdir() if f.is_file()] if d.is_dir() else []
    return sorted(rows, key=lambda r: (-r["uploaded"], r["name"]))


def path(pid: str, name: str) -> Path:
    """The stored file; FileNotFoundError when there is no uploaded file of that name."""
    d = _dir(pid).resolve()
    f = (d / name).resolve()
    if f.parent != d or not f.is_file():
        raise FileNotFoundError(f"no uploaded file named {name}")
    return f


MARK = "#"  # links an uploaded file in a message: #spec.md


def mentioned(pid: str, text: str) -> list[str]:
    """Uploaded files the text names as #name (longest names first, so "#a b.txt" is not read as "#a")."""
    if MARK not in text:
        return []
    found, rest = [], text
    for name in sorted((r["name"] for r in list_(pid)), key=len, reverse=True):
        if f"{MARK}{name}" in rest:
            found.append(name)
            rest = rest.replace(f"{MARK}{name}", " ")
    return sorted(found, key=lambda n: text.index(f"{MARK}{n}"))


def attach(pid: str, names: list[str], text: str = "") -> list[dict]:
    """The files a message links: the given names (each must be an uploaded file) and the ones its text names."""
    out = []
    for n in dict.fromkeys([*names, *mentioned(pid, text)]):
        try:
            out.append(_meta(path(pid, n)))
        except FileNotFoundError as e:
            raise ValueError(str(e)) from None
    return out


def _is_text(data: bytes) -> bool:
    if b"\x00" in data[:8192]:
        return False
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return True


def note(pid: str, files: list[dict]) -> str:
    """What the model reads about a message's linked files."""
    if not files:
        return ""
    out = ["", "", "=== LINKED FILES (uploaded by the user) ==="]
    for meta in files:
        rel = f"{FILES}/{meta['name']}"
        try:
            f = path(pid, meta["name"])
        except FileNotFoundError:
            out.append(f"- {rel} (no longer available)")
            continue
        size = f.stat().st_size
        data = f.read_bytes() if size <= INLINE_BYTES else b""
        if data and _is_text(data):
            out.append(f"--- {rel} ({size} bytes) ---\n{data.decode('utf-8')}\n--- end of {meta['name']} ---")
        else:
            kind = meta.get("type") or "binary or large file"
            out.append(f"- {rel} ({size} bytes, {kind}); open it with read_file if you need its content")
    return "\n".join(out)
