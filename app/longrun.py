"""Spot shell commands that start a long-running server, so an agent's run_command does not block until the
command timeout (a foreground `python3 -m http.server` used to cost 5 minutes per call)."""
import re

PROBE_SECONDS = 20

_SERVER = re.compile(
    r"""(
        \bhttp\.server\b | \bhttp-server\b | \blive-server\b | \bserve\s+(-|\.|\w) | \bnpx\s+serve\b
      | \b(npm|pnpm|yarn|bun)\s+(run\s+)?(start|dev|serve|preview|watch)\b
      | \bvite(\s+(dev|preview|serve))?\s*($|[;&|]) | \bnext\s+(dev|start)\b | \bwebpack(-dev-server|\s+serve)\b
      | \buvicorn\b | \bgunicorn\b | \bhypercorn\b | \bflask\s+run\b | \bmanage\.py\s+runserver\b
      | \brails\s+(s|server)\b | \bphp\s+-S\b | \bnodemon\b | \bjupyter\s+(notebook|lab)\b
      | \bstreamlit\s+run\b | --watch\b | \bdocker\s+compose\s+up\b(?!.*\s-d\b)
    )""", re.X)
_BOUNDED = re.compile(r"(^|[;&|(]\s*|\s)timeout\s+\d")


def looks_like_server(command: str) -> bool:
    """True for a command that starts a server or watcher and is not already wrapped in `timeout`."""
    return bool(_SERVER.search(command)) and not _BOUNDED.search(command)


def probe_note(command: str, seconds: int) -> str:
    port = (re.search(r"(?:-p|--port[= ]|:|\s)(\d{4,5})\b", command) or [None, "8000"])[1]
    return (f"\n[this starts a long-running server, so it was stopped after {seconds}s. Do not run servers in the "
            f"foreground. Use run_app when the plan has run commands, or start it and query it in ONE bounded "
            f"command, e.g.: timeout 30 bash -c '{command} & sleep 3; curl -s http://localhost:{port}/']")
