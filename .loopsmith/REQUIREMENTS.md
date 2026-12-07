# loopsmith — Requirements



# User stories

## US-1: QA Integration After Worker Completion
*must · ? points · needs clarification*

US-1 QA Integration After Worker Completion: As a Worker, I want to have my task reviewed by QA after I complete it, so that I can get immediate feedback on quality before proceeding.
  Requirements: REQ-1
  Edge cases:
    - QA process fails and requires ticket to be moved back to backlog
    - QA process succeeds and allows ticket to be merged into feature

## US-2: Dependency Checking Before Task Assignment
*must · ? points · needs clarification*

US-2 Dependency Checking Before Task Assignment: As a Worker, I want to only start tasks whose dependencies are met, so that I don't waste time on tasks that can't be completed yet.
  Requirements: REQ-2
  Edge cases:
    - Task has unmet dependencies
    - Task has multiple dependencies
    - Dependencies are not properly linked

## US-3: Automated Status Updates to Tickets
*must · ? points · needs clarification*

US-3 Automated Status Updates to Tickets: As a Worker, I want to receive automated status updates to my ticket every N minutes, so that I can track progress and keep stakeholders informed.
  Requirements: REQ-3
  Edge cases:
    - N minutes is configurable in settings
    - Status update fails due to system issues
    - Worker is working on multiple tickets simultaneously

## US-4: Feature-Based Workflow Instead of Sprint-Based
*must · ? points · needs clarification*

US-4 Feature-Based Workflow Instead of Sprint-Based: As a Project Manager, I want to organize work by features rather than sprints, so that I can better plan and track implementation of related functionality.
  Requirements: REQ-4
  Edge cases:
    - Features may have multiple dependent tickets
    - Feature completion is determined by all related tickets being done
    - Multiple features can be worked on simultaneously

## US-5: Dependency Linking Between Tickets
*must · ? points · needs clarification*

US-5 Dependency Linking Between Tickets: As a System Administrator, I want to link dependent tickets together properly, so that Workers can understand task prerequisites and avoid conflicts.
  Requirements: REQ-5
  Edge cases:
    - Only direct dependencies are linked
    - Dependency links are automatically created when tasks are planned
    - Dependencies can be removed or updated as work progresses

# Requirements

## REQ-1: QA Integration After Worker Completion
*functional · must · automated · ⏳ not verified*



Part of: US-1

**Acceptance criteria**
- Worker completes task and moves it to Done status
- QA agent automatically reviews the completed task
- If QA fails, comment is added to ticket and ticket is moved back to backlog with priority A
- If QA succeeds, ticket is merged into feature branch

## REQ-2: Dependency Checking Before Task Assignment
*functional · must · automated · ⏳ not verified*



Part of: US-2

**Acceptance criteria**
- Worker attempts to start a task
- System checks all direct dependencies of the task
- If any dependency is not completed, task assignment is blocked
- If all dependencies are met, task can be assigned to worker

## REQ-3: Automated Status Updates to Tickets
*functional · must · automated · ⏳ not verified*



Part of: US-3

**Acceptance criteria**
- Worker starts working on a ticket
- System automatically posts status update every N minutes
- N minutes value can be configured via settings
- Status updates include progress information and current task status

## REQ-4: Feature-Based Workflow Instead of Sprint-Based
*functional · must · automated · ⏳ not verified*



Part of: US-4

**Acceptance criteria**
- Work is organized around feature groups instead of sprint cycles
- Features can contain multiple tickets that are linked together
- Progress tracking is done at the feature level
- Sprint names are removed from the workflow

## REQ-5: Dependency Linking Between Tickets
*functional · must · automated · ⏳ not verified*



Part of: US-5

**Acceptance criteria**
- Tickets can be marked as dependent on other specific tickets
- Only direct dependencies between tickets are linked
- System prevents workers from starting tasks with unmet dependencies
- Dependency links are visible in the ticket interface

## REQ-6: QA Process Configuration
*non-functional · must · automated · ⏳ not verified*

The QA process must be configurable and not hardcoded

**Acceptance criteria**
- QA process can be configured via settings file or UI
- Different QA tools/processes can be selected
- QA configuration is stored separately from code
- Changes to QA configuration don't require code changes

## REQ-7: Status Update Frequency Configuration
*non-functional · must · automated · ⏳ not verified*

The status update frequency must be configurable in settings

**Acceptance criteria**
- N minutes value can be set via configuration file
- Settings are applied at system startup
- Value is validated to be a positive integer
- Default value is provided if not configured

## REQ-8: Dependency Management System
*functional · must · automated · ⏳ not verified*

The system must manage ticket dependencies properly, linking only direct dependencies

**Acceptance criteria**
- Dependencies are only linked between directly related tickets
- System prevents starting tasks with unmet dependencies
- Dependency links are visible in the user interface
- Dependencies can be added, removed, or updated as needed
