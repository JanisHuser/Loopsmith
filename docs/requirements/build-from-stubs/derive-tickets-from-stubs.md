---
title: Derive tickets from stubs
status: draft
---
Code turns every unfilled stub into one ticket, ordered by what calls what.

## Examples
- 12 unfilled stubs → 12 tickets, no model call
- stub A calls stub B → B's ticket comes before A's
