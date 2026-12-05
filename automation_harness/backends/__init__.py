"""Backend public imports without eagerly loading desktop implementations."""
from .base import ExecutionBackend

__all__ = ["ExecutionBackend", "LiveDesktopBackend", "ProtectedBackend", "ReferenceBackend"]


def __getattr__(name):
    # Preserve `from automation_harness.backends import LiveDesktopBackend`
    # while allowing generic runtime imports to remain headless.
    modules = {
        "LiveDesktopBackend": ".live_desktop",
        "ProtectedBackend": ".protected",
        "ReferenceBackend": ".reference",
    }
    if name not in modules:
        raise AttributeError(name)
    from importlib import import_module
    value = getattr(import_module(modules[name], __name__), name)
    globals()[name] = value
    return value
