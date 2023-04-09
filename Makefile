PYTHON ?= python3
VENV ?= .venv
PIP_CACHE_DIR ?= .cache/pip

.PHONY: install test lint run demo clean

install:
	$(PYTHON) -m venv $(VENV)
	$(VENV)/bin/python -m pip install --upgrade pip
	PIP_CACHE_DIR=$(PIP_CACHE_DIR) $(VENV)/bin/python -m pip install -e ".[dev]"

test:
	$(PYTHON) -m pytest -q

lint:
	$(PYTHON) -m ruff check chaos_proxy tests demo

run:
	$(PYTHON) -m chaos_proxy

demo:
	$(PYTHON) -m demo.upstreams

clean:
	rm -rf .pytest_cache .ruff_cache .cache dist build *.egg-info
	find . -name "__pycache__" -type d -prune -exec rm -rf {} +
