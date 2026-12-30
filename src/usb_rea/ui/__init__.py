"""Local browser interface for usb-rea."""
from __future__ import annotations

from .control import ControlSession, build_control_schema, generate_control_app
from .diagrams import DEVICE_TYPES, detect_device_type, render_diagram
from .server import UIState, create_server, serve

__all__ = [
    "ControlSession",
    "DEVICE_TYPES",
    "UIState",
    "build_control_schema",
    "create_server",
    "detect_device_type",
    "generate_control_app",
    "render_diagram",
    "serve",
]
