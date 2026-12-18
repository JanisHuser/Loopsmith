import ast
from pathlib import Path

DOMAIN = Path(__file__).resolve().parents[3] / "app" / "domain"


def test_the_domain_imports_core_and_nothing_above_it():
    for f in DOMAIN.glob("*.py"):
        for node in ast.walk(ast.parse(f.read_text())):
            if isinstance(node, ast.ImportFrom) and node.level == 2:  # from ..x import
                assert node.module == "core", f"{f.name} imports app.{node.module}"
