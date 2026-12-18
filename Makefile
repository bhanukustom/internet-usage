DATA ?= dataset.csv
DB   ?= usage.duckdb
PORT ?= 8000

export USAGE_DB := $(DB)

.DEFAULT_GOAL := help
.PHONY: help install ingest run dev test lint format typecheck check openapi benchmark clean

help: ## Show available targets
	@grep -E '^[a-z]+:.*## ' $(MAKEFILE_LIST) | awk -F ':.*## ' '{printf "  make %-10s %s\n", $$1, $$2}'

install: ## Install dependencies (uv sync)
	uv sync

ingest: ## Load DATA (default dataset.csv) into DB (default usage.duckdb)
	uv run typer src/internet_usage/ingest.py run $(DATA)

run: ## Start the API (production mode) on PORT
	uv run fastapi run --port $(PORT)

dev: ## Start the API with auto-reload on PORT
	uv run fastapi dev --port $(PORT)

test: ## Run tests (fails below 100% coverage)
	uv run pytest

lint: ## Lint and check formatting with ruff
	uv run ruff check src tests scripts
	uv run ruff format --check src tests scripts

format: ## Auto-fix lint issues and format code
	uv run ruff check --fix src tests scripts
	uv run ruff format src tests scripts

typecheck: ## Type-check with ty
	uv run ty check src tests scripts

check: lint typecheck test ## Lint, type-check and test

openapi: ## Regenerate openapi.json
	uv run python -c "import json; from internet_usage.main import app; json.dump(app.openapi(), open('openapi.json', 'w'), indent=2)"

benchmark: ## Benchmark real + synthetic data (1M/10M/50M rows); saves docs/benchmark.svg
	uv run python scripts/benchmark.py

clean: ## Remove the database and caches
	rm -rf $(DB) $(DB).wal .coverage .pytest_cache .ruff_cache
	find . -name __pycache__ -type d -prune -not -path './.venv/*' -exec rm -rf {} +
