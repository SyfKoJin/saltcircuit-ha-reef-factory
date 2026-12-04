"""Lädt die reinen Python-Module der ATO-Integration ohne Home Assistant."""
import importlib
import os
import sys
import types

_DIR = os.path.join(os.path.dirname(__file__), "..", "custom_components", "reef_factory", "ato")
PACKAGE = "reef_factory_ato_plain"

if PACKAGE not in sys.modules:
    package = types.ModuleType(PACKAGE)
    package.__path__ = [os.path.abspath(_DIR)]  # der echte __init__ braucht Home Assistant
    sys.modules[PACKAGE] = package

protocol = importlib.import_module(f"{PACKAGE}.protocol")
relay = importlib.import_module(f"{PACKAGE}.relay")
dns = importlib.import_module(f"{PACKAGE}.dns")
