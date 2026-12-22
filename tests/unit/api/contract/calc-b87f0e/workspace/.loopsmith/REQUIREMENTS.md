# calc — Requirements

a calculator

# User stories

## US-1: Calculate
*must · 2 points · ready*

US-1 Calculate: As a shell user, I want to add and subtract numbers, so that I get results quickly.
  Requirements: REQ-1, REQ-2
  Edge cases:
    - negative numbers

## US-2: Safe input
*must · 1 points · ready*

US-2 Safe input: As a shell user, I want clear errors for bad input, so that I notice typos.
  Requirements: REQ-3
  Depends on: US-1

## US-3: Documentation
*must · 1 points · ready*

US-3 Documentation: As a new user, I want a README with examples, so that I can start right away.
  Requirements: REQ-4

# Requirements

## REQ-1: Add two numbers
*functional · must · automated · ✅ verified*

`python3 calc.py add A B` prints A+B

Part of: US-1

**Acceptance criteria**
- `python3 calc.py add 2 3` prints 5
- works with negatives: add -2 5 prints 3

Check: `bash .loopsmith/acceptance/req_1.sh`

## REQ-2: Subtract two numbers
*functional · must · automated · ✅ verified*

`python3 calc.py sub A B` prints A-B

Part of: US-1

**Acceptance criteria**
- `python3 calc.py sub 7 2` prints 5

Check: `bash .loopsmith/acceptance/req_2.sh`

## REQ-3: Reject invalid input
*functional · must · automated · ✅ verified*

Non-numeric input is an error

Part of: US-2

**Acceptance criteria**
- `python3 calc.py add x 1` exits with code 2 and prints an error to stderr

Check: `bash .loopsmith/acceptance/req_3.sh`

## REQ-4: README documents usage
*functional · should · review · ✅ verified*

README explains how to run it

Part of: US-3

**Acceptance criteria**
- README.md shows the add and sub commands
