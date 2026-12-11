"""The built-in skills (app/agents/harness.py), cut from the agents' tools. A skillset composes them by name.

    read_code       list_files, read_file, search
    run_commands    run_command (in the project's sandbox)
    run_tests       run_tests: the project's test phase, as the verify loop runs it
    run_app         run_app: the run phase in a fresh prod sandbox
    run_quality     run_quality: static analysis against the project's goals
    read_tickets    read_task, read_comments (any ticket of the project)
    comment_ticket  write_comment on the run's own ticket
    edit_code       write_file, edit_file (write access: never .loopsmith/)
    plan_backlog    create_ticket, list_tickets (the run supplies the handlers: they record what it created)
    save_analysis   save_analysis (the run supplies the handler)
"""
from . import task_tools
from .builder import phase_tool_hooks
from .harness import Ctx, Skill, skill


def _phase(*names: str):
    def handlers(ctx: Ctx) -> dict:
        hooks = phase_tool_hooks(ctx.pid)
        return {n: hooks[n] for n in names}
    return handlers


def _tickets(*names: str):
    def handlers(ctx: Ctx) -> dict:
        hooks = task_tools.hooks(ctx.pid, ctx.role, ctx.ticket)
        return {n: hooks[n] for n in names}
    return handlers


READ_CODE = skill(Skill("read_code", ("list_files", "read_file", "search")))
RUN_COMMANDS = skill(Skill("run_commands", ("run_command",)))
RUN_TESTS = skill(Skill("run_tests", ("run_tests",), handlers=_phase("run_tests")))
RUN_APP = skill(Skill("run_app", ("run_app",), handlers=_phase("run_app")))
RUN_QUALITY = skill(Skill("run_quality", ("run_quality",), handlers=_phase("run_quality")))
READ_TICKETS = skill(Skill("read_tickets", ("read_task", "read_comments"),
                           handlers=_tickets("read_task", "read_comments")))
COMMENT_TICKET = skill(Skill("comment_ticket", ("write_comment",), handlers=_tickets("write_comment")))
EDIT_CODE = skill(Skill("edit_code", ("write_file", "edit_file"), access="write"))
PLAN_BACKLOG = skill(Skill("plan_backlog", ("create_ticket", "list_tickets")))
SAVE_ANALYSIS = skill(Skill("save_analysis", ("save_analysis",)))
