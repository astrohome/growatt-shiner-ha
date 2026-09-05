"""Load the API client without dragging in Home Assistant.

``custom_components/growatt_shiner/__init__.py`` imports Home Assistant, so a
plain ``from growatt_shiner.api import ...`` only works inside a running HA.
These command line helpers just want ``api.py``, so load that one file directly.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

API_PATH = (
    Path(__file__).resolve().parents[1]
    / "custom_components"
    / "growatt_shiner"
    / "api.py"
)


def load_api() -> ModuleType:
    """Import api.py as a standalone module."""
    spec = importlib.util.spec_from_file_location("growatt_shiner_api", API_PATH)
    if spec is None or spec.loader is None:
        raise ImportError(f"could not load {API_PATH}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module
