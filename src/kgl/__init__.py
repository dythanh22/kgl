"""kgl - drive a Kaggle GPU notebook runtime from your own machine."""

__version__ = "0.2.0rc3"

from .client.files import download_file, upload_file
from .client.infer import infer_chat
from .client.model_fetch import read_preset
from .client.worker import (
    StartRequest,
    StartResult,
    StopResult,
    health as worker_health,
    start as start_worker,
    stop as stop_worker,
)
from .core.config import Settings
from .core.errors import KglError, ServeError
from .core.state import SessionStore
from .transport.runtime import Runtime

__all__ = [
    "Settings",
    "SessionStore",
    "Runtime",
    "upload_file",
    "download_file",
    "infer_chat",
    "KglError",
    "ServeError",
    "StartRequest",
    "StartResult",
    "StopResult",
    "start_worker",
    "worker_health",
    "stop_worker",
    "read_preset",
]
