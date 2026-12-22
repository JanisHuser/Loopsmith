---
title: Start, wait, try and stop the app
status: draft
---
A run of the app starts it, waits until it answers, uses its main path once and always stops it.

## Examples
- the app answers within the time → its main path is tried, then it is stopped
- it never answers → the run failed, with what the app printed
- the attempt fails halfway → the app is stopped all the same
- a program without a server → it is run once with its example call
