# Benchmarks

A project of its own inside the Loopsmith repository: it measures a model as a coding worker and imports nothing of
Loopsmith (`app/`). Standard library only; the cases' tests need pytest.

One trial gives a model one small task in a fresh copy of a case's files. The model works with tools until it calls
finish or its steps run out. The trial is **accepted** when the case's hidden check passes on what it left. The
headline is accepted tasks per minute; acceptance, steps, tool errors and off-task calls say why.

```bash
python bench.py selftest                      # no model: every case fails as it is, passes with its solution
python -m pytest -q test_bench.py             # the runner itself, with a scripted model
python bench.py run --base-url http://host.docker.internal:8080/v1 --model qwen3-8b --trials 3 > results/x.jsonl
python bench.py summary results/*.jsonl
```

## Variants

Each is a suspect for a low acceptance rate; change one at a time against the bare run.

| Option | Values | What it tests |
|---|---|---|
| `--brief` | `short`, `loopsmith` | a brief of a few lines, or the system prompt and task frame a Loopsmith leaf gets (`prompts/loopsmith-system.md`, `prompts/loopsmith-task.md`) |
| `--tools` | `min`, `loopsmith` | the six tools the task needs, or the 18 a Loopsmith leaf gets (`prompts/loopsmith-tools.json`) |
| `--edit` | `old_new`, `lines`, `whole`, `symbol`, `fenced` | how a file is changed (with `--tools min`): exact old text, line numbers, the whole file, a function by its name, code as plain text in a fenced block instead of inside the tool call's JSON |
| `--edit body` | | no worker at all: the leaf builder of `docs/requirements` (one call per stub, no tools). The case's `stubs/` are its files with empty bodies, `stubs.json` names each stub and its tests; the answer is the body, code puts it into the file and runs the stub's tests |
| `--tries` | 2, 3, … | `--edit body`: calls a stub gets |
| `--retry` | `same`, `diagnose`, `fresh`, `advice`, `ladder` | `--edit body`, after a failed body: ask again; ask for the reason first; show the failed body in a new conversation; ask for one sentence of advice and start a new call with it and without the old body; `diagnose` first and `advice` from the second failure or a repeated body |
| `--plan` | `tests`, `rules` | `--edit body`: before the code the first call lists what the tests expect (`tests`), and the docstring's rules too (`rules`) |
| `--full` | | `--edit body`: the gate's output with both sides of a failed comparison whole |
| `--focus` | | `--edit body`: the stub's signature and docstring once more at the end of the prompt |
| `--samples`, `--retry-temperature` | | `--edit body`: bodies asked for per call after the first, and their temperature |
| `--think` | `off`, `on` | the model's reasoning before each step |
| `--gate` | `on`, `off` | finish is refused while the visible tests fail, as Loopsmith's finish gate does |

The files in `prompts/` are snapshots of what a leaf worker got on 2026-12-21. Take them again when Loopsmith's
prompts or tools change, or the "as in Loopsmith" variant measures an old Loopsmith.

## Cases

| Case | The task | What it stresses |
|---|---|---|
| `01_fix_bug` | fix one function, the failing test is named | the basic loop: read, change, test, finish |
| `02_add_methods` | add two methods, their tests are there | adding code to a class |
| `03_long_file` | two changes in a 240-line file of look-alike functions | an edit whose old text occurs many times |
| `04_two_files` | one change over a model and its service | more than one file |
| `05_new_file_own_tests` | a leaf as Loopsmith specifies one: a new module and its own tests, named before the code | writing the tests first, an interface given in prose |
| `06_wrong_path` | the ticket names a file in a directory the project does not have; the test imports the real module | a specification that is wrong about the project |
| `07_route_order` | a route that an earlier route with a parameter takes | the shadowed route that failed four tickets of the recipe manager |

A case is `task.md`, `files/` (the repository the model gets, with its visible tests), `check/` (test files that
replace those of the same name when the trial is over) and `solution/` (files that make the check pass; `selftest`
proves it).

## Results

`results/` holds the trials of every run as JSON lines, and `results/README.md` what they showed.
