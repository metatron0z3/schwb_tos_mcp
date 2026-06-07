.PHONY: auth smoke test lint serve-mcp serve-api install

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
