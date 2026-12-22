---
title: Show a builder the classes of the system
status: draft
---
Whoever fills or tests a stub is shown the classes of its system: their fields, what `__init__` sets, and their short decorated methods.

## Examples
- a stub is a method of a class whose `__init__` sets two attributes → both attributes are in what its builder is shown
- a model class has a validator that refuses a value → the validator is in what the author of a test is shown
- a class has a method that is not decorated → that method is listed with the signatures, not with the class
- a class is longer than 60 lines → its first 60 lines are shown, then a mark that it goes on
- a system has no class → nothing is added to its signatures
