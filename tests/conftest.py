"""Load the HA-free modules (logic, tracking, migration, const) without HA.

The component folder is registered as a bare package `sp_pkg` (its __init__.py,
which needs Home Assistant, is not executed). The folder is not put on sys.path:
its select.py would shadow the standard library module `select`.
"""

import importlib
import pathlib
import sys
import types

_COMPONENT = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "smart_pool_pump"

_pkg = types.ModuleType("sp_pkg")
_pkg.__path__ = [str(_COMPONENT)]
sys.modules["sp_pkg"] = _pkg

logic = importlib.import_module("sp_pkg.logic")
tracking = importlib.import_module("sp_pkg.tracking")
migration = importlib.import_module("sp_pkg.migration")
const = importlib.import_module("sp_pkg.const")
