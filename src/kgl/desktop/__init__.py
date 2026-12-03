"""Optional desktop session management (Kaggle SDK adapter and launcher state)."""
from .kaggle import KaggleAdapterError, KaggleSessions, PINNED_SDK, inspect_sdk
from .launcher import CORE_ERROR_CODES, CORE_PHASES, LaunchError, Launcher, Record, parse_notebook

__all__ = [
    "CORE_ERROR_CODES",
    "CORE_PHASES",
    "KaggleAdapterError",
    "KaggleSessions",
    "LaunchError",
    "Launcher",
    "PINNED_SDK",
    "Record",
    "inspect_sdk",
    "parse_notebook",
]
