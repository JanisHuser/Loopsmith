---
title: Correct a wrong command of the project
status: draft
---
A command for setup, test or start that cannot work is corrected and tried before anyone builds on it.

## Examples
- the setup installs a package that does not exist → a corrected command is tried in a fresh sandbox and kept because it gets further
- no correction gets further → the old command stays, the user is asked
- a check asks for an address the app does not serve → the check is corrected, not the app
- the setup of a new project installs the project itself, which is not written yet → no fault, it is tried again after the skeleton
- the setup installs the project and the installer cannot read a file of the project → the run is told to correct that file, not the command
- a worker gives a start command to a program its trial runs with arguments → refused: a command line program is run, not started
