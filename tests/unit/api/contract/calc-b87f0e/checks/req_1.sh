#!/bin/bash
set -e
test "$(python3 calc.py add 2 3)" = 5 && test "$(python3 calc.py add -2 5)" = 3
