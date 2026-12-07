# Product concept: loopsmith

Problem: The current implementation workflow lacks proper quality assurance integration, dependency management, and status tracking. Workers can start tasks without meeting prerequisites, QA feedback loops are not properly integrated, and there's no automated status reporting. The system also still uses a sprint-based approach which should be replaced with feature-based workflow.
Goals:
- Integrate QA process after each worker completes their task
- Implement proper dependency checking before task assignment
- Enable automatic status updates to tickets
- Remove the "fixer" role from the workflow
- Separate sprint planning from feature implementation
Functionality:
- QA agent reviews completed tasks and adds comments to failed tickets
- Ticket dependencies are checked before assignment
- Workers must wait for QA status before proceeding with next task
- Automated status updates to tickets every N minutes
- Feature-based workflow instead of sprint-based
Constraints:
- Must maintain existing tool integrations (GitHub, Jira, etc.)
- QA process should be configurable and not hardcoded
- Status update frequency must be adjustable via settings
- Dependencies must only link direct dependencies between tickets
Open questions:
- What specific QA tools or processes are currently used? (waiting for response)
- How are tickets currently tracked and managed (what system)? (waiting for response)
- What constitutes a "failed" QA status in the current workflow? (waiting for response)
- How should the dependency linking work - what triggers the linking? (waiting for response)
- How are workers currently assigned tasks? (waiting for response)
- What was the role of the "fixer" in your current system? (waiting for response)
