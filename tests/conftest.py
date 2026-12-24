"""Stand-ins for the device libraries, so that no test uses a real device."""

import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))


def _module(name, **attrs):
    module = ModuleType(name)
    vars(module).update(attrs)
    sys.modules[name] = module
    return module


class Key:
    """A special key"""

    def __init__(self, name):
        self.name = name


_module(
    "pynput",
    keyboard=_module("pynput.keyboard", Key=Key, Listener=None),
    mouse=_module("pynput.mouse", Listener=None, Button=SimpleNamespace()),
)
_module("sounddevice", InputStream=None, OutputStream=None)
