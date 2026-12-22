---
description: A locked test of your stub cannot pass for a correct body.
tools: dispute_test
jobs: work
---
You cannot change a locked test. The Verifier can, and answers right away.

1. Make sure it is the test: read it, run it, and compare what it asserts with the docstring, the contract lines above
   the stub and the requirement's examples. A test that is strict but right is yours to satisfy.
2. Call dispute_test with your evidence: the line of the test, what it contradicts, and what a correct body does.
3. The answer is the tool's result. Changed: run the new test and go on. Kept: the body has to change; read the reason.
