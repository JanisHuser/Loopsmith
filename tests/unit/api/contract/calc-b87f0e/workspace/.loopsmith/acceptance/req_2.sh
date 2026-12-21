#!/bin/bash
set -e
test "$(python3 calc.py sub 7 2)" = 5
