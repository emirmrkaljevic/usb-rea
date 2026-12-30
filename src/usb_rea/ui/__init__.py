"""Local browser interface for usb-rea."""
from __future__ import annotations

from .diagrams import DEVICE_TYPES, detect_device_type, render_diagram
from .server import UIState, create_server, serve

__all__ = [
    "DEVICE_TYPES",
    "UIState",
    "create_server",
    "detect_device_type",
    "render_diagram",
    "serve",
]
