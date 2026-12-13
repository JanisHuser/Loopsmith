"""Create and destroy sandboxes with Terraform.

Each sandbox has its own state directory `<state_root>/<name>/` holding the provider's rendered `main.tf.json` and
Terraform's state. `apply` writes the config, runs `terraform init` and `terraform apply`; `destroy` runs
`terraform destroy` and removes the directory.

Downloaded providers are shared through TF_PLUGIN_CACHE_DIR (`<data>/terraform/plugin-cache`). Terraform only uses a
cached provider whose checksum is in the directory's lock file; without one it unpacks the provider into the cache
again, under the running Terraform of another sandbox ("text file busy", "does not match any of the checksums"). So the
lock file of the first init is kept beside the cache and given to every new state directory. If
LOOPSMITH_TERRAFORM_MIRROR names a provider filesystem mirror (the Loopsmith image ships one), the providers a config
needs are installed from it only, so init works offline. A TF_CLI_CONFIG_FILE set by the user wins over that.

The terraform binary is the TERRAFORM_BIN setting. Commands go through a runner (`subprocess_runner` by default)
that tests replace, so no terraform binary is needed to test this module.
"""
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ...core import config
from .base import Provider, SandboxError, SandboxSpec

# (argv, cwd, env, timeout seconds) -> (exit code, combined output); raises TimeoutError / FileNotFoundError
Runner = Callable[[list[str], Path, dict[str, str], int], tuple[int, str]]

CONFIG_FILE = "main.tf.json"
LOCK_FILE = ".terraform.lock.hcl"
MIRROR_ENV = "LOOPSMITH_TERRAFORM_MIRROR"
INIT_TIMEOUT = 300
APPLY_TIMEOUT = 600
TAIL = 2000
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")
_init_lock = threading.Lock()  # the plugin cache is not safe for concurrent inits


def subprocess_runner(argv: list[str], cwd: Path, env: dict[str, str], timeout: int) -> tuple[int, str]:
    try:
        res = subprocess.run(argv, cwd=cwd, env=env, timeout=timeout, capture_output=True, text=True, check=False)
    except subprocess.TimeoutExpired as e:
        raise TimeoutError(f"{' '.join(argv[:2])} timed out after {timeout}s") from e
    return res.returncode, (res.stdout or "") + (res.stderr or "")


def state_dir(name: str, state_root: Path) -> Path:
    if not _NAME.fullmatch(name):
        raise SandboxError(f"invalid sandbox name {name!r}")
    return Path(state_root) / name


def plugin_cache_dir() -> Path:
    return config.DATA_DIR / "terraform" / "plugin-cache"


def _sources(tf: dict[str, Any]) -> list[str]:
    """Fully qualified sources of the providers a config requires (registry.terraform.io/<ns>/<type>)."""
    req = tf.get("terraform", {}).get("required_providers", {})
    out = []
    for p in req.values():
        src = p["source"] if isinstance(p, dict) else str(p)
        out.append(src if src.count("/") == 2 else f"registry.terraform.io/{src}")
    return sorted(out)


def cli_config(mirror: str, sources: list[str]) -> str:
    """A CLI config that installs `sources` from the filesystem mirror only, everything else directly."""
    quoted = ", ".join(json.dumps(s) for s in sources)
    return (f"provider_installation {{\n"
            f"  filesystem_mirror {{\n    path    = {json.dumps(mirror)}\n    include = [{quoted}]\n  }}\n"
            f"  direct {{\n    exclude = [{quoted}]\n  }}\n}}\n")


def _env(directory: Path) -> dict[str, str]:
    cache = plugin_cache_dir()
    cache.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "TF_IN_AUTOMATION": "1", "TF_INPUT": "0", "CHECKPOINT_DISABLE": "1",
           "TF_PLUGIN_CACHE_DIR": str(cache)}
    mirror = os.environ.get(MIRROR_ENV, "")
    if mirror and "TF_CLI_CONFIG_FILE" not in os.environ:
        tf = json.loads((directory / CONFIG_FILE).read_text())
        rc = directory / "terraform.rc"
        rc.write_text(cli_config(mirror, _sources(tf)))
        env["TF_CLI_CONFIG_FILE"] = str(rc)
    return env


def _run(runner: Runner, args: list[str], directory: Path, env: dict[str, str], timeout: int) -> str:
    argv = [str(config.TERRAFORM_BIN), *args]
    try:
        code, out = runner(argv, directory, env, timeout)
    except FileNotFoundError as e:
        raise SandboxError(f"terraform not found ({config.TERRAFORM_BIN}); set TERRAFORM_BIN") from e
    except TimeoutError as e:
        raise SandboxError(f"terraform {args[0]} timed out after {timeout}s") from e
    if code != 0:
        raise SandboxError(f"terraform {args[0]} failed (exit {code}):\n{out[-TAIL:]}")
    return out


def _known_lock(directory: Path) -> Path:
    """The kept lock file for the providers (sources and versions) this directory's config requires, on this
    machine's architecture (its checksums hold for one only)."""
    tf = json.loads((directory / CONFIG_FILE).read_text())
    required = json.dumps(tf.get("terraform", {}).get("required_providers", {}), sort_keys=True) + platform.machine()
    return plugin_cache_dir().parent / f"providers-{hashlib.sha256(required.encode()).hexdigest()[:12]}.lock.hcl"


def _init(runner: Runner, directory: Path, env: dict[str, str]) -> None:
    lock, known = directory / LOCK_FILE, _known_lock(directory)
    with _init_lock:
        if known.exists() and not lock.exists():
            shutil.copyfile(known, lock)
        try:
            _run(runner, ["init", "-input=false", "-no-color"], directory, env, INIT_TIMEOUT)
        except SandboxError:
            if not lock.exists():
                raise
            lock.unlink()  # the cached provider is another one now: install it afresh, with a new lock file
            known.unlink(missing_ok=True)
            _run(runner, ["init", "-input=false", "-no-color"], directory, env, INIT_TIMEOUT)
        if lock.exists() and not known.exists():
            shutil.copyfile(lock, known)


def apply(provider: Provider, spec: SandboxSpec, state_root: Path, runner: Runner | None = None) -> Path:
    """Create the sandbox, or bring it in line with the spec. Returns its state directory."""
    run = runner or subprocess_runner
    directory = state_dir(spec.name, state_root)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / CONFIG_FILE).write_text(json.dumps(provider.render(spec), indent=2, sort_keys=True))
    env = _env(directory)
    _init(run, directory, env)
    _run(run, ["apply", "-auto-approve", "-input=false", "-no-color"], directory, env, APPLY_TIMEOUT)
    return directory


def destroy(name: str, state_root: Path, runner: Runner | None = None) -> bool:
    """Destroy the sandbox and remove its state directory. False if there was nothing to destroy."""
    run = runner or subprocess_runner
    directory = state_dir(name, state_root)
    if not (directory / CONFIG_FILE).exists():
        shutil.rmtree(directory, ignore_errors=True)
        return False
    env = _env(directory)
    if not (directory / ".terraform").is_dir():
        _init(run, directory, env)
    _run(run, ["destroy", "-auto-approve", "-input=false", "-no-color"], directory, env, APPLY_TIMEOUT)
    shutil.rmtree(directory, ignore_errors=True)
    return True
