#!/bin/sh
# Library tests must run without the HA pytest plugin (it blocks local sockets); HA-layer tests need it.
set -e
cd "$(dirname "$0")/.."
.venv-ha/bin/python -m pytest -q --timeout=30 -p no:homeassistant tests
.venv-ha/bin/python -m pytest -q --timeout=30 tests_ha
