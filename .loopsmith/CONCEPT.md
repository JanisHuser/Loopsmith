# Product concept: loopsmith

Problem: The current implementation workflow has several issues: QA feedback loops are not properly integrated into the task flow, workers can start tasks without meeting prerequisites, there's no automated status reporting, and the system still uses a sprint-based approach instead of feature-based. The "fixer" role creates inefficiencies in the process.
Goals:
- Integrate QA process directly after each worker completes their task
- Implement proper dependency checking before task assignment to prevent workers from starting tasks with unmet dependencies
- Enable automated status updates to tickets at configurable intervals
- Remove the "fixer" role by having QA agents directly handle failures and reassign work
- Replace sprint-based workflow with feature-based workflow where related functionality is grouped together
Functionality:
- QA agent reviews completed tasks and adds comments to failed tickets, moving them back to backlog with priority A
- Ticket dependencies are checked before assignment - workers cannot start tasks whose dependencies are not met
- Workers must wait for QA status before proceeding with next task in the workflow
- Automated status updates to tickets every N minutes (configurable)
- Feature-based workflow instead of sprint-based, where tickets are organized by features rather than sprints
Constraints:
- Must maintain existing tool integrations (GitHub, Jira, etc.)
- QA process should be configurable and not hardcoded
- Status update frequency must be adjustable via settings
- Dependencies must only link direct dependencies between tickets
- No "fixer" role in the workflow - QA agents handle failures directly
Open questions:
- What specific QA tools or processes are currently used? (waiting for response)
- How are tickets currently tracked and managed (what system)? (waiting for response)
- What constitutes a "failed" QA status in the current workflow? (waiting for response)
- How should the dependency linking work - what triggers the linking? (waiting for response)
- How are workers currently assigned tasks? (waiting for response)
- What was the role of the "fixer" in your current system? (waiting for response)
