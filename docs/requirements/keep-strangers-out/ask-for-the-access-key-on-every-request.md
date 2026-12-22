---
title: Ask for the access key on every request
status: draft
---
Every request to Loopsmith needs the access key, whatever it reads or changes.

## Examples
- a request without the key → refused, nothing about any project in the answer
- a request with a wrong key → refused, and further tries from that address slowed down
- the owner enters the key once in a browser → that browser stays signed in until they sign out
- the health check of the container → answered without a key, with nothing but "up"
