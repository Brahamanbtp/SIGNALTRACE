PYTHON ?= .venv/bin/python
ifeq ($(OS),Windows_NT)
	PYTHON := .venv/Scripts/python.exe
endif

.PHONY: install lint types test check up

install:
	python -m venv .venv
	$(PYTHON) -m pip install --upgrade pip
	$(PYTHON) -m pip install -r requirements.lock
	$(PYTHON) -m pip install -e ".[dev]"

lint:
	$(PYTHON) -m ruff check src tests

types:
	$(PYTHON) -m mypy src tests

test:
	$(PYTHON) -m pytest

check: lint types test

up:
	docker compose up --build
