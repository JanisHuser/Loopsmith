"""UI mockups and their markups (app/project/mockups.py)."""

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ..chat import sessions
from ..core import store
from ..project import mockups
from .deps import guard

router = APIRouter()


class MarkupsIn(BaseModel):
    markups: list[dict]


class MockupMessageIn(BaseModel):
    text: str = ""


def _mockup(pid: str, name: str) -> dict:
    mk = guard(mockups.get, pid, name)
    s = sessions.find_mockup_session(pid, mk["name"])
    return {**mk, "session": s["id"] if s else None}


@router.get("/api/projects/{pid}/mockups")
def list_mockups(pid: str):
    return mockups.list_(pid)


@router.get("/api/projects/{pid}/mockups/{name}")
def get_mockup(pid: str, name: str):
    return _mockup(pid, name)


@router.get("/api/projects/{pid}/mockups/{name}/versions")
def mockup_versions(pid: str, name: str):
    return mockups.versions(pid, name)


@router.get("/api/projects/{pid}/mockups/{name}/versions/{ref}")
def mockup_version(pid: str, name: str, ref: str):
    return {"ref": ref, "html": guard(mockups.version_html, pid, name, ref)}


@router.put("/api/projects/{pid}/mockups/{name}/markups")
def put_markups(pid: str, name: str, body: MarkupsIn):
    guard(mockups.set_markups, pid, name, body.markups)
    return _mockup(pid, name)


@router.post("/api/projects/{pid}/mockups/new")
def new_mockup(pid: str, body: MockupMessageIn):
    """Start a mockup chat with the user's description of the screen."""
    if not body.text.strip():
        raise HTTPException(400, "describe the screen you want")
    s = store.create_session(pid, "mockup", "New mockup: " + body.text.strip()[:50])
    return {"session": s["id"], **guard(sessions.send, pid, s["id"], body.text.strip())}


@router.post("/api/projects/{pid}/mockups/{name}/revise")
def revise_mockup(pid: str, name: str, body: MockupMessageIn):
    """Send the open markups (and an optional message) to the mockup agent."""
    text = guard(mockups.revision_request, pid, name, body.text)
    s = sessions.mockup_session(pid, mockups.name_of(name))
    return {"session": s["id"], **guard(sessions.send, pid, s["id"], text)}


@router.post("/api/projects/{pid}/mockups/{name}/build")
def build_mockup(pid: str, name: str):
    """Hand the screen to @requirements: a screen reaches the build only through a requirement that names it."""
    text = guard(mockups.build_request, pid, name)
    s = store.create_session(pid, "requirements", f"Build the screen {mockups.name_of(name)}")
    return {"session": s["id"], **guard(sessions.send, pid, s["id"], text)}


@router.delete("/api/projects/{pid}/mockups/{name}")
def delete_mockup(pid: str, name: str):
    mockups.delete(pid, name)
    return {"ok": True}
