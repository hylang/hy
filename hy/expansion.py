"""Track when code is running inside a macro expansion."""

from contextlib import contextmanager
from contextvars import ContextVar

_expansion_active = ContextVar("hy_expansion_active", default=False)


def expansion_active():
    """Return whether the current context is executing a macro expansion."""
    return _expansion_active.get()


@contextmanager
def _expansion_context():
    token = _expansion_active.set(True)
    try:
        yield
    finally:
        _expansion_active.reset(token)
