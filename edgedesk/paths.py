"""Stable, checkout-relative paths shared by launchers, services and tests."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"
TEMPLATES = FRONTEND / "templates"
EXAMPLES = ROOT / "examples"
