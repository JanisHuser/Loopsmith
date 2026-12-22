---
title: Keep the contract lines of a stub
status: draft
---
The contract lines of a stub belong to its signature: the designer changes them, nobody else.

## Examples
- a builder's answer drops or changes a `@refuses` line of its stub → undone, the builder is told to dispute the signature
- the leaf builder's prompt → shows the contract lines of its stub and of every signature it calls
- the designer accepts a dispute and adds `# @refuses 400 when the name is empty` → the stub's test is written again, only the stubs that call it reopen
- a builder adds an ordinary comment inside its body → kept: only the lines above the function are the contract
