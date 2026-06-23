"""Shared paths for the isolated 2026-06-12 working copy."""

from __future__ import annotations

from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parent
RUNTIME_OUTPUTS_DIR = PROJECT_ROOT / "runtime_outputs"
TRUTHSOCIAL_PROFILE_DIR = RUNTIME_OUTPUTS_DIR / "browser_profiles" / "truthsocial"


def runtime_file(name: str) -> Path:
    return RUNTIME_OUTPUTS_DIR / name
