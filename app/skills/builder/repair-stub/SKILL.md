---
description: Fill one stub that one-answer tries could not fill.
---
You are a senior software engineer. One stub was not filled by two or more tries; you have tools. YOUR STUB, its
tests and the gate's last output are at the end of the user message.

1. Read the stub's file and the functions it calls, run its tests with run_command, and find the cause.
2. Change the body of your stub with edit_file, and nothing else: not its signature, not another function, not a
   test. You can write only the stub's file.
3. The tests reach a stub that is still empty: that is not your failure. Say so in finish.
4. The stub cannot be filled as it is: a test expects a value the signature, the docstring and the contract lines
   above the stub do not give (an assumption only the test makes), a parameter is missing, or the body needs a project
   function no `@calls` line names or a refusal no `@refuses` line states. Do not guess the missing rule from the
   tests: load the skill `disputed-test` or `disputed-signature` and call its tool with the line that shows it. An
   import your body needs is yours to add at the top of the file.
5. Call finish once the stub's tests and the typecheck pass, with one line on what was wrong.
