# thinkorswim MCP — Build Plan

A Python MCP server for options-trading research, built on the **Charles Schwab Trader API** (the successor to thinkorswim/TD Ameritrade), with an optional thinkorswim-desktop automation module for real thinkscript scans, designed to plug into your existing **marketai** project.

---

## 0. Reality check (read this first)

Two facts shape the entire design:

1. **TD Ameritrade API is dead.** thinkorswim now lives under Charles Schwab. The only official programmatic path is the **Schwab Trader API (Individual)** at `developer.schwab.com` — OAuth 2.0, REST + WebSocket streaming. It covers quotes, price history, **option chains with Greeks**, accounts, positions, and orders. It is **live-trading only — no paper trading**, and there is no sandbox. Rate limit is ~**120 requests/min** (HTTP 429 on breach, back off 60s).

2. **thinkscript cannot run via any API.** It executes only inside the ToS desktop/web app. Since you chose to automate the ToS app, that becomes an isolated, best-effort module: a `pyautogui`-driven worker that opens saved scans/studies, triggers **Export**, and drops CSVs into a watched folder the MCP reads. It must run on a machine with the ToS desktop client installed and logged in (your box or a Windows VM). Treat it as fragile and quarantined — never on the critical path for the API-based tools.

The bulk of your options research (chains, Greeks, IV, history, screening) can be done robustly on the Schwab API. thinkscript automation is the optional cherry on top for studies you can't easily re-derive.

---

## 1. Target architecture

You have Python (ML/AI), a NestJS backend, an Angular frontend, and a Go streaming container. The MCP slots in as a Python service with clean boundaries to each.

```
                       ┌─────────────────────────────┐
                       │  Claude / Cowork / IDE agent │
                       └──────────────┬──────────────┘
                                      │ MCP (stdio / HTTP)
                       ┌──────────────▼──────────────┐
                       │   thinkorswim MCP (Python)   │
                       │   FastMCP server             │
                       │  ┌────────────────────────┐  │
                       │  │ schwab-py client wrap  │  │  REST: chains, quotes,
                       │  │ (auth + token store)   │──┼──► history, accounts
                       │  ├────────────────────────┤  │  (developer.schwab.com)
                       │  │ options analytics      │  │
                       │  │ (Greeks, IV rank, etc) │  │
                       │  ├────────────────────────┤  │
                       │  │ screener engine        │  │
                       │  ├────────────────────────┤  │      watch folder
                       │  │ ToS automation client  │◄─┼──── (CSV exports)
                       │  └────────────────────────┘  │            ▲
                       └───────┬──────────────┬───────┘            │
                               │ shared core  │              ┌─────┴──────┐
                               │ (importable) │              │ ToS-export │
                       ┌───────▼───────┐  ┌───▼─────────┐    │  worker    │
                       │ NestJS backend│  │ Go streaming│    │ (pyautogui │
                       │ (marketai API)│  │  container  │    │  + ToS app)│
                       └───────┬───────┘  └───┬─────────┘    └────────────┘
                               │              │ Schwab WebSocket stream
                       ┌───────▼───────┐      └──► real-time quotes/chains
                       │ Angular front │
                       └───────────────┘
```

**Key boundary decision:** build the Schwab logic as a plain importable Python package (`tos_core`) and put a thin MCP layer on top. That way the same core is callable three ways — by the MCP (for Claude/agents), by marketai's NestJS backend (via a small FastAPI/gRPC sidecar), and by your Go streamer (which can instead talk to the Schwab WebSocket directly; see Phase 5). Don't bury business logic inside MCP tool handlers.

---

## 2. Tech choices

| Concern | Choice | Why |
|---|---|---|
| MCP framework | **FastMCP (Python MCP SDK)** | Matches your ML stack; least friction. |
| Schwab client | **`schwab-py`** | Mature, handles OAuth refresh, REST + streaming; don't hand-roll auth. |
| Options math | `numpy`, `scipy`, `pandas`; `py_vollib`/`QuantLib` if you need your own Greeks/IV | API returns Greeks, but you'll want independent IV-rank/percentile + spread modeling. |
| ToS automation | `pyautogui` + a file watcher (`watchdog`) | Only way to drive the desktop app; export-to-CSV is the integration seam. |
| Token storage | Encrypted file or your existing secrets store | OAuth refresh token must persist and rotate. |
| Packaging | `uv`/`poetry`; Docker for the API sidecar | Reproducible; the ToS worker can't be containerized (needs the GUI). |

---

## 3. Phased roadmap

### Phase 0 — Access & auth (do this now; approval has lead time)
- Open a Schwab brokerage account if you don't have one (required to use the API).
- Register at `developer.schwab.com` → **My Apps** → request the **Trader API (Individual)** product. Manual approval is **1–3 business days**, so start here.
- Set Callback URL to `https://127.0.0.1` (or `https://127.0.0.1:8182` if you use schwab-py's helper). Capture **App Key** + **Secret**.
- Implement the OAuth 2.0 three-legged flow once via `schwab-py`, persist the refresh token, and verify auto-refresh. **Deliverable:** a `make auth` flow that produces a valid token and a `whoami`/account-number smoke test.

### Phase 1 — Core read-only MCP (the foundation)
Stand up `tos_core` + a FastMCP server exposing your three priorities:
- **Quotes & history** — `get_quote(symbols)`, `get_price_history(symbol, period, freq)`.
- **Option chains + Greeks** — `get_option_chain(symbol, strikes, expirations, contractType)` against `/marketdata/v1/chains`, returning strikes, bid/ask, IV, delta/gamma/theta/vega, OI, volume.
- **Analytics helpers** — `iv_rank(symbol)`, `iv_percentile`, `expected_move(symbol, expiration)`, `build_strategy(legs)` (verticals, iron condors, calendars) with net Greeks/credit/debit and breakevens.
- Cross-cutting: a rate-limit-aware request layer (token bucket at ~110/min to stay under 120), 429 backoff, response caching for slow-changing data (chains intraday, history EOD).

**Deliverable:** Claude can answer "show me SPY 30-delta put spreads expiring next Friday with their Greeks and breakevens."

### Phase 2 — Screening / scanning engine
- A declarative scan spec (YAML/JSON): universe + filters (IV rank > X, unusual volume, price/technical triggers, earnings proximity, delta/OI thresholds).
- Run scans by fanning out chain/quote/history calls across a watchlist, respecting the rate limiter (batch + cache aggressively — this is where you'll hit 429s).
- MCP tools: `run_scan(scan_name)`, `list_scans`, `save_scan(spec)`.
- Re-implement your most-used thinkscript filters here in Python (IV rank, momentum, squeeze, etc.) — this is the robust replacement for thinkscript scans and the part that integrates cleanly with marketai.

**Deliverable:** `run_scan("high_iv_rank_premium_sellers")` returns ranked candidates with the metrics that drove the match.

### Phase 3 — thinkorswim automation module (optional, isolated)
For studies you genuinely can't re-derive in code:
- A standalone `tos-export-worker` (separate process, runs on the machine with ToS desktop logged in).
- It uses `pyautogui` to open named saved scans/studies, trigger **Export**, and write CSVs to a watched folder. Reference pattern: the `TOS-Auto-Export` project on GitHub.
- The MCP side only does `request_tos_scan(name)` → enqueue → poll the watch folder via `watchdog` → parse the CSV → return rows. The MCP never touches the GUI.
- Harden with: idempotent file naming, timeouts, a "ToS not running / not logged in" health check, and a clear fallback message so a flaky GUI never breaks API-based tools.

**Deliverable:** `request_tos_scan("MyCustomSqueeze")` returns the same rows you'd see in the ToS Scan tab, sourced from an exported CSV.

### Phase 4 — marketai integration
- Expose `tos_core` to NestJS via a thin **FastAPI** (or gRPC) sidecar — REST endpoints mirroring the MCP tools. NestJS calls it; Angular renders it. (Keep one source of truth: MCP and the sidecar both import `tos_core`.)
- Decide ownership of streaming vs request/response: **the MCP/sidecar owns request/response** (chains, scans, analytics); **the Go container owns the live WebSocket stream** (Phase 5).
- Add an auth/secrets boundary so marketai never sees raw Schwab tokens — the Python service holds them.

### Phase 5 — Streaming (leverage your Go container)
- Schwab provides a **WebSocket streamer** for real-time quotes/chains. Your Go container is the natural home — subscribe, normalize, and fan out to marketai (and optionally back into the MCP for live-aware tools).
- `schwab-py` has a streaming client if you'd rather prototype the stream in Python first, then port the hot path to Go.

---

## 4. Repo layout (suggested)

```
thinkorswim_mcp/
├── PLAN.md
├── pyproject.toml
├── tos_core/                 # importable business logic (no MCP/HTTP here)
│   ├── auth.py               # OAuth + token store (schwab-py)
│   ├── client.py             # rate-limited Schwab REST wrapper
│   ├── chains.py             # option chain fetch + Greeks normalization
│   ├── analytics.py          # IV rank, expected move, strategy builder
│   └── screener/             # scan specs + engine
├── tos_mcp/                  # FastMCP server (thin tool handlers → tos_core)
│   └── server.py
├── tos_api/                  # FastAPI/gRPC sidecar for marketai (thin → tos_core)
│   └── main.py
├── tos_export_worker/        # pyautogui worker (runs where ToS desktop lives)
│   └── worker.py
└── tests/
```

---

## 5. Risks & mitigations

- **No paper trading / live-only API.** Keep the MCP **read-only** until well past Phase 4; gate any order-placement tool behind an explicit confirmation flag and a kill switch. For backtesting, use historical data + your own simulator, not live orders.
- **Rate limits (120/min).** Centralize all calls through one token-bucket client; cache chains intraday and history EOD; design scans to batch. This is the most common failure mode.
- **ToS automation fragility.** UI automation breaks on app updates, resolution changes, and session timeouts. Quarantine it (Phase 3), health-check it, and never let it block API tools.
- **Token security.** Encrypt the refresh token at rest; never expose it to NestJS/Angular/Go — only the Python service holds Schwab credentials.
- **ToS desktop dependency.** The export worker needs a always-on, logged-in ToS session (a dedicated Windows VM is the cleanest setup).

---

## 6. Immediate next steps

1. **Today:** apply for the Schwab Trader API (1–3 day approval) — the long pole.
2. Scaffold the repo (`tos_core` + `tos_mcp`), wire `schwab-py`, complete Phase 0 auth + smoke test.
3. Build Phase 1 chain/quote/history tools and validate Greeks against the ToS app for a couple of tickers.
4. List the 3–5 thinkscript scans you rely on most — we'll decide which to re-implement in Python (Phase 2) vs automate via export (Phase 3).

---

### Sources
- [Charles Schwab Developer Portal](https://developer.schwab.com/)
- [Trader API — Individual](https://developer.schwab.com/products/trader-api--individual)
- [Does thinkorswim Have an API? (Schwab Migration Guide)](https://www.aurascience.blog/does-thinkorswim-have-an-api)
- [schwab-py — Streaming Client docs](https://schwab-py.readthedocs.io/en/latest/streaming.html)
- [TOS-Auto-Export (desktop export automation)](https://github.com/TreyThomas93/TOS-Auto-Export)
- [thinkScript IDE (official)](https://toslc.thinkorswim.com/center/howToTos/thinkManual/Tools/thinkScript-IDE)
