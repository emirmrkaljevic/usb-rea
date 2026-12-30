"""Offline catalog of devices documented in the usb-rea case studies.

Each entry points at one case study in docs/case-studies and maps the device to
one of the drafting drawings used by the local browser interface.
"""
from __future__ import annotations

from .diagrams import DEVICE_TYPES, render_diagram

CATEGORIES = (
    ("mice", "Mice"),
    ("headsets", "Headsets"),
    ("coolers", "Coolers & Fans"),
    ("lcd", "LCD Screens"),
    ("rgb", "RGB & Lighting"),
    ("psu", "Power Supplies"),
    ("keypads", "Keypads"),
)

_CATEGORY_TYPE = {
    "mice": "mouse",
    "headsets": "headset",
    "coolers": "fan",
    "lcd": "lcd",
    "rgb": "lamp",
    "psu": "psu",
    "keypads": "keypad",
}

# (id, name, brand, category, vid_pid, summary)
_ROWS: tuple[tuple[str, str, str, str, str, str], ...] = (
    # Mice
    ("steelseries-rival-3", "SteelSeries Rival 3", "SteelSeries", "mice", "1038:1824",
     "Sets the DPI sensitivity, the polling rate and the colour of each lighting zone."),
    ("steelseries-rival-100", "SteelSeries Rival 100 / Rival 105", "SteelSeries", "mice", "1038:1702",
     "Sets two DPI presets, the polling rate, the LED colour and light effect."),
    ("steelseries-rival-110", "SteelSeries Rival 110 / Rival 106", "SteelSeries", "mice", "1038:1729",
     "Sets two DPI presets, the polling rate, the LED colour and light effect."),
    ("steelseries-rival-300", "SteelSeries Rival 300 / Rival", "SteelSeries", "mice", "1038:1710",
     "Sets two DPI presets, the polling rate and the logo and wheel colours."),
    ("steelseries-rival-600", "SteelSeries Rival 600", "SteelSeries", "mice", "1038:1724",
     "Sets two DPI presets, the polling rate and the wheel and logo colours."),
    ("steelseries-prime", "SteelSeries Prime", "SteelSeries", "mice", "1038:182e",
     "Sets the DPI sensitivity, the polling rate, the LED colour and brightness."),
    ("steelseries-aerox-3", "SteelSeries Aerox 3", "SteelSeries", "mice", "1038:1836",
     "Sets the DPI sensitivity, the polling rate and the top, middle and bottom LED colours."),
    ("redragon-m693", "Redragon M693-RGB", "Redragon", "mice", "25a7:fa7b",
     "Sets the DPI levels, the polling rate and the lighting of the mouse."),
    ("redragon-x39-pro", "Redragon / E-YOOSO X-39 PRO", "Redragon", "mice", "36b7:fd13",
     "Sets the DPI levels, the polling rate and the lighting of the mouse."),
    ("attack-shark-x11", "Attack Shark X11", "Attack Shark", "mice", "1d57:fa55",
     "Sets the DPI levels, the polling rate and the lighting of the mouse."),
    # Headsets
    ("steelseries-arctis-1", "SteelSeries Arctis 1 Wireless", "SteelSeries", "headsets", "1038:12b3",
     "Sets the sidetone level and the inactive time before the headset turns off."),
    ("steelseries-arctis-7", "SteelSeries Arctis 7", "SteelSeries", "headsets", "1038:12ad",
     "Sets the sidetone, the inactive time and the lights, and reports the battery."),
    ("steelseries-arctis-7-plus", "SteelSeries Arctis 7+", "SteelSeries", "headsets", "1038:220e",
     "Sets the sidetone, the inactive time and the equalizer."),
    ("steelseries-arctis-9", "SteelSeries Arctis 9", "SteelSeries", "headsets", "1038:12c2",
     "Sets the sidetone and the inactive time, and reports the battery."),
    ("steelseries-arctis-nova-7", "SteelSeries Arctis Nova 7", "SteelSeries", "headsets", "1038:227e",
     "Sets the sidetone, microphone volume, inactive time and equalizer."),
    ("steelseries-arctis-nova-pro-wireless", "SteelSeries Arctis Nova Pro Wireless", "SteelSeries", "headsets", "1038:12e0",
     "Sets the sidetone, the lights, the inactive time and the equalizer."),
    ("logitech-g933", "Logitech G933 / G633 family", "Logitech", "headsets", "046d:0a5b",
     "Sets the sidetone level and the lights, and reports the battery."),
    ("logitech-g535", "Logitech G535", "Logitech", "headsets", "046d:0ac4",
     "Sets the sidetone level and the inactive time, and reports the battery."),
    ("logitech-g930", "Logitech G930", "Logitech", "headsets", "046d:0a1f",
     "Sets the sidetone level and reports the battery."),
    ("corsair-void", "Corsair Void Wireless", "Corsair", "headsets", "1b1c:1b27",
     "Sets the sidetone, the lights and the notification sound, and reports the battery."),
    ("hyperx-cloud-alpha-wireless", "HyperX Cloud Alpha Wireless", "HyperX", "headsets", "03f0:098d",
     "Sets the sidetone, the inactive time and the voice prompts, and reports the battery."),
    ("roccat-elo-7.1-air", "ROCCAT Elo 7.1 Air", "ROCCAT", "headsets", "1e7d:3a37",
     "Sets the inactive time and the colour of the lights."),
    ("sennheiser-gsp370", "EPOS Sennheiser GSP 370", "Sennheiser", "headsets", "1395:009a",
     "Sets the headset settings and reports the battery."),
    ("sony-inzone-h5", "Sony INZONE H5", "Sony", "headsets", "054c:0ebf",
     "Sets the sidetone and microphone volume, and reports the battery and chat mix."),
    # Coolers and fans
    ("aquacomputer-d5next", "Aquacomputer D5 Next", "Aquacomputer", "coolers", "0c70:f00e",
     "Controls the pump and reads its speed and temperatures."),
    ("aquacomputer-quadro", "Aquacomputer Quadro", "Aquacomputer", "coolers", "0c70:f00d",
     "Controls fan channels and reads fan speeds and temperatures."),
    ("aquacomputer-octo", "Aquacomputer Octo", "Aquacomputer", "coolers", "0c70:f011",
     "Controls fan channels and reads fan speeds and temperatures."),
    ("asetek-690lc", "Asetek 690LC / EVGA CLC", "Asetek", "coolers", "2433:b200",
     "Controls the pump, the fans and the lighting of the liquid cooler."),
    ("corsair-commander-core", "Corsair Commander Core", "Corsair", "coolers", "1b1c:0c1c",
     "Controls fan speeds and RGB lighting channels."),
    ("corsair-commander-pro", "Corsair Commander Pro", "Corsair", "coolers", "1b1c:0c10",
     "Controls fan speeds and RGB lighting channels."),
    ("corsair-h110i-gt", "Corsair H110i GT", "Corsair", "coolers", "1b1c:0c04",
     "Controls the pump, the fans and the pump lighting."),
    ("corsair-hydro-platinum", "Corsair Hydro H100i Platinum", "Corsair", "coolers", "1b1c:0c18",
     "Controls the pump, the fans and the lighting of the liquid cooler."),
    ("corsair-hydro-pro", "Corsair Hydro H100i / H115i / H150i Pro", "Corsair", "coolers", "1b1c:0c15",
     "Controls the pump, the fans and the lighting of the liquid cooler."),
    ("lianli-uni", "Lian Li Uni SL", "Lian Li", "coolers", "0cf2:a100",
     "Controls fan speeds and the lighting of the fan groups."),
    ("nzxt-control-hub", "NZXT Control Hub", "NZXT", "coolers", "1e71:2022",
     "Controls fan speeds and LED colours, and reports fan speeds."),
    ("nzxt-kraken-x2", "NZXT Kraken X42 / X52 / X62 / X72", "NZXT", "coolers", "1e71:170e",
     "Controls the pump, the fans and the ring lighting."),
    ("nzxt-kraken-x3", "NZXT Kraken X53 / X63 / X73", "NZXT", "coolers", "1e71:2007",
     "Controls the pump duty and ring colour, and reports pump speed and liquid temperature."),
    ("nzxt-smart-device-v2", "NZXT Smart Device V2", "NZXT", "coolers", "1e71:2006",
     "Controls fan speeds and lighting effects, and reports fan speeds."),
    ("asus-ryujin", "ASUS ROG Ryujin II / III", "ASUS", "coolers", "0b05:1988",
     "Controls the pump, the fans and the display of the liquid cooler."),
    # LCD screens
    ("lianli-ga2-lcd", "Lian Li GA II LCD", "Lian Li", "lcd", "0416:7395",
     "Controls the fan and pump duty of the cooler with an LCD."),
    ("asus-tuf-lc3", "ASUS TUF Gaming LC III LCD", "ASUS", "lcd", "0b05:1c7b",
     "Sets the screen brightness and streams pictures to the LCD."),
    ("turing-smart-screen", "Turing Smart Screen 3.5 inch", "Turing", "lcd", "1a86:5722",
     "Sets brightness, orientation and power, and draws pictures on the screen."),
    ("thermalright-ali-lcd", "Thermalright LCD 480x480", "Thermalright", "lcd", "0418:5304",
     "Streams pictures to the 480x480 LCD panel."),
    ("jungle-leopard-9.16", "Jungle Leopard HD 9.16 inch panel", "Jungle Leopard", "lcd", "33c3:7788",
     "Shows pictures and device information on the wide LCD panel."),
    # RGB and lighting
    ("aquacomputer-farbwerk360", "Aquacomputer Farbwerk 360", "Aquacomputer", "rgb", "0c70:f010",
     "Sets the colours and effects of the RGB channels."),
    ("asus-aura-led", "ASUS Aura LED Controller", "ASUS", "rgb", "0b05:19af",
     "Sets the colours and effects of the RGB headers."),
    ("rgb-fusion2", "Gigabyte RGB Fusion 2.0", "Gigabyte", "rgb", "048d:5702",
     "Sets the colours and effects of the RGB zones."),
    # Power supplies
    ("corsair-hid-psu", "Corsair HX1200i HID PSU", "Corsair", "psu", "1b1c:1c08",
     "Reads voltages, currents, power and temperatures, and controls the fan."),
    ("nzxt-epsu", "NZXT E-series PSU", "NZXT", "psu", "7793:5911",
     "Reads voltages, currents, power and temperatures of the power supply."),
    # Keypads
    ("sayodevice-o3c", "SayoDevice O3C", "SayoDevice", "keypads", "8089:0009",
     "Configures the three keys and the rotary knob of the macro keypad."),
)


def _entry(row: tuple[str, str, str, str, str, str]) -> dict:
    ident, name, brand, category, vid_pid, summary = row
    label = dict(CATEGORIES)[category]
    return {
        "id": ident,
        "name": name,
        "brand": brand,
        "category": category,
        "category_label": label,
        "device_type": _CATEGORY_TYPE[category],
        "vid_pid": vid_pid,
        "summary": summary,
    }


DEVICES = tuple(_entry(r) for r in _ROWS)


def _matches(device: dict, query: str) -> bool:
    words = query.lower().replace(":", " ").split()
    hay = " ".join([
        device["name"], device["brand"], device["category_label"],
        device["vid_pid"], device["vid_pid"].replace(":", " "),
    ]).lower()
    return all(w in hay for w in words)


def catalog(query: str = "", category: str = "") -> dict:
    """Return categories with counts and the devices matching the filters."""
    q = (query or "").strip()[:100]
    cat = (category or "").strip().lower()
    devices = [d for d in DEVICES if (not cat or d["category"] == cat) and (not q or _matches(d, q))]
    counts = {key: sum(1 for d in DEVICES if d["category"] == key) for key, _ in CATEGORIES}
    return {
        "categories": [{"id": key, "label": label, "count": counts[key]} for key, label in CATEGORIES],
        "devices": devices,
        "total": len(DEVICES),
        "diagrams": {kind: render_diagram(kind) for kind in DEVICE_TYPES},
    }
