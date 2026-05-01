.PHONY: install run clean test

PY ?= .venv/bin/python
PIP ?= .venv/bin/pip
PORT ?= 8000

install:
	python3 -m venv .venv
	$(PIP) install --upgrade pip
	$(PIP) install -r requirements.txt
	@echo
	@echo "Now copy .env.example to .env and fill in ANTHROPIC_API_KEY."

run:
	$(PY) -m uvicorn app.main:app --host 127.0.0.1 --port $(PORT) --reload

# CLI runner — useful for iterating without the web UI
cli:
	@if [ -z "$(PDF)" ] || [ -z "$(GOLD)" ]; then \
		echo "Usage: make cli PDF=<path/to/pdf> [PDF2=<...>] GOLD=<path/to/gold.xlsx>"; exit 1; fi
	$(PY) -m app.cli --pdf "$(PDF)" $${PDF2:+--pdf "$(PDF2)"} --gold "$(GOLD)"

test:
	$(PY) -m pytest tests/ -v

clean:
	rm -rf outputs/* uploads/* .pytest_cache __pycache__ */__pycache__ */*/__pycache__
	@echo "outputs/ and uploads/ cleared."
