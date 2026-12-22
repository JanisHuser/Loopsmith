"""Python: the tests run under pytest with the plugin pytest_contracts.py, which the command itself writes to a
temporary folder in the sandbox, loads with `-p` and removes again. Nothing of it is in the sandbox image or in the
workspace, and a command that cannot set it up runs the tests as they are."""
import base64
from pathlib import Path

SUFFIXES = (".py",)
MODULE = "loopsmith_contract_watch"
PLUGIN = Path(__file__).parent / "pytest_contracts.py"


def wrap(check: str, mark: str) -> str:
    """The command with the watcher around it: the report follows `mark` after the tests' own output. Unchanged when
    the command does not run pytest."""
    if "pytest" not in check:
        return check
    packed = base64.b64encode(PLUGIN.read_bytes()).decode()
    return (f'W=$(mktemp -d 2>/dev/null) && printf %s {packed} | base64 -d > "$W/{MODULE}.py" && '
            f'export PYTHONPATH="$W${{PYTHONPATH:+:$PYTHONPATH}}" PYTEST_ADDOPTS="$PYTEST_ADDOPTS -p {MODULE}" '
            f'LOOPSMITH_CONTRACT_WATCH="$W/report.json"; ( {check}\n); code=$?; echo; echo "{mark}"; '
            f'cat "$W/report.json" 2>/dev/null; rm -rf "$W"; exit $code')
