"""Load the HA-free modules (logic, tracking, migration, const) and the controller without HA.

The controller modules import Home Assistant; `ha_stubs` provides stand-ins for the
few HA names they use (see tests/test_controller.py).

The component folder is registered as a bare package `sp_pkg` (its __init__.py,
which needs Home Assistant, is not executed). The folder is not put on sys.path:
its select.py would shadow the standard library module `select`.
"""

import importlib
import pathlib
import sys
import types

import ha_stubs

ha_stubs.install()

_COMPONENT = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "smart_pool_pump"

_pkg = types.ModuleType("sp_pkg")
_pkg.__path__ = [str(_COMPONENT)]
sys.modules["sp_pkg"] = _pkg

logic = importlib.import_module("sp_pkg.logic")
tracking = importlib.import_module("sp_pkg.tracking")
migration = importlib.import_module("sp_pkg.migration")
const = importlib.import_module("sp_pkg.const")
price_plan = importlib.import_module("sp_pkg.price_plan")
controller = importlib.import_module("sp_pkg.controller")
