#!/usr/bin/env bash
# Runs the iris-integration staging tests (standard library only, no network, bytecode off).
cd "$(dirname "$0")" && PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest discover -v -s tests -t . -p 'test_*.py'
