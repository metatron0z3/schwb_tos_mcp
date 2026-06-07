"""thinkorswim desktop export worker (Phase 3).

This is a STUB. Full implementation is Phase 3.

Intended design:
  - Runs as a separate process on the machine with ToS desktop installed + logged in
  - Uses pyautogui to open a saved scan by name, trigger Export, save to CSV
  - Watches the export folder for the file and signals the MCP
  - The MCP never touches the GUI — it only reads from the watch folder

Reference: https://github.com/TreyThomas93/TOS-Auto-Export

Requirements for Phase 3:
    uv sync --extra tos   (installs pyautogui + Pillow)

This file is NOT imported by the MCP server. It is a standalone worker.
"""
from __future__ import annotations

import os
import time
from pathlib import Path

_EXPORT_DIR = Path(os.environ.get("TOS_EXPORT_DIR", Path.home() / ".tos" / "exports"))


def _ensure_export_dir() -> Path:
    _EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    return _EXPORT_DIR


def export_scan(scan_name: str, timeout: float = 60.0) -> Path:
    """Open a saved ToS scan, trigger Export, and return the path of the saved CSV.

    Phase 3 stub — raises NotImplementedError until pyautogui automation is wired.
    """
    raise NotImplementedError(
        "ToS export worker is not implemented yet (Phase 3). "
        "Use the Schwab API-based screener instead (screen_run_scan)."
    )


def watch_for_export(scan_name: str, timeout: float = 120.0) -> Path | None:
    """Poll the export directory for a CSV named after scan_name.

    Returns the Path when found, or None on timeout.
    """
    export_dir = _ensure_export_dir()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        candidates = list(export_dir.glob(f"{scan_name}*.csv"))
        if candidates:
            return max(candidates, key=lambda p: p.stat().st_mtime)
        time.sleep(2.0)
    return None


if __name__ == "__main__":
    print("ToS export worker (Phase 3 stub). Nothing to run yet.")
