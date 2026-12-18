# Asistente - dev workflow (specs/core-platform/prd3.md section 6). Run from the repo root.
SHELL := bash

# First available interpreter >= 3.11 (override: make install PYTHON=/path/to/python3.12)
PYTHON ?= $(shell for p in python3.13 python3.12 python3.11 python3 python; do \
	command -v $$p >/dev/null 2>&1 && $$p -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null \
	&& { command -v $$p; break; }; done)
VENV := backend/.venv
# Windows venvs use Scripts/, Linux/macOS use bin/ (lazy: evaluated after `make install` creates it).
VBIN = $(if $(wildcard $(VENV)/Scripts),$(VENV)/Scripts,$(VENV)/bin)
PY = $(VBIN)/python

.PHONY: help install dev test test-backend test-deploy test-pi-compat lint format deploy test-mobile apk mobile-test mobile-build

help:
	@echo "make install | dev | test | test-backend | test-deploy | lint | format | deploy | test-pi-compat | test-mobile | apk | mobile-test | mobile-build"

install:
	@test -n "$(PYTHON)" || { echo "Python >= 3.11 not found (set PYTHON=...)"; exit 1; }
	@echo "Using $(PYTHON)"
	@test -x $(PY) || test -x $(PY).exe || $(PYTHON) -m venv $(VENV)
	$(PY) -m pip install -q --upgrade pip
	$(PY) -m pip install -q -c backend/constraints.txt -r backend/requirements.txt -r backend/requirements-dev.txt

# uvicorn --reload on 127.0.0.1:8001; DB and rules under backend/data/ (git-ignored).
dev:
	cd backend && ASSISTANT_DB_PATH=data/assistant.db ASSISTANT_RULES_DIR=data/rules \
		ASSISTANT_TAILSCALE_LOGINS=dev@example.com ASSISTANT_PUBLIC_URL=https://localhost:8443 \
		../$(PY) -m uvicorn app.main:app --reload --reload-dir app --host 127.0.0.1 --port 8001

test: test-backend test-deploy

test-backend:
	cd backend && ../$(PY) -m pytest tests

# One `bash -n` per file: with several files bash parses only the first one.
test-deploy:
	find deploy -name '*.sh' -print0 | xargs -0 -n1 bash -n
	@if command -v shellcheck >/dev/null 2>&1; then find deploy -name '*.sh' -exec shellcheck -S warning {} +; \
	else echo "shellcheck not installed: skipped"; fi
	@for t in deploy/tests/test_*.sh; do bash "$$t" || exit 1; done

lint:
	cd backend && ../$(PY) -m ruff check app tests && ../$(PY) -m ruff format --check app tests

format:
	cd backend && ../$(PY) -m ruff format app tests && ../$(PY) -m ruff check --fix app tests

# Never ship code that fails the tests or the linters. They run here, so deploy.sh skips its own copy.
# Pi host: `make deploy PI_HOST=<host>` (default raspberrypi).
deploy: test lint
	SKIP_CHECKS=1 bash deploy/deploy.sh $(PI_HOST)

# Optional (not part of `make test`): backend tests on the Pi's runtime, Python 3.11 + SQLite 3.40
# (python:3.11-slim-bookworm links Debian Bookworm's libsqlite3, like Pi OS Bookworm). Needs docker.
# The repo is mounted read-only; backend/ (minus .venv/data) and the root files are copied to /work.
PI_COMPAT_IMAGE ?= python:3.11-slim-bookworm
test-pi-compat:
	@command -v docker >/dev/null 2>&1 || { echo "docker not found"; exit 1; }
	docker run --rm -v "$(CURDIR):/src:ro" $(PI_COMPAT_IMAGE) bash -c '\
		set -e; mkdir -p /work/backend; cp -r /src/version.txt /src/CHANGELOG.md /src/rules.example /work/; \
		cp -r /src/backend/app /src/backend/tests /src/backend/pyproject.toml /src/backend/requirements*.txt \
			/src/backend/constraints.txt /work/backend/; cd /work/backend; \
		python -c "import sys, sqlite3; print(\"Python\", sys.version.split()[0], \"SQLite\", sqlite3.sqlite_version)"; \
		pip install -q --root-user-action=ignore --disable-pip-version-check \
			-c constraints.txt -r requirements.txt -r requirements-dev.txt; \
		python -m pytest -q -p no:cacheprovider tests'

# Android app (needs JDK 17+ and the Android SDK; deliberately not part of `make test`/`make deploy`).
test-mobile:
	cd mobile && ./gradlew --no-daemon testDebugUnitTest

# Signed release APK -> mobile/dist/secre-<version>.apk. Gradle fails clearly when signing is not configured
# (env SECRE_KEYSTORE* or mobile/keystore.properties); see mobile/build_apk.sh.
apk:
	bash mobile/build_apk.sh

# Kept from earlier slices: all variants' unit tests / debug APK.
mobile-test:
	cd mobile && ./gradlew test

mobile-build:
	cd mobile && ./gradlew assembleDebug
