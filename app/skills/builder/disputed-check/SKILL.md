---
description: A locked acceptance check cannot pass for a correct implementation, because it contradicts its requirement or the contract.
tools: dispute_check
jobs: work
---
You cannot change a locked check. The engineer who writes the checks can, and answers right away.

1. Make sure it is the check: read its script, run it, and compare what it asserts with the requirement's acceptance
   criteria and the contract. A check that is strict but right is yours to satisfy.
2. Call dispute_check with the requirement's id and your evidence: the line of the check, the criterion it
   contradicts, and what a correct implementation does.
3. The answer comes back as the tool's result. Revised: run the new check and go on. Upheld: the code has to change;
   read the reason. You get two disputes per requirement.
