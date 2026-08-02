#!/usr/bin/env python3
"""Validate the isolated Playwright runtime without accessing Google Flights."""

from __future__ import annotations

import json
import sys
from pathlib import Path


MISSING_PACKAGE = 10
MISSING_BROWSER = 11
BROWSER_RUNTIME_FAILURE = 12


def report(status: str, category: str, detail: str, exit_code: int) -> int:
    print(
        json.dumps(
            {
                "status": status,
                "category": category,
                "detail": detail,
                "python": sys.executable,
            }
        ),
        file=sys.stderr,
    )
    return exit_code


def main() -> int:
    try:
        from playwright.sync_api import Error as PlaywrightError
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        return report("error", "missing-python-package", str(exc), MISSING_PACKAGE)

    try:
        with sync_playwright() as playwright:
            executable = Path(playwright.chromium.executable_path)
            if not executable.is_file():
                return report(
                    "error",
                    "missing-browser-binary",
                    f"Chromium is not installed at {executable}",
                    MISSING_BROWSER,
                )
            browser = playwright.chromium.launch(headless=True)
            browser.close()
    except PlaywrightError as exc:
        detail = str(exc)
        category = (
            "missing-browser-binary"
            if "executable doesn't exist" in detail.casefold()
            else "browser-runtime-failure"
        )
        exit_code = MISSING_BROWSER if category == "missing-browser-binary" else BROWSER_RUNTIME_FAILURE
        return report("error", category, detail, exit_code)
    except Exception as exc:
        return report(
            "error",
            "browser-runtime-failure",
            f"{type(exc).__name__}: {exc}",
            BROWSER_RUNTIME_FAILURE,
        )

    return report("ok", "ready", "Playwright and Chromium launched successfully", 0)


if __name__ == "__main__":
    raise SystemExit(main())
