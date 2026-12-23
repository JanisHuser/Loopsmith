---
title: Tell a missing package from a file nobody wrote
status: draft
---
When a test cannot import a module, the run is told whether to add a package or to write a file of the project.

## Examples
- a test imports a package no file of the project lists → the run is told to add it to the project's list
- a test imports a module the plan names as a file, and nobody wrote that file → the run is told to write the file, and
  that it is no package
- a test imports a module that is a file of the project → nothing is said about installing
