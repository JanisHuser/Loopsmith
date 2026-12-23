---
title: Wait for a server that is away
status: draft
---
A call waits a set time for a server to come back before its run fails.

## Examples
- the server restarts within that time → the call is made again, the run goes on
- one of two servers is away → it is left out and tried again later
