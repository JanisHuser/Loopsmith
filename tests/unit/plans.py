"""A project as the build has it: requirement files the user agreed, and a plan whose features follow them."""
from app.project import filed, requirement_files


def fill(plan: dict, *_ignored) -> dict:
    """The plan with F0 first and every field of a feature."""
    have = plan.get("features") or []
    if not any(f["id"] == "F0" for f in have):
        have = [{"id": "F0", "goal": "Project skeleton", "requirements": []}, *have]
    plan["features"] = [{"stories": [], "requirements": [], "status": "todo", "rounds": 0, "carried": [], **f}
                        for f in have]
    return plan


def agree(p: dict, root, story: str, *titles: str) -> None:
    """A story with these requirements, agreed, in the workspace `root` and in the project."""
    folder = root / requirement_files.ROOT / requirement_files.slug(story)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "story.md").write_text(f"---\ntitle: {story}\n---\nA user wants {story}.\n")
    for t in titles:
        (folder / f"{requirement_files.slug(t)}.md").write_text(
            f"---\ntitle: {t}\nstatus: agreed\n---\nThe app does {t}.\n\n## Examples\n- {t} → it works\n")
    filed.sync(p, root)
