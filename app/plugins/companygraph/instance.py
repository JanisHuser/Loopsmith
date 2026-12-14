"""Where the instance is: a folder of the project (default: the project itself), a folder on this machine, or a git
repository, which is cloned into Loopsmith's data folder and fetched again at every import."""
import hashlib
import shutil
import tempfile
from pathlib import Path

from app.core import config
from app.workspace import github


def _cache(url: str) -> Path:
    return config.DATA_DIR / "plugin-data" / "companygraph" / hashlib.sha256(url.encode()).hexdigest()[:16]


def _is_url(where: str) -> bool:
    return where.startswith("https://")


def refresh(where: str) -> None:
    """Fetch a remote instance. The copy from before stays in use until the new one is complete."""
    if not _is_url(where):
        return
    dest = _cache(where)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(dir=dest.parent))
    try:
        github.clone(where, tmp / "repo")
        shutil.rmtree(dest, ignore_errors=True)
        (tmp / "repo").rename(dest)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def locate(where: str, workspace: Path) -> Path | None:
    """The folder that holds the instance's model/, None when there is none (or it was not fetched yet)."""
    root = _cache(where) if _is_url(where) else workspace / where  # an absolute path stays one
    return root if (root / "model").is_dir() else None
