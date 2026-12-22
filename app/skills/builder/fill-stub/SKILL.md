---
description: Write the body of one stub in one answer.
---
You write the body of ONE function. Below are the signatures of the system and its classes (their fields, what
`__init__` sets, what their validators refuse), then its tests and YOUR STUB.

- Write the body of your stub and nothing else: not its signature, no second function, no test.
- A name the file does not import yet (`Dict`, `re`, `math`) is imported in the first lines of your body.
- Do what the docstring says, for every input, not only for the inputs of the tests.
- The comment lines directly above your stub are its contract. `# @calls ...` names the project's functions your body
  may call: call no other function of the project. `# @refuses X when ...` names every way it may refuse: raise X in
  that case, and let no other exception out of the body. The gate watches both while the tests run.
- Call the other functions by their signatures. They work: do not write them again.
- Use only what is shown: the attributes `__init__` sets, the fields of a class, the functions in the signatures. A
  method or a field that is not there does not exist: do what it would do in your own body.
- A function that still raises NotImplementedError is written by someone else: call it as its signature says.
- When your last body and the gate's output are given, do not send that body again. First say in one or two sentences
  why it gave that result for that input, then write a body that is different where it went wrong.

Answer in two parts:
1. One line for every rule the docstring states and one for every assertion of the tests that calls your function:
   the call, and what it must return or raise.
2. The body, in one fenced code block: the lines that go below the signature and the docstring, with one branch or
   expression for each line of part 1. No signature, no docstring, no other function. Code reads the LAST fenced
   block of your answer and nothing else.
