from .base import PackageManager
from .pip_manager import PipManager
from .npm_manager import NpmManager

ALL_MANAGERS = [PipManager, NpmManager]


def detect(project, **kwargs):
    """Return a manager instance for every ecosystem found in the project."""
    return [m(project, **kwargs) for m in ALL_MANAGERS if m.detect(project)]
