#!/usr/bin/env bash
# Runs the full test suite with the standard library only.
cd "$(dirname "$0")/tests" && python3 -m unittest discover -v -s . -p 'test_*.py'
