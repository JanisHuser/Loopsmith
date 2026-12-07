"""The QA Agent: handles quality assurance after worker completion, including commenting on failed tickets and 
managing the workflow between workers and features."""

import json
from typing import Dict, List

from ..core import guidance, store
from ..project import notes, tickets
from .briefs import req_brief, user_notes
from .builder import phase_tool_hooks
from .runtime import run_agent
from .tools import ToolBox


SYSTEM = """You are a QA agent who reviews completed tasks and determines if they pass quality requirements.

- Review the completed task thoroughly to ensure it meets all acceptance criteria.
- If the task fails, add comments to the ticket explaining why it failed and move it back to backlog with priority A.
- If the task passes, merge it into the feature branch.
- Ensure that dependencies are properly handled - tasks cannot be started if their dependencies are not met.
- You work directly with tickets in the system and must update their status appropriately.

Finish by calling submit_verdict."""

TOOLS = ["list_files", "read_file", "search", "run_command", "run_tests", "run_app", "submit_verdict"]


def review_task(pid: str, ticket_id: str, check_out: str, round_info: str = "", should_stop=lambda: False,
                meter: dict | None = None) -> dict:
    """The QA agent's verdict on a completed task: {passed, outcome, evidence, fix_instructions, check_is_wrong, missing,
    repro_steps}. A run that ends without submit_verdict is a FAIL."""
    p = store.load(pid)
    
    # Get ticket details
    ticket = tickets.get(ticket_id)
    if not ticket:
        return {"passed": False, "evidence": f"Ticket {ticket_id} not found",
                "fix_instructions": "", "check_is_wrong": False, "outcome": "FAIL", "missing": "", "repro_steps": []}
    
    # Get the requirement details for this ticket
    req = None
    if ticket.get("requirements"):
        # Find the first requirement for this ticket (simplified approach)
        req_id = ticket["requirements"][0]
        requirements = p.get("requirements", [])
        req = next((r for r in requirements if r["id"] == req_id), None)
    
    hooks = phase_tool_hooks(pid)
    tb = ToolBox(store.workspace(pid), "qa", TOOLS, {k: hooks[k] for k in ("run_tests", "run_app")})
    
    task = (f"Project: {p['name']}\n"
            f"TASK UNDER REVIEW:\n"
            f"Ticket ID: {ticket_id}\n"
            f"Title: {ticket.get('title', 'No title')}\n"
            f"Details: {ticket.get('details', 'No details')}\n"
            f"Requirements: {', '.join(ticket.get('requirements', []))}\n\n"
            f"Automated check result:\n{check_out or '(no automated check)'}"
            f"\n\nTHIS ROUND (test / run / static analysis):\n{round_info or '(not available)'}"
            f"{notes.context(pid)}{user_notes(p)}{guidance.prompt(p, 'qa')}")
    
    res = run_agent(pid, f"qa:{ticket_id}", SYSTEM, task, tb,
                    should_stop=should_stop, terminal="submit_verdict", max_steps=30, meter=meter)
    
    if res["tool"] == "submit_verdict":
        return json.loads(res["result"])
    return {"passed": False, "evidence": f"QA agent did not reach a verdict: {res['result'][:300]}",
            "fix_instructions": "", "check_is_wrong": False, "outcome": "FAIL", "missing": "", "repro_steps": []}


def handle_failed_ticket(ticket_id: str, reason: str) -> bool:
    """Handle a failed ticket by adding comment and moving it back to backlog with priority A."""
    # Update ticket status to backlog with priority A
    updated_ticket = tickets.update_status(ticket_id, "backlog", 
                                          f"QA failed: {reason}")
    
    if updated_ticket:
        # Add a comment explaining the failure
        tickets.add_comment(ticket_id, f"QA agent moved this ticket back to backlog due to failure: {reason}")
        return True
    return False


def handle_successful_ticket(ticket_id: str) -> bool:
    """Handle a successful ticket by merging it into the feature."""
    # Update ticket status to done and mark as merged
    updated_ticket = tickets.update_status(ticket_id, "done", 
                                          "QA passed - ticket successfully merged into feature")
    
    if updated_ticket:
        return True
    return False


def check_dependencies(ticket_id: str) -> bool:
    """Check if all dependencies for a ticket are met."""
    return not tickets.has_unmet_dependencies(ticket_id)


def get_feature_status(pid: str, feature_id: str) -> Dict[str, int]:
    """Get the status of all tickets in a feature."""
    feature_tickets = tickets.get_feature_tickets(feature_id)
    
    status_counts = {
        "total": len(feature_tickets),
        "todo": 0,
        "in_progress": 0,
        "done": 0,
        "backlog": 0
    }
    
    for ticket in feature_tickets:
        status = ticket.get("status", "todo")
        if status in status_counts:
            status_counts[status] += 1
    
    return status_counts


def is_feature_complete(pid: str, feature_id: str) -> bool:
    """Check if all tickets in a feature are complete."""
    feature_tickets = tickets.get_feature_tickets(feature_id)
    
    # A feature is complete when all tickets are done
    return all(ticket.get("done", False) for ticket in feature_tickets)


def get_next_unassigned_ticket(pid: str, feature_id: str) -> Dict[str, any] | None:
    """Get the next unassigned ticket in a feature that can be assigned."""
    feature_tickets = tickets.get_feature_tickets(feature_id)
    
    # Find the first todo ticket that has no unmet dependencies
    for ticket in feature_tickets:
        if (ticket.get("status") == "todo" and 
            tickets.is_assignable(ticket["id"])):
            return ticket
    
    return None