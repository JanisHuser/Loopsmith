---
title: Dispute a test
status: draft
---
A builder that cannot fill a stub because of its test sends the test back to the Verifier.

## Examples
- the Verifier accepts a dispute → the test changes, the ticket goes on with the new test
- the Verifier rejects a dispute → the ticket goes on, with the Verifier's reason
- the disputed test is the locked test of a requirement → the Verifier checks it against the examples, the examples stay
