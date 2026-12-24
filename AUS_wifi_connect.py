#!/usr/bin/env python3
"""Brave/Chrome entry point for the AUS campus Wi-Fi auto-login script."""
from aus_wifi_core import run_cli

if __name__ == "__main__":
    raise SystemExit(run_cli("chromium"))
