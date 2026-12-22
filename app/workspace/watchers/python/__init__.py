"""Python: the tests run under pytest with the plugin pytest_contracts.py, which the command itself writes to a
temporary folder in the sandbox, loads with `-p` and removes again. Nothing of it is in the sandbox image or in the
workspace, and a command that cannot set it up runs the tests as they are."""
import base64
import re
from pathlib import Path

SUFFIXES = (".py",)
MODULE = "loopsmith_contract_watch"
PLUGIN = Path(__file__).parent / "pytest_contracts.py"
DIR = "LOOPSMITH_CONTRACT_DIR"  # the temporary folder of the plugin, inside the sandbox
_PATH = re.compile(r"""\bPYTHONPATH=("[^"]*"|'[^']*'|[^\s;&|)]*)""")


def _with_plugin(check: str) -> str:
    """The command with the plugin's folder added wherever it sets PYTHONPATH itself (`PYTHONPATH=. python3 -m
    pytest …`): its own value would hide the plugin from pytest."""
    return _PATH.sub(lambda m: f'PYTHONPATH={m.group(1)}{":" if m.group(1) else ""}"${DIR}"', check)


def wrap(check: str, mark: str) -> str:
    """The command with the watcher around it: the report follows `mark` after the tests' own output. Unchanged when
    the command does not run pytest."""
    if "pytest" not in check:
        return check
    packed = base64.b64encode(PLUGIN.read_bytes()).decode()
    return (f'export {DIR}=$(mktemp -d 2>/dev/null) && printf %s {packed} | base64 -d > "${DIR}/{MODULE}.py" && '
            f'export PYTHONPATH="${DIR}${{PYTHONPATH:+:$PYTHONPATH}}" PYTEST_ADDOPTS="$PYTEST_ADDOPTS -p {MODULE}" '
            f'LOOPSMITH_CONTRACT_WATCH="${DIR}/report.json"; ( {_with_plugin(check)}\n); code=$?; echo; '
            f'echo "{mark}"; cat "${DIR}/report.json" 2>/dev/null; rm -rf "${DIR}"; exit $code')


def failed(output: str) -> bool:
    """Whether the tests' output shows the watcher itself failing (pytest could not load the plugin, or an error
    inside it): then the run says nothing about the body."""
    return MODULE in output
