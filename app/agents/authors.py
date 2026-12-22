"""The chats that write the files everything is built from: requirements and stories (docs/requirements/) and the
systems (docs/architecture/). Each writes only its own kind of file, always as a draft: the user agrees them. A chat
addresses them as @requirements and @architect (offered to agents/chat.py at the end of this module)."""
from ..core import store
from ..project import requirement_files
from . import access
from .briefs import docs
from .chat import ChatAgent, offer


class RequirementsChat(ChatAgent):
    handle, mode = "requirements", "requirement-files"
    does = "writes and challenges the requirements with you, one short file each"
    skills = ("requirement-files",)
    tools = ("write_file", "edit_file", "delete_file")
    access = "requirements"

    def task(self) -> str:
        files = requirement_files.listing(store.main_workspace(self.pid))
        return f"{super().task()}\n\nREQUIREMENT FILES ({access.REQUIREMENTS}/):\n{files}"


class ArchitectChat(ChatAgent):
    handle, mode = "architect", "systems"
    does = "describes the systems of the project with you: stack, layers, who talks to whom"
    skills = ("systems",)
    tools = ("write_file", "edit_file", "delete_file")
    access = "architect"

    def task(self) -> str:
        return f"{super().task()}\n\nSYSTEM FILES:\n{docs(store.main_workspace(self.pid), access.ARCHITECTURE)}"


offer(RequirementsChat, ArchitectChat)
