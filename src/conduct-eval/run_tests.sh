#!/usr/bin/env bash
# Runs the turn-taking evaluation's own tests (standard library only, no network).
cd "$(dirname "$0")" && python3 -m unittest discover -v -s tests -t . -p 'test_*.py'
