"""A factual inventory of an existing repository, no LLM: every tracked file, the languages, build and dependency
manifests, tests, entry points and top-level layout. The codebase analyst (app/agents/analyst.py) starts from it,
and the planner's architecture check (app/project/architecture.py) compares a plan with it."""
import subprocess
from collections import Counter
from pathlib import Path, PurePosixPath

SKIP = (".loopsmith/", "docs/notes/")  # Loopsmith's own files, not the project's code
NOISE = {".gitignore", ".gitattributes", ".gitkeep", "LICENSE", "LICENSE.md", "LICENSE.txt"}

LANGUAGES = {".py": "Python", ".js": "JavaScript", ".mjs": "JavaScript", ".cjs": "JavaScript", ".jsx": "JavaScript",
             ".ts": "TypeScript", ".tsx": "TypeScript", ".go": "Go", ".rs": "Rust", ".java": "Java", ".kt": "Kotlin",
             ".rb": "Ruby", ".php": "PHP", ".cs": "C#", ".c": "C", ".h": "C", ".cpp": "C++", ".hpp": "C++",
             ".swift": "Swift", ".scala": "Scala", ".sh": "Shell", ".html": "HTML", ".css": "CSS", ".vue": "Vue",
             ".svelte": "Svelte", ".dart": "Dart", ".ex": "Elixir", ".exs": "Elixir", ".sql": "SQL"}

MANIFESTS = {"pyproject.toml", "setup.py", "setup.cfg", "requirements.txt", "requirements-dev.txt", "Pipfile",
             "poetry.lock", "tox.ini", "pytest.ini", "package.json", "tsconfig.json", "go.mod", "Cargo.toml",
             "pom.xml", "build.gradle", "build.gradle.kts", "Gemfile", "composer.json", "CMakeLists.txt", "Makefile",
             "Dockerfile", "docker-compose.yml", "docker-compose.yaml", "compose.yaml", "mix.exs", "pubspec.yaml"}

ENTRY_NAMES = {"main.py", "__main__.py", "app.py", "manage.py", "wsgi.py", "asgi.py", "cli.py", "server.py",
               "index.js", "server.js", "app.js", "main.js", "index.ts", "main.ts", "server.ts", "main.go",
               "main.rs", "Main.java", "Program.cs", "main.c", "main.cpp"}


def tracked_files(ws: Path) -> list[str]:
    """The repository's files (git ls-files, falling back to a walk), without Loopsmith's own."""
    r = subprocess.run(["git", "ls-files"], cwd=ws, capture_output=True, text=True)
    files = r.stdout.splitlines() if r.returncode == 0 and r.stdout.strip() else [
        str(f.relative_to(ws)) for f in ws.rglob("*") if f.is_file() and ".git" not in f.relative_to(ws).parts]
    return sorted(f for f in files if not f.startswith(SKIP))


def is_test(path: str) -> bool:
    p = PurePosixPath(path)
    name = p.name.lower()
    return (any(d in ("test", "tests", "__tests__", "spec", "specs") for d in p.parts[:-1])
            or name.startswith("test_") or name.endswith(("_test.py", "_test.go", "_spec.rb"))
            or ".test." in name or ".spec." in name or p.stem.endswith(("Test", "Tests", "Spec")))


def is_entry(path: str) -> bool:
    p = PurePosixPath(path)
    return (p.name in ENTRY_NAMES and len(p.parts) <= 4) or (len(p.parts) == 2 and p.parts[0] == "bin")


def survey(ws: Path) -> dict:
    files = tracked_files(ws)
    langs = Counter(LANGUAGES[PurePosixPath(f).suffix] for f in files if PurePosixPath(f).suffix in LANGUAGES)
    return {
        "files": files,
        "languages": dict(langs.most_common()),
        "manifests": [f for f in files if PurePosixPath(f).name in MANIFESTS and f.count("/") <= 1],
        "tests": [f for f in files if is_test(f)],
        "entry_points": [f for f in files if is_entry(f) and not is_test(f)],
        "top_level": top_level(files),
    }


def top_level(files: list[str]) -> list[str]:
    """Top-level directories (ending in /) and files."""
    return sorted({f.split("/")[0] + ("/" if "/" in f else "") for f in files})


def has_code(s: dict) -> bool:
    """Anything beyond a README, license or ignore file."""
    return any(PurePosixPath(f).name not in NOISE and not PurePosixPath(f).name.lower().startswith("readme")
               for f in s["files"])


def _listing(items: list[str], limit: int) -> str:
    more = f"\n- … and {len(items) - limit} more" if len(items) > limit else ""
    return "\n".join(f"- {x}" for x in items[:limit]) + more if items else "- (none)"


def inventory(s: dict, limit: int = 40) -> str:
    """The survey as markdown."""
    langs = ", ".join(f"{k} ({v} files)" for k, v in s["languages"].items()) or "(none detected)"
    return (f"- Files: {len(s['files'])}\n- Languages: {langs}\n\n"
            f"Top level:\n{_listing(s['top_level'], limit)}\n\n"
            f"Build and dependency manifests:\n{_listing(s['manifests'], limit)}\n\n"
            f"Entry point candidates:\n{_listing(s['entry_points'], limit)}\n\n"
            f"Test files ({len(s['tests'])}):\n{_listing(s['tests'], limit)}")
