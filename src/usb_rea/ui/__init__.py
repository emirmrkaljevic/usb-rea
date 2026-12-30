"""Local browser interface for usb-rea."""
from __future__ import annotations

from .diagrams import DEVICE_TYPES, detect_device_type, render_diagram

__all__ = [
    "DEVICE_TYPES",
    "detect_device_type",
    "render_diagram",
]
