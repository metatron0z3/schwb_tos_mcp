.PHONY: auth smoke test lint serve-mcp serve-api install db-up db-down db-init collect backfill

install:
	uv sync --all-extras

# Phase 0: interactive OAuth flow — run once after registering at developer.schwab.com
auth:
	uv run python -m tos_core.auth

# Verify the stored token works and list accounts
smoke:
	uv run python -m tos_core.auth --smoke

test:
	uv run pytest tests/ -v

lint:
	uv run ruff check .
	uv run ruff format --check .

# Run the MCP server over stdio (for Claude Code / IDE integration)
serve-mcp:
	uv run python -m tos_mcp.server

# Run the FastAPI sidecar for marketai integration (Phase 4)
serve-api:
	uv run uvicorn tos_api.main:app --reload --port 8181

# Start QuestDB (port 9100 HTTP, 9009 ILP) and PostgreSQL (port 5433)
db-up:
	docker compose up -d

# Stop databases
db-down:
	docker compose down

# Create all QuestDB and PostgreSQL tables, seed watchlist
db-init:
	uv run python -m tos_core.db.migrations

# Run the data collection scheduler (chain snapshots, bars, IV surface)
collect:
	uv run python -m tos_core.collectors.scheduler

# Backfill historical data for a symbol: make backfill SYMBOL=TSLA
backfill:
	uv run python -m tos_core.collectors.backfill $(SYMBOL)
