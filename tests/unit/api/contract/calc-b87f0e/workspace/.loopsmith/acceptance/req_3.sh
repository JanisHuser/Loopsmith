#!/bin/bash
python3 calc.py add x 1 2>/tmp/err; test $? -eq 2 && test -s /tmp/err
