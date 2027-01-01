"""Look up a USB VID:PID before capturing: has someone already documented this device's protocol?

Offline first. The answer comes from a table of devices whose protocol an open-source project
already implements (liquidctl, rivalcfg, turing-smart-screen-python, linux-thermalright-lcd-control,
a curated OpenRGB set, a curated OpenRazer set, a curated HeadsetControl set, and usb-rea's own case studies), plus vendor and product names from a local
usb.ids file when one is installed (usbutils/hwdata ship it). `online=True` also asks
OpenDeviceDB (https://opendevicedb.org, its read-only static API); without a network that part just
reports the error and the offline answer stays as it is.

A matching USB ID is a hint, not proof: vendors reuse IDs across revisions and generic chips
(a WCH serial bridge, for example) carry the same ID in unrelated products. Each table entry cites
the public source file it was taken from.
"""
from __future__ import annotations
import json
import os
import re
from pathlib import Path

LIQUIDCTL = "https://github.com/liquidctl/liquidctl/blob/main/liquidctl/driver/"
RIVALCFG = "https://github.com/flozz/rivalcfg/blob/master/rivalcfg/devices/"
TURING = "https://github.com/mathoudebine/turing-smart-screen-python"
THERMALRIGHT = "https://github.com/rejeb/linux-thermalright-lcd-control"
THERMALRIGHT_SRC = THERMALRIGHT + "/blob/master/src/thermalright_lcd_control/"
OPENRGB = "https://github.com/CalcProgrammer1/OpenRGB/blob/master/Controllers/"
OPENRAZER = "https://github.com/openrazer/openrazer/blob/master/driver/"
HEADSETCONTROL = "https://github.com/Sapd/HeadsetControl/blob/master/lib/devices/"
DOCS = "https://github.com/emirmrkaljevic/usb-rea/blob/main/docs/"

VENDORS = {
    0x0416: "Winbond Electronics Corp.",
    0x048D: "ITE Tech. Inc.",
    0x054C: "Sony Corp.",
    0x0B05: "ASUSTek Computer, Inc.",
    0x0C70: "Aqua Computer GmbH",
    0x0CF2: "Lian Li",
    0x0DB0: "Micro Star International",
    0x1038: "SteelSeries ApS",
    0x1395: "Sennheiser Communications",
    0x1A86: "QinHeng Electronics",
    0x1B1C: "Corsair",
    0x1D6B: "Linux Foundation",
    0x1E71: "NZXT",
    0x1E7D: "ROCCAT",
    0x1532: "Razer USA, Ltd",
    0x2433: "Asetek",
    0x2516: "Cooler Master",
    0x264A: "Thermaltake",
    0x0525: "Netchip Technology, Inc.",
}


def _p(name, url, note=""):
    return {"project": name, "url": url, "note": note}


def _liq(driver, note=""):
    return _p("liquidctl", LIQUIDCTL + driver, note)


def _riv(module, note="DPI, polling rate, lighting"):
    return _p("rivalcfg", RIVALCFG + module, note)


def _tur(note=""):
    return _p("turing-smart-screen-python", TURING, note)


def _trl(path, note=""):
    return _p("linux-thermalright-lcd-control", THERMALRIGHT_SRC + path, note)


def _rgb(controller, note="RGB lighting"):
    return _p("OpenRGB", OPENRGB + controller, note)


def _orz(source, note=""):
    return _p("OpenRazer", OPENRAZER + source, note)


def _hsc(header, note=""):
    return _p("HeadsetControl", HEADSETCONTROL + header, note)


def _dev(vid, pid, name, projects, limits=None):
    entry = {"name": name, "projects": list(projects)}
    if limits:
        entry["limits"] = limits
    KNOWN[(vid, pid)] = entry


# (vid, pid) -> name, projects that implement or document the protocol, and limits worth knowing
# IDs below are copied from the cited public sources (not from private captures).
KNOWN: dict[tuple[int, int], dict] = {}


# liquidctl kraken2.py: https://github.com/liquidctl/liquidctl/blob/main/liquidctl/driver/kraken2.py
_dev(0x1E71, 0x170E, "NZXT Kraken X (X42, X52, X62 or X72)", [
    _liq("kraken2.py", "fan/pump duty, lighting, status"),
    _rgb("NZXTKrakenController/NZXTKrakenControllerDetect.cpp"),
    _p("usb-rea case study", DOCS + "case-studies/nzxt-kraken-x2.md",
       "unsolicited status reports, fan/pump duty, GRB logo + 8x RGB ring, 2-packet fading"),
    _p("usb-rea validation", DOCS + "VALIDATION.md", "fan duty command recovered byte for byte")])
_dev(0x1E71, 0x1715, "NZXT Kraken M22", [_liq("kraken2.py"), _rgb("NZXTKrakenController/NZXTKrakenControllerDetect.cpp")])

# liquidctl kraken3.py: https://github.com/liquidctl/liquidctl/blob/main/liquidctl/driver/kraken3.py
KX3 = _p("usb-rea case study", DOCS + "case-studies/nzxt-kraken-x3.md",
         "ground truth: status reports sent every 0.5 s, pump duty curve, ring colour as g r b")
_dev(0x1E71, 0x2007, "NZXT Kraken X (X53, X63 or X73)", [_liq("kraken3.py"), KX3])
_dev(0x1E71, 0x2014, "NZXT Kraken X (X53, X63 or X73)", [_liq("kraken3.py"), KX3])
_dev(0x1E71, 0x3008, "NZXT Kraken Z (Z53, Z63 or Z73)", [_liq("kraken3.py", "includes the 320x320 LCD")])
_dev(0x1E71, 0x300C, "NZXT Kraken 2023 Elite", [_liq("kraken3.py")],
     limits="liquidctl marks this match as broken")
_dev(0x1E71, 0x300E, "NZXT Kraken 2023", [_liq("kraken3.py")])
_dev(0x1E71, 0x3012, "NZXT Kraken 2024 Elite RGB", [_liq("kraken3.py"),
     _rgb("NZXTHue2Controller/NZXTHue2ControllerDetect.cpp")])
_dev(0x1E71, 0x3014, "NZXT Kraken 2024 Plus", [_liq("kraken3.py")])

# liquidctl hydro_platinum.py: https://github.com/liquidctl/liquidctl/blob/main/liquidctl/driver/hydro_platinum.py
HP = [_liq("hydro_platinum.py"), _rgb("CorsairHydroPlatinumController/CorsairHydroPlatinumControllerDetect.cpp")]
_dev(0x1B1C, 0x0C18, "Corsair Hydro H100i Platinum", HP + [
    _p("usb-rea case study", DOCS + "case-studies/corsair-hydro-platinum.md", "CRC8 and sequence counter recovered")])
_dev(0x1B1C, 0x0C19, "Corsair Hydro H100i Platinum SE", HP)
_dev(0x1B1C, 0x0C17, "Corsair Hydro H115i Platinum", HP)
_dev(0x1B1C, 0x0C29, "Corsair Hydro H60i Pro XT", HP)
_dev(0x1B1C, 0x0C20, "Corsair Hydro H100i Pro XT", HP)
_dev(0x1B1C, 0x0C21, "Corsair Hydro H115i Pro XT", HP)
_dev(0x1B1C, 0x0C22, "Corsair Hydro H150i Pro XT", HP)
_dev(0x1B1C, 0x0C35, "Corsair iCUE H100i Elite RGB", HP)
_dev(0x1B1C, 0x0C36, "Corsair iCUE H115i Elite RGB", HP)
_dev(0x1B1C, 0x0C37, "Corsair iCUE H150i Elite RGB", HP)
_dev(0x1B1C, 0x0C40, "Corsair iCUE H100i Elite RGB (White)", HP)
_dev(0x1B1C, 0x0C41, "Corsair iCUE H150i Elite RGB (White)", HP)
# OpenRGB lists this Platinum-family PID; liquidctl hydro_platinum.py does not (as of the copy used here)
_dev(0x1B1C, 0x0C2D, "Corsair Hydro H100i Pro XT V2",
     [_rgb("CorsairHydroPlatinumController/CorsairHydroPlatinumControllerDetect.cpp")])

# liquidctl asetek.py / asetek_pro.py / coolit.py
_dev(0x2433, 0xB200, "Asetek 690LC (EVGA CLC or NZXT Kraken X, depending on the driver)",
     [_liq("asetek.py"),
      _p("usb-rea case study", DOCS + "case-studies/asetek-690lc.md",
         "USBXpress vendor control handshake/prefix, bulk fan/pump/LED commands and non-adjacent split-decimal temp")],
     limits="the same ID is used by more than one Asetek 690LC rebrand; liquidctl has separate drivers")
_dev(0x1B1C, 0x0C02, "Corsair Hydro H80i GT", [_liq("asetek.py")])
_dev(0x1B1C, 0x0C03, "Corsair Hydro H100i GTX", [_liq("asetek.py")])
_dev(0x1B1C, 0x0C07, "Corsair Hydro H110i GTX", [_liq("asetek.py")])
_dev(0x1B1C, 0x0C08, "Corsair Hydro H80i v2", [_liq("asetek.py")])
_dev(0x1B1C, 0x0C09, "Corsair Hydro H100i v2", [_liq("asetek.py")])
_dev(0x1B1C, 0x0C0A, "Corsair Hydro H115i", [_liq("asetek.py")])
_dev(0x1B1C, 0x0C12, "Corsair Hydro H150i Pro", [_liq("asetek_pro.py")])
_dev(0x1B1C, 0x0C13, "Corsair Hydro H115i Pro", [_liq("asetek_pro.py")])
_dev(0x1B1C, 0x0C15, "Corsair Hydro H100i Pro", [_liq("asetek_pro.py")])
_dev(0x1B1C, 0x0C04, "Corsair H110i GT", [_liq("coolit.py"),
     _p("usb-rea case study", DOCS + "case-studies/corsair-h110i-gt.md",
        "7-packet fan duty transactions with a sequence counter that wraps 1..31")])

# liquidctl asus_ryuo.py, asus_ryujin.py, aura_led.py
_dev(0x0B05, 0x1887, "ASUS Ryuo I 240", [_liq("asus_ryuo.py")])
_dev(0x0B05, 0x1988, "ASUS Ryujin II 360", [_liq("asus_ryujin.py")])
_dev(0x0B05, 0x1BCB, "ASUS Ryujin III Extreme", [_liq("asus_ryujin.py")])
_dev(0x0B05, 0x1AA2, "ASUS Ryujin III 360", [_liq("asus_ryujin.py")])
_dev(0x0B05, 0x1ADE, "ASUS Ryujin III EVA", [_liq("asus_ryujin.py")])
_dev(0x0B05, 0x1ADA, "ASUS Ryujin III White", [_liq("asus_ryujin.py")])
_dev(0x0B05, 0x19AF, "ASUS Aura LED Controller", [_liq("aura_led.py")])
_dev(0x0B05, 0x1939, "ASUS Aura LED Controller", [_liq("aura_led.py")],
     limits="liquidctl notes this ID is not fully supported yet")
_dev(0x0B05, 0x18F3, "ASUS Aura LED Controller", [_liq("aura_led.py")],
     limits="liquidctl notes this ID is not fully supported yet")
_dev(0x0B05, 0x1C7B, "ASUS TUF Gaming LC III LCD", [
    _p("usb-rea case study", DOCS + "case-studies/asus-tuf-lc3.md",
       "brightness command and JPEG stream from one real capture; not a full driver")])

# liquidctl commander_pro.py / commander_core.py
LN = [_liq("commander_pro.py"), _rgb("CorsairLightingNodeController/CorsairLightingNodeControllerDetect.cpp")]
CPRO = LN + [_p("usb-rea case study", DOCS + "case-studies/corsair-commander-pro.md",
                "4-step handshake, 5-packet LED transactions, fan control and 7 u16be sensor polls")]
_dev(0x1B1C, 0x0C10, "Corsair Commander Pro", CPRO)
_dev(0x1B1C, 0x0C0B, "Corsair Lighting Node Pro", LN)
_dev(0x1B1C, 0x0C1A, "Corsair Lighting Node Core", LN)
_dev(0x1B1C, 0x1D00, "Corsair Obsidian 1000D", LN)
_dev(0x1B1C, 0x0C1C, "Corsair Commander Core", [
     _liq("commander_core.py"),
     _p("usb-rea case study", DOCS + "case-studies/corsair-commander-core.md",
        "wake/firmware handshake, 3-packet open/write/close duty/mode transactions and u16le RPM polls")],
     limits="liquidctl marks this match as broken")
_dev(0x1B1C, 0x0C2A, "Corsair Commander Core XT", [_liq("commander_core.py")],
     limits="liquidctl marks this match as broken")
_dev(0x1B1C, 0x0C32, "Corsair Commander ST", [_liq("commander_core.py")],
     limits="liquidctl marks this match as broken")
# OpenRGB Lighting Node family IDs that commander_pro.py does not list
_dev(0x1B1C, 0x0C1E, "Corsair LS100",
     [_rgb("CorsairLightingNodeController/CorsairLightingNodeControllerDetect.cpp")])
_dev(0x1B1C, 0x1D04, "Corsair SPEC OMEGA RGB",
     [_rgb("CorsairLightingNodeController/CorsairLightingNodeControllerDetect.cpp")])
_dev(0x1B1C, 0x0C23, "Corsair LT100",
     [_rgb("CorsairLightingNodeController/CorsairLightingNodeControllerDetect.cpp")])

# liquidctl smart_device.py / control_hub.py
HUE = [_liq("smart_device.py"), _rgb("NZXTHue2Controller/NZXTHue2ControllerDetect.cpp")]
SD2 = HUE + [_p("usb-rea case study", DOCS + "case-studies/nzxt-smart-device-v2.md",
                "ground truth: fan duty per channel, LED colour as g r b, fan reports with rpm and duty for each fan")]
_dev(0x1E71, 0x1714, "NZXT Smart Device (V1)", [_liq("smart_device.py")])
_dev(0x1E71, 0x1711, "NZXT Grid+ V3", [_liq("smart_device.py")])
_dev(0x1E71, 0x2006, "NZXT Smart Device V2", SD2)
_dev(0x1E71, 0x200D, "NZXT Smart Device V2", SD2)
_dev(0x1E71, 0x200F, "NZXT Smart Device V2", SD2)
_dev(0x1E71, 0x2001, "NZXT HUE 2", HUE)
_dev(0x1E71, 0x2002, "NZXT HUE 2 Ambient", HUE)
_dev(0x1E71, 0x2009, "NZXT RGB & Fan Controller", SD2)
_dev(0x1E71, 0x200E, "NZXT RGB & Fan Controller", SD2)
_dev(0x1E71, 0x2010, "NZXT RGB & Fan Controller", SD2)
_dev(0x1E71, 0x2011, "NZXT RGB & Fan Controller (3+6 channels)", HUE)
_dev(0x1E71, 0x2019, "NZXT RGB & Fan Controller (3+6 channels)", HUE)
_dev(0x1E71, 0x201F, "NZXT RGB & Fan Controller (3+6 channels)", HUE)
_dev(0x1E71, 0x2020, "NZXT RGB & Fan Controller (3+6 channels)", HUE)
_dev(0x1E71, 0x2015, "NZXT H1 V2", [_liq("smart_device.py")])
_dev(0x1E71, 0x2012, "NZXT 2023 RGB Controller", HUE)
_dev(0x1E71, 0x2021, "NZXT 2023 RGB Controller", HUE)
_dev(0x1E71, 0x2022, "NZXT Control Hub", [_liq("control_hub.py"),
     _rgb("NZXTHue2Controller/NZXTHue2ControllerDetect.cpp"),
     _p("usb-rea case study", DOCS + "case-studies/nzxt-control-hub.md",
        "fan duty with a channel bit, 76-byte fixed colour with 24 GRB repeats, status sensors")])
# OpenRGB Hue 2 family IDs that smart_device.py does not list
_dev(0x1E71, 0x2005, "NZXT motherboard RGB device",
     [_rgb("NZXTHue2Controller/NZXTHue2ControllerDetect.cpp")])
_dev(0x1E71, 0x200B, "NZXT motherboard RGB device",
     [_rgb("NZXTHue2Controller/NZXTHue2ControllerDetect.cpp")])
_dev(0x1E71, 0x201B, "NZXT RGB & Fan Controller",
     [_rgb("NZXTHue2Controller/NZXTHue2ControllerDetect.cpp")])

# liquidctl corsair_hid_psu.py, lianli_uni.py, msi.py, ga2_lcd.py, aquacomputer.py, rgb_fusion2.py, nzxt_epsu.py
_dev(0x1B1C, 0x1C05, "Corsair HX750i", [_liq("corsair_hid_psu.py")])
_dev(0x1B1C, 0x1C06, "Corsair HX850i", [_liq("corsair_hid_psu.py")])
_dev(0x1B1C, 0x1C07, "Corsair HX1000i", [_liq("corsair_hid_psu.py")])
_dev(0x1B1C, 0x1C08, "Corsair HX1200i", [_liq("corsair_hid_psu.py"),
    _p("usb-rea case study", DOCS + "case-studies/corsair-hid-psu.md",
       "PMBus LINEAR11 sensor polls, u32 uptime and fan control recovered")])
_dev(0x1B1C, 0x1C23, "Corsair HX1200i ATX 3.1", [_liq("corsair_hid_psu.py")])
_dev(0x1B1C, 0x1C27, "Corsair HX1200i ATX 3.1 #2", [_liq("corsair_hid_psu.py")])
_dev(0x1B1C, 0x1C0A, "Corsair RM650i", [_liq("corsair_hid_psu.py")])
_dev(0x1B1C, 0x1C0B, "Corsair RM750i", [_liq("corsair_hid_psu.py")])
_dev(0x1B1C, 0x1C0C, "Corsair RM850i", [_liq("corsair_hid_psu.py")])
_dev(0x1B1C, 0x1C0D, "Corsair RM1000i", [_liq("corsair_hid_psu.py")])
_dev(0x1B1C, 0x1C1E, "Corsair HX1000i (2022)", [_liq("corsair_hid_psu.py")])
_dev(0x1B1C, 0x1C1F, "Corsair HX1500i", [_liq("corsair_hid_psu.py")])
_dev(0x0CF2, 0x7750, "Lian Li Uni SL", [_liq("lianli_uni.py")])
_dev(0x0CF2, 0xA100, "Lian Li Uni SL", [_liq("lianli_uni.py")])
_dev(0x0CF2, 0xA101, "Lian Li Uni AL", [_liq("lianli_uni.py")])
_dev(0x0CF2, 0xA102, "Lian Li Uni SL-Infinity", [_liq("lianli_uni.py")])
_dev(0x0CF2, 0xA103, "Lian Li Uni SL V2", [_liq("lianli_uni.py")])
_dev(0x0CF2, 0xA104, "Lian Li Uni AL V2", [_liq("lianli_uni.py")])
_dev(0x0CF2, 0xA105, "Lian Li Uni SL V2", [_liq("lianli_uni.py")])
_dev(0x0DB0, 0xB130, "MSI MPG Coreliquid K360", [_liq("msi.py")])
_dev(0x0DB0, 0xCA00, "Suspected MSI MPG Coreliquid", [_liq("msi.py")],
     limits="liquidctl only drives it with the experimental_coreliquid_cooler unsafe flag")
_dev(0x0DB0, 0xCA02, "Suspected MSI MPG Coreliquid", [_liq("msi.py")],
     limits="liquidctl only drives it with the experimental_coreliquid_cooler unsafe flag")
_dev(0x0416, 0x7395, "Lian Li GA II LCD", [_liq("ga2_lcd.py"),
     _p("usb-rea case study", DOCS + "case-studies/lianli-ga2-lcd.md",
        "fan and pump duty in framed 64-byte commands, handshake status with u16be rpm and split-decimal temperature")])
_dev(0x0C70, 0xF00E, "Aquacomputer D5 Next", [_liq("aquacomputer.py")])
_dev(0x0C70, 0xF00A, "Aquacomputer Farbwerk", [_liq("aquacomputer.py")])
_dev(0x0C70, 0xF010, "Aquacomputer Farbwerk 360", [_liq("aquacomputer.py"),
     _p("usb-rea case study", DOCS + "case-studies/aquacomputer-farbwerk360.md",
        "182-byte status report with 4 hardware and 16 software temperature sensors")])
_dev(0x0C70, 0xF011, "Aquacomputer Octo", [_liq("aquacomputer.py"),
     _p("usb-rea case study", DOCS + "case-studies/aquacomputer-octo.md",
        "eight fan duties as u16be centi-percent with CRC-16/USB, 327-byte status report with 36 sensors")])
_dev(0x0C70, 0xF00D, "Aquacomputer Quadro", [_liq("aquacomputer.py"),
     _p("usb-rea case study", DOCS + "case-studies/aquacomputer-quadro.md",
        "four fan duties as u16be centi-percent with CRC-16/USB, 220-byte status report with 21 sensors")])
FUSION = [_liq("rgb_fusion2.py"), _rgb("GigabyteRGBFusion2USBController/GigabyteRGBFusion2USBControllerDetect.cpp"), _p("usb-rea case study", DOCS + "case-studies/rgb-fusion2.md",
                    "64-byte feature reports, BGR color bytes, channel address and bit mask, apply report")]
_dev(0x048D, 0x5702, "Gigabyte RGB Fusion 2.0 5702 Controller", FUSION)
_dev(0x048D, 0x8297, "Gigabyte RGB Fusion 2.0 8297 Controller", FUSION)
_dev(0x048D, 0x8950, "Gigabyte RGB Fusion 2 USB",
     [_rgb("GigabyteRGBFusion2USBController/GigabyteRGBFusion2USBControllerDetect.cpp")])
_dev(0x048D, 0x5711, "Gigabyte RGB Fusion 2 USB",
     [_rgb("GigabyteRGBFusion2USBController/GigabyteRGBFusion2USBControllerDetect.cpp")])
_dev(0x0414, 0xA100, "Gigabyte RGB Fusion 2 USB",
     [_rgb("GigabyteRGBFusion2USBController/GigabyteRGBFusion2USBControllerDetect.cpp")])
_dev(0x7793, 0x5911, "NZXT E500", [_liq("nzxt_epsu.py")])
_dev(0x7793, 0x5912, "NZXT E650", [_liq("nzxt_epsu.py")])
_dev(0x7793, 0x2500, "NZXT E850", [_liq("nzxt_epsu.py")])

# rivalcfg device modules: https://github.com/flozz/rivalcfg/blob/master/rivalcfg/devices/
_dev(0x1038, 0x1836, "SteelSeries Aerox 3", [_riv("aerox3.py"),
     _p("usb-rea case study", DOCS + "case-studies/steelseries-aerox-3.md",
        "TrueMove Core sensitivity, polling rate lookup, three LED zones at different offsets, brightness and save")])
_dev(0x1038, 0x183A, "SteelSeries Aerox 3 Wireless (wired mode)", [_riv("aerox3_wireless_wired.py")])
_dev(0x1038, 0x187A, "SteelSeries Aerox 3 Wireless CS2 Dragon Lore Edition (wired mode)", [_riv("aerox3_wireless_wired.py")])
_dev(0x1038, 0x1838, "SteelSeries Aerox 3 Wireless (2.4 GHz wireless mode)", [_riv("aerox3_wireless_wireless.py")])
_dev(0x1038, 0x1878, "SteelSeries Aerox 3 Wireless CS2 Dragon Lore Edition (2.4 GHz wireless mode)", [_riv("aerox3_wireless_wireless.py")])
_dev(0x1038, 0x1850, "SteelSeries Aerox 5", [_riv("aerox5.py")])
_dev(0x1038, 0x1854, "SteelSeries Aerox 5 Wireless (wired mode)", [_riv("aerox5_wireless_wired.py")])
_dev(0x1038, 0x185E, "SteelSeries Aerox 5 Wireless Destiny 2 Edition (wired mode)", [_riv("aerox5_wireless_wired.py")])
_dev(0x1038, 0x1862, "SteelSeries Aerox 5 Wireless Diablo IV Edition (wired mode)", [_riv("aerox5_wireless_wired.py")])
_dev(0x1038, 0x1852, "SteelSeries Aerox 5 Wireless (2.4 GHz wireless mode)", [_riv("aerox5_wireless_wireless.py")])
_dev(0x1038, 0x185C, "SteelSeries Aerox 5 Wireless Destiny 2 Edition (2.4 GHz wireless mode)", [_riv("aerox5_wireless_wireless.py")])
_dev(0x1038, 0x1860, "SteelSeries Aerox 5 Wireless Diablo IV Edition (2.4 GHz wireless mode)", [_riv("aerox5_wireless_wireless.py")])
_dev(0x1038, 0x185A, "SteelSeries Aerox 9 Wireless (wired mode)", [_riv("aerox9_wireless_wired.py")])
_dev(0x1038, 0x1876, "SteelSeries Aerox 9 Wireless WOW Edition (wired mode)", [_riv("aerox9_wireless_wired.py")])
_dev(0x1038, 0x1858, "SteelSeries Aerox 9 Wireless (2.4 GHz wireless mode)", [_riv("aerox9_wireless_wireless.py")])
_dev(0x1038, 0x1874, "SteelSeries Aerox 9 Wireless WOW Edition (2.4 GHz wireless mode)", [_riv("aerox9_wireless_wireless.py")])
_dev(0x1038, 0x137A, "SteelSeries Kana v2", [_riv("kanav2.py")])
_dev(0x1038, 0x1366, "SteelSeries Kinzu v2", [_riv("kinzuv2.py")])
_dev(0x1038, 0x1378, "SteelSeries Kinzu v2", [_riv("kinzuv2.py")])
_dev(0x1038, 0x182E, "SteelSeries Prime", [_riv("prime.py"),
     _p("usb-rea case study", DOCS + "case-studies/steelseries-prime.md",
        "sensitivity as dpi / 50 in u16le, polling rate lookup, wheel colour and u16le brightness")])
_dev(0x1038, 0x182A, "SteelSeries Prime Rainbow 6 Siege Black Ice Edition", [_riv("prime.py"),
     _p("usb-rea case study", DOCS + "case-studies/steelseries-prime.md",
        "sensitivity as dpi / 50 in u16le, polling rate lookup, wheel colour and u16le brightness")])
_dev(0x1038, 0x1856, "SteelSeries Prime CS:GO Neo Noir Edition", [_riv("prime.py"),
     _p("usb-rea case study", DOCS + "case-studies/steelseries-prime.md",
        "sensitivity as dpi / 50 in u16le, polling rate lookup, wheel colour and u16le brightness")])
_dev(0x1038, 0x184D, "SteelSeries Prime Mini", [_riv("prime_mini.py")])
_dev(0x1038, 0x182C, "SteelSeries Prime+", [_riv("prime_plus.py")])
_dev(0x1038, 0x1842, "SteelSeries Prime Wireless (wired mode)", [_riv("prime_wireless_wired.py")])
_dev(0x1038, 0x184A, "SteelSeries Prime Mini Wireless (wired mode)", [_riv("prime_wireless_wired.py")])
_dev(0x1038, 0x1840, "SteelSeries Prime Wireless (2.4 GHz wireless mode)", [_riv("prime_wireless_wireless.py")])
_dev(0x1038, 0x1848, "SteelSeries Prime Mini Wireless (2.4 GHz wireless mode)", [_riv("prime_wireless_wireless.py")])
_dev(0x1038, 0x1702, "SteelSeries Rival 100", [
    _riv("rival100.py"),
    _p("usb-rea validation", DOCS + "VALIDATION.md", "DPI/polling lookup tables recovered"),
    _p("usb-rea case study", DOCS + "case-studies/steelseries-rival-100.md",
       "8-step non-linear DPI lookup, polling rate, LED colour, light effect and btn6 mode")])
_dev(0x1038, 0x170A, "SteelSeries Rival 100 (Dell China)", [_riv("rival100.py")])
_dev(0x1038, 0x170B, "SteelSeries Rival 100 Dota 2 Edition (retail)", [_riv("rival100.py")])
_dev(0x1038, 0x170C, "SteelSeries Rival 100 Dota 2 Edition (Lenovo)", [_riv("rival100.py")])
_dev(0x1038, 0x1814, "SteelSeries Rival 105", [_riv("rival100.py")])
_dev(0x1038, 0x1729, "SteelSeries Rival 110", [_riv("rival110.py"),
     _p("usb-rea case study", DOCS + "case-studies/steelseries-rival-110.md",
        "32-byte padded reports, PMW3326 sensitivity presets, polling rate lookup, colour, light effect and save")])
_dev(0x1038, 0x1816, "SteelSeries Rival 106", [_riv("rival110.py"),
     _p("usb-rea case study", DOCS + "case-studies/steelseries-rival-110.md",
        "32-byte padded reports, PMW3326 sensitivity presets, polling rate lookup, colour, light effect and save")])
RIVAL3 = [_riv("rival3.py"), _p("usb-rea case study", DOCS + "case-studies/steelseries-rival-3.md",
                                "ground truth: zone colour with the zone as an argument, polling rate lookup, DPI table")]
_dev(0x1038, 0x1824, "SteelSeries Rival 3", RIVAL3)
_dev(0x1038, 0x184C, "SteelSeries Rival 3 (firmware v0.37.0.0)", RIVAL3)
_dev(0x1038, 0x1384, "SteelSeries Rival", [_riv("rival300.py")])
_dev(0x1038, 0x1392, "SteelSeries Rival Dota 2 Edition", [_riv("rival300.py")])
_dev(0x1038, 0x1710, "SteelSeries Rival 300", [_riv("rival300.py"),
     _p("usb-rea case study", DOCS + "case-studies/steelseries-rival-300.md",
        "sensitivity presets as dpi / 50, polling rate lookup, logo and wheel colours")])
_dev(0x1038, 0x1712, "SteelSeries Rival 300 Fallout 4 Edition", [_riv("rival300.py")])
_dev(0x1038, 0x171C, "SteelSeries Rival 300 Evil Geniuses Edition", [_riv("rival300.py")])
_dev(0x1038, 0x1394, "SteelSeries Rival 300 CS:GO Fade Edition", [_riv("rival300.py")])
_dev(0x1038, 0x171A, "SteelSeries Rival 300 CS:GO Hyper Beast Edition", [_riv("rival300.py")])
_dev(0x1038, 0x1716, "SteelSeries Rival 300 CS:GO Fade Edition (stm32)", [_riv("rival300.py")])
_dev(0x1038, 0x1714, "SteelSeries Rival 300 Acer Predator Edition", [_riv("rival300.py")])
_dev(0x1038, 0x1718, "SteelSeries Rival 300 HP OMEN Edition", [_riv("rival300.py")])
_dev(0x1038, 0x1810, "SteelSeries Rival 300S", [_riv("rival300s.py")])
_dev(0x1038, 0x1720, "SteelSeries Rival 310", [_riv("rival310.py")])
_dev(0x1038, 0x171E, "SteelSeries Rival 310 CS:GO Howl Edition", [_riv("rival310.py")])
_dev(0x1038, 0x1736, "SteelSeries Rival 310 PUBG Edition", [_riv("rival310.py")])
_dev(0x1038, 0x1870, "SteelSeries Rival 3 Gen 2", [_riv("rival3_gen2.py")])
_dev(0x1038, 0x1830, "SteelSeries Rival 3 Wireless (2.4 GHz mode)", [_riv("rival3_wireless.py")])
_dev(0x1038, 0x1872, "SteelSeries Rival 3 Wireless Gen 2 (2.4 GHz mode)", [_riv("rival3_wireless_gen2.py")])
_dev(0x1038, 0x183C, "SteelSeries Rival 5", [_riv("rival5.py")])
_dev(0x1038, 0x183E, "SteelSeries Rival 5 Destiny Edition", [_riv("rival5.py")])
_dev(0x1038, 0x170E, "SteelSeries Rival 500", [_riv("rival500.py")])
_dev(0x1038, 0x1724, "SteelSeries Rival 600", [_riv("rival600.py"),
     _p("usb-rea case study", DOCS + "case-studies/steelseries-rival-600.md",
        "sensitivity as dpi / 100 - 1 with fixed suffix, polling rate lookup, 37-byte RGB Feature reports")])
_dev(0x1038, 0x172E, "SteelSeries Rival 600 Dota 2 Edition", [_riv("rival600.py")])
_dev(0x1038, 0x172B, "SteelSeries Rival 650 Wireless (wired mode)", [_riv("rival650.py")])
_dev(0x1038, 0x1726, "SteelSeries Rival 650 Wireless (2.4 GHz wireless mode)", [_riv("rival650.py")])
_dev(0x1038, 0x1700, "SteelSeries Rival 700", [_riv("rival700.py")])
_dev(0x1038, 0x1730, "SteelSeries Rival 710", [_riv("rival700.py")])
_dev(0x1038, 0x1706, "SteelSeries Rival 95", [_riv("rival95.py")])
_dev(0x1038, 0x1707, "SteelSeries Rival 95 MSI Edition", [_riv("rival95.py")])
_dev(0x1038, 0x1704, "SteelSeries Rival 95 PC Bang", [_riv("rival95.py")])
_dev(0x1038, 0x1708, "SteelSeries Rival 100 PC Bang", [_riv("rival95.py")])
_dev(0x1038, 0x1722, "SteelSeries Sensei 310", [_riv("sensei310.py")])
_dev(0x1038, 0x1369, "SteelSeries Sensei [RAW]", [_riv("sensei_raw.py")])
_dev(0x1038, 0x1362, "SteelSeries Sensei [RAW] Diablo III Edition", [_riv("sensei_raw.py")])
_dev(0x1038, 0x136D, "SteelSeries Sensei [RAW] Guild Wars 2 Edition", [_riv("sensei_raw.py")])
_dev(0x1038, 0x136F, "SteelSeries Sensei [RAW] CoD Black Ops II Edition", [_riv("sensei_raw.py")])
_dev(0x1038, 0x1380, "SteelSeries Sensei [RAW] World of Tanks Edition", [_riv("sensei_raw.py")])
_dev(0x1038, 0x1390, "SteelSeries Sensei [RAW] Heroes of the Storm Edition", [_riv("sensei_raw.py")])
_dev(0x1038, 0x1832, "SteelSeries Sensei TEN", [_riv("sensei_ten.py")])
_dev(0x1038, 0x1834, "SteelSeries Sensei TEN CS:GO Neon Rider Edition", [_riv("sensei_ten.py")])

# turing-smart-screen-python: library/lcd/lcd_comm_rev_*.py, lcd_comm_turing_usb.py, lcd_comm_weact_*.py
_dev(0x1A86, 0x5722, "Turing Smart Screen 3.5\" (rev A) / XuanFang (rev B)", [
    _tur("serial protocol for revisions A and B"),
    _p("usb-rea case study", DOCS + "case-studies/turing-smart-screen.md",
       "rev A ground truth: brightness, screen on/off, clear, RGB565 bitmaps with packed 10-bit region"),
    _p("usb-rea case study", DOCS + "case-studies/turing-smart-screen-rev-b.md",
       "rev B ground truth: HELLO, brightness, orientation, LED color, big-endian RGB565 bitmaps")],
     limits="generic WCH serial bridge ID; the project tells revisions apart by the USB serial "
             "number (USB35INCHIPSV2 is rev A, 2017-2-25 is rev B), and unrelated devices use this ID too")
_dev(0x1A86, 0xCA21, "Turing / UsbPCMonitor 7-inch class screen (rev C, sleeping)", [_tur("rev C serial protocol")],
     limits="the project also looks at serial numbers USB7INCH, CT21INCH and CT88INCH")
_dev(0x0525, 0xA4A7, "Turing / UsbPCMonitor screen (rev C, awake)", [_tur("rev C serial protocol")],
     limits="this is a common Linux USB gadget ID (Netchip); unrelated gadgets use it too")
_dev(0x1D6B, 0x0121, "Turing / UsbPCMonitor screen (rev C, awake)", [_tur("rev C serial protocol")],
     limits="Linux Foundation gadget ID; unrelated USB gadgets use it too")
_dev(0x1D6B, 0x0106, "Turing / UsbPCMonitor screen (rev C, awake)", [_tur("rev C serial protocol")],
     limits="Linux Foundation gadget ID; unrelated USB gadgets use it too")
_dev(0x454D, 0x4E41, "Turing-compatible LCD (rev D)", [_tur("rev D serial protocol")])
_dev(0x1A86, 0xFE0C, "WeAct Studio USB display (rev A or B)", [_tur("WeAct A/B serial protocol")],
     limits="the project tells revisions apart by the USB serial number (AB... is WeAct A, AD... is WeAct B)")

# turing lcd_comm_turing_usb.py PRODUCT_ID map (WinUSB, not a serial port)
_dev(0x1CBE, 0x0028, "Turing 2.8-inch round (USB)", [_tur("native USB protocol, not serial")])
_dev(0x1CBE, 0x0046, "Turing 4.6-inch (USB)", [_tur("native USB protocol, not serial")])
_dev(0x1CBE, 0x0050, "Turing 5.2-inch (USB)", [_tur("native USB protocol, not serial")])
_dev(0x1CBE, 0x0080, "Turing 8.0-inch (USB)", [_tur("native USB protocol, not serial")])
_dev(0x1CBE, 0x0088, "Turing 8.8-inch (USB)", [_tur("native USB protocol, not serial")])
_dev(0x1CBE, 0x0092, "Turing 9.2-inch (USB)", [_tur("native USB protocol, not serial")])
_dev(0x1CBE, 0x0123, "Turing 12.3-inch (USB)", [_tur("native USB protocol, not serial")])

# linux-thermalright-lcd-control: https://github.com/rejeb/linux-thermalright-lcd-control
_dev(0x0416, 0x5302, "Thermalright LCD (ChiZhu, 320x240, HID)", [_p("linux-thermalright-lcd-control", THERMALRIGHT)],
     limits="Winbond/Nuvoton generic ID used by other products as well")
_dev(0x87AD, 0x70DB, "Thermalright LCD (ChiZhu, 320/480/640 variants)", [_p("linux-thermalright-lcd-control", THERMALRIGHT)])
_dev(0x0416, 0x5408, "Thermalright LCD (LY)", [_p("linux-thermalright-lcd-control", THERMALRIGHT)])
_dev(0x0416, 0x5409, "Thermalright LCD (LY)", [_p("linux-thermalright-lcd-control", THERMALRIGHT)])
# linux-thermalright-lcd-control common/supported_devices.py, display/*.py and display/probe_registry/*.yaml
PROBES = "device_controller/display/probe_registry/"
_dev(0x0418, 0x5304, "Thermalright LCD (ALi, 480x480, HID type 3)", [
    _trl("device_controller/display/hid_devices.py", "HID display protocol, F5-prefix handshake"),
    _p("usb-rea case study", DOCS + "case-studies/thermalright-ali-lcd.md",
       "ground truth: F5 handshake, 480x480 RGB565 frames sent column by column with an 8-byte header")])
_dev(0x0418, 0x5303, "ALi LCD (HID type 3)", [_trl(PROBES + "0418x5303.yaml", "found by the HID type 3 handshake probe")])
_dev(0x0402, 0x3922, "Thermalright Frozen Warframe LCD (320x320)", [
    _trl("device_controller/display/device_0402_3922.py", "USB mass-storage (SCSI BOT) display protocol")])
_dev(0x0416, 0x5406, "Winbond LCD (SCSI)", [_trl(PROBES + "0416x5406.yaml", "USB mass-storage (SCSI) transport")],
     limits="Winbond/Nuvoton generic ID used by other products as well")
_dev(0x87CD, 0x70DB, "Thermalright LCD (SCSI)", [_trl(PROBES + "87CDx70DB.yaml", "USB mass-storage (SCSI) transport")])
_dev(0x0416, 0x8001, "Winbond LED Controller (Thermalright LED display)", [
    _trl("common/supported_devices.py", "LED controller; style resolved from the HID handshake")],
     limits="Winbond/Nuvoton generic ID used by other products as well")

# OpenRGB CoolerMasterControllerDetect.cpp (ARGB/RGB hubs only, not every keyboard/mouse)
CM = "CoolerMasterController/CoolerMasterControllerDetect.cpp"
_dev(0x2516, 0x1011, "Cooler Master ARGB", [_rgb(CM)])
_dev(0x2516, 0x0173, "Cooler Master ARGB Gen 2 A1", [_rgb(CM)])
_dev(0x2516, 0x01C9, "Cooler Master ARGB Gen 2 A1 V2", [_rgb(CM)])
_dev(0x2516, 0x01CB, "Cooler Master ARGB Gen 2 A1 Mini", [_rgb(CM)])
_dev(0x2516, 0x1000, "Cooler Master Small ARGB", [_rgb(CM)])
_dev(0x2516, 0x004F, "Cooler Master RGB", [_rgb(CM)])

# OpenRGB ThermaltakeRiingControllerDetect.cpp
TT = "ThermaltakeRiingController/ThermaltakeRiingControllerDetect.cpp"
_dev(0x264A, 0x1FA5, "Thermaltake Riing (PID 0x1FA5)", [_rgb(TT)])
_dev(0x264A, 0x1FA6, "Thermaltake Riing (PID 0x1FA6)", [_rgb(TT)])
_dev(0x264A, 0x1FA7, "Thermaltake Riing (PID 0x1FA7)", [_rgb(TT)])
_dev(0x264A, 0x1FA8, "Thermaltake Riing (PID 0x1FA8)", [_rgb(TT)])
_dev(0x264A, 0x1FA9, "Thermaltake Riing (PID 0x1FA9)", [_rgb(TT)])
_dev(0x264A, 0x1FAA, "Thermaltake Riing (PID 0x1FAA)", [_rgb(TT)])
_dev(0x264A, 0x1FAB, "Thermaltake Riing (PID 0x1FAB)", [_rgb(TT)])
_dev(0x264A, 0x1FAC, "Thermaltake Riing (PID 0x1FAC)", [_rgb(TT)])
_dev(0x264A, 0x1FAD, "Thermaltake Riing (PID 0x1FAD)", [_rgb(TT)])
_dev(0x264A, 0x1FAE, "Thermaltake Riing (PID 0x1FAE)", [_rgb(TT)])
_dev(0x264A, 0x1FAF, "Thermaltake Riing (PID 0x1FAF)", [_rgb(TT)])
_dev(0x264A, 0x1FB0, "Thermaltake Riing (PID 0x1FB0)", [_rgb(TT)])
_dev(0x264A, 0x1FB1, "Thermaltake Riing (PID 0x1FB1)", [_rgb(TT)])
_dev(0x264A, 0x1FB2, "Thermaltake Riing (PID 0x1FB2)", [_rgb(TT)])
_dev(0x264A, 0x1FB3, "Thermaltake Riing (PID 0x1FB3)", [_rgb(TT)])
_dev(0x264A, 0x1FB4, "Thermaltake Riing (PID 0x1FB4)", [_rgb(TT)])
_dev(0x264A, 0x1FB5, "Thermaltake Riing (PID 0x1FB5)", [_rgb(TT)])
_dev(0x264A, 0x2260, "Thermaltake Riing Quad (PID 0x2260)", [_rgb(TT)])
_dev(0x264A, 0x2261, "Thermaltake Riing Quad (PID 0x2261)", [_rgb(TT)])
_dev(0x264A, 0x2262, "Thermaltake Riing Quad (PID 0x2262)", [_rgb(TT)])
_dev(0x264A, 0x2263, "Thermaltake Riing Quad (PID 0x2263)", [_rgb(TT)])
_dev(0x264A, 0x2264, "Thermaltake Riing Quad (PID 0x2264)", [_rgb(TT)])
_dev(0x264A, 0x2265, "Thermaltake Riing Quad (PID 0x2265)", [_rgb(TT)])
_dev(0x264A, 0x2266, "Thermaltake Riing Quad (PID 0x2266)", [_rgb(TT)])
_dev(0x264A, 0x2267, "Thermaltake Riing Quad (PID 0x2267)", [_rgb(TT)])
_dev(0x264A, 0x2268, "Thermaltake Riing Quad (PID 0x2268)", [_rgb(TT)])
_dev(0x264A, 0x2269, "Thermaltake Riing Quad (PID 0x2269)", [_rgb(TT)])
_dev(0x264A, 0x226A, "Thermaltake Riing Quad (PID 0x226A)", [_rgb(TT)])
_dev(0x264A, 0x226B, "Thermaltake Riing Quad (PID 0x226B)", [_rgb(TT)])
_dev(0x264A, 0x226C, "Thermaltake Riing Quad (PID 0x226C)", [_rgb(TT)])
_dev(0x264A, 0x226D, "Thermaltake Riing Quad (PID 0x226D)", [_rgb(TT)])
_dev(0x264A, 0x226E, "Thermaltake Riing Quad (PID 0x226E)", [_rgb(TT)])
_dev(0x264A, 0x226F, "Thermaltake Riing Quad (PID 0x226F)", [_rgb(TT)])
_dev(0x264A, 0x2270, "Thermaltake Riing Quad (PID 0x2270)", [_rgb(TT)])
_dev(0x264A, 0x232B, "Thermaltake Riing Quad (PID 0x232B)", [_rgb(TT)])
_dev(0x264A, 0x2135, "Thermaltake Riing Trio (PID 0x2135)", [_rgb(TT)])
_dev(0x264A, 0x2136, "Thermaltake Riing Trio (PID 0x2136)", [_rgb(TT)])
_dev(0x264A, 0x2137, "Thermaltake Riing Trio (PID 0x2137)", [_rgb(TT)])
_dev(0x264A, 0x2138, "Thermaltake Riing Trio (PID 0x2138)", [_rgb(TT)])
_dev(0x264A, 0x2139, "Thermaltake Riing Trio (PID 0x2139)", [_rgb(TT)])
_dev(0x264A, 0x213A, "Thermaltake Riing Trio (PID 0x213A)", [_rgb(TT)])
_dev(0x264A, 0x213B, "Thermaltake Riing Trio (PID 0x213B)", [_rgb(TT)])
_dev(0x264A, 0x213C, "Thermaltake Riing Trio (PID 0x213C)", [_rgb(TT)])
_dev(0x264A, 0x213D, "Thermaltake Riing Trio (PID 0x213D)", [_rgb(TT)])
_dev(0x264A, 0x213E, "Thermaltake Riing Trio (PID 0x213E)", [_rgb(TT)])
_dev(0x264A, 0x213F, "Thermaltake Riing Trio (PID 0x213F)", [_rgb(TT)])
_dev(0x264A, 0x2141, "Thermaltake Riing Trio (PID 0x2141)", [_rgb(TT)])
_dev(0x264A, 0x2142, "Thermaltake Riing Trio (PID 0x2142)", [_rgb(TT)])
_dev(0x264A, 0x2143, "Thermaltake Riing Trio (PID 0x2143)", [_rgb(TT)])
_dev(0x264A, 0x2144, "Thermaltake Riing Trio (PID 0x2144)", [_rgb(TT)])
_dev(0x264A, 0x2145, "Thermaltake Riing Trio (PID 0x2145)", [_rgb(TT)])

# OpenRazer (Linux kernel driver + daemon), IDs from driver/razermouse_driver.h and driver/razerkbd_driver.h:
# https://github.com/openrazer/openrazer/tree/master/driver
RZ_MOUSE = [_orz("razermouse_driver.c", "DPI, polling rate, lighting; 90-byte feature reports, XOR of bytes 2-87 at byte 88")]
RZ_KBD = [_orz("razerkbd_driver.c", "lighting, game mode; 90-byte feature reports, XOR of bytes 2-87 at byte 88")]
RZ_REMAP = "OpenRazer has no on-device button or key remapping (input-remapper does it in software); an on-device remap needs its own capture of the vendor app"
_dev(0x1532, 0x0078, "Razer Viper", RZ_MOUSE, limits=RZ_REMAP)
_dev(0x1532, 0x007A, "Razer Viper Ultimate (wired)", RZ_MOUSE, limits=RZ_REMAP)
_dev(0x1532, 0x007B, "Razer Viper Ultimate (wireless)", RZ_MOUSE, limits=RZ_REMAP)
_dev(0x1532, 0x00A3, "Razer Cobra", RZ_MOUSE, limits=RZ_REMAP)
_dev(0x1532, 0x00AF, "Razer Cobra Pro (wired)", RZ_MOUSE, limits=RZ_REMAP)
_dev(0x1532, 0x00B0, "Razer Cobra Pro (wireless)", RZ_MOUSE, limits=RZ_REMAP)
_dev(0x1532, 0x0084, "Razer DeathAdder V2", RZ_MOUSE, limits=RZ_REMAP)
_dev(0x1532, 0x0085, "Razer Basilisk V2", RZ_MOUSE, limits=RZ_REMAP)
_dev(0x1532, 0x008A, "Razer Viper Mini", RZ_MOUSE, limits=RZ_REMAP)
_dev(0x1532, 0x008C, "Razer DeathAdder V2 Mini", RZ_MOUSE, limits=RZ_REMAP)
_dev(0x1532, 0x0091, "Razer Viper 8K", RZ_MOUSE, limits=RZ_REMAP)
_dev(0x1532, 0x0098, "Razer DeathAdder Essential (2021)", RZ_MOUSE, limits=RZ_REMAP)
_dev(0x1532, 0x0099, "Razer Basilisk V3", RZ_MOUSE, limits=RZ_REMAP)
_dev(0x1532, 0x00A5, "Razer Viper V2 Pro (wired)", RZ_MOUSE, limits=RZ_REMAP)
_dev(0x1532, 0x00A6, "Razer Viper V2 Pro (wireless)", RZ_MOUSE, limits=RZ_REMAP)
_dev(0x1532, 0x00AA, "Razer Basilisk V3 Pro (wired)", RZ_MOUSE, limits=RZ_REMAP)
_dev(0x1532, 0x00AB, "Razer Basilisk V3 Pro (wireless)", RZ_MOUSE, limits=RZ_REMAP)
_dev(0x1532, 0x00B2, "Razer DeathAdder V3", RZ_MOUSE, limits=RZ_REMAP)
_dev(0x1532, 0x00B6, "Razer DeathAdder V3 Pro (wired)", RZ_MOUSE, limits=RZ_REMAP)
_dev(0x1532, 0x00B7, "Razer DeathAdder V3 Pro (wireless)", RZ_MOUSE, limits=RZ_REMAP)
_dev(0x1532, 0x00C0, "Razer Viper V3 Pro (wired)", RZ_MOUSE, limits=RZ_REMAP)
_dev(0x1532, 0x00C1, "Razer Viper V3 Pro (wireless)", RZ_MOUSE, limits=RZ_REMAP)
_dev(0x1532, 0x0226, "Razer Huntsman Elite", RZ_KBD, limits=RZ_REMAP)
_dev(0x1532, 0x0227, "Razer Huntsman", RZ_KBD, limits=RZ_REMAP)
_dev(0x1532, 0x024E, "Razer BlackWidow V3", RZ_KBD, limits=RZ_REMAP)
_dev(0x1532, 0x0257, "Razer Huntsman Mini", RZ_KBD, limits=RZ_REMAP)
_dev(0x1532, 0x026C, "Razer Huntsman V2", RZ_KBD, limits=RZ_REMAP)
_dev(0x1532, 0x0287, "Razer BlackWidow V4", RZ_KBD, limits=RZ_REMAP)
_dev(0x1532, 0x028D, "Razer BlackWidow V4 Pro", RZ_KBD, limits=RZ_REMAP)
_dev(0x1532, 0x0295, "Razer DeathStalker V2", RZ_KBD, limits=RZ_REMAP)
_dev(0x1532, 0x02A1, "Razer Ornata V3", RZ_KBD, limits=RZ_REMAP)
_dev(0x1532, 0x02A6, "Razer Huntsman V3 Pro", RZ_KBD, limits=RZ_REMAP)

# HeadsetControl (headset sidetone, battery, lights and more), IDs from the device classes in lib/devices:
# https://github.com/Sapd/HeadsetControl/tree/master/lib/devices
ARCTIS7 = [_hsc("steelseries_arctis_7.hpp", "sidetone, battery, inactive time, chatmix, lights; 31-byte HID reports "
                "with report id 0x06, each setting followed by the save report 06 09"),
           _p("usb-rea case study", DOCS + "case-studies/steelseries-arctis-7.md",
              "ground truth: save packet after every setting, sidetone on flag and 0-128 to 0-18 integer map, battery poll")]
_dev(0x1038, 0x1260, "SteelSeries Arctis 7", ARCTIS7)
_dev(0x1038, 0x12AD, "SteelSeries Arctis 7 (2019)", ARCTIS7)
_dev(0x1038, 0x1252, "SteelSeries Arctis Pro (2019)", ARCTIS7)
_dev(0x1038, 0x1280, "SteelSeries Arctis Pro GameDAC", ARCTIS7)
ARCTIS1 = [_hsc("steelseries_arctis_1.hpp", "sidetone, battery, inactive time; 31-byte HID reports "
                "with report id 0x06, each setting followed by the save report 06 09"),
           _p("usb-rea case study", DOCS + "case-studies/steelseries-arctis-1.md",
              "ground truth: inactive time capped at 90, sidetone on flag and 0-128 to 0-18 integer map, "
              "battery poll with the offline reply set aside")]
_dev(0x1038, 0x12B3, "SteelSeries Arctis 1 Wireless", ARCTIS1)
_dev(0x1038, 0x12B6, "SteelSeries Arctis 1 Wireless (Xbox)", ARCTIS1)
_dev(0x1038, 0x12D5, "SteelSeries Arctis 7P", ARCTIS1)
_dev(0x1038, 0x12D7, "SteelSeries Arctis 7X", ARCTIS1)

VOID = [_hsc("corsair_void_rich.hpp", "sidetone, battery, lights, notification sound; 64-byte HID feature report for sidetone"),
        _p("usb-rea case study", DOCS + "case-studies/corsair-void.md",
           "ground truth: sidetone 0-128 to 200-255 integer map, inverted lights, battery in bits 0-6 of a byte with a microphone-up flag in bit 7")]
_dev(0x1B1C, 0x1B27, "Corsair Void Wireless", VOID)

ALPHA_W = [_hsc("hyperx_cloud_alpha_wireless.hpp", "sidetone, battery, inactive time, voice prompts; 31-byte HID reports 21 bb <command>"),
           _p("usb-rea case study", DOCS + "case-studies/hyperx-cloud-alpha-wireless.md",
              "ground truth: sidetone 0 sends only the off packet, battery read in a cycle of three back-to-back queries")]
_dev(0x03F0, 0x098D, "HyperX Cloud Alpha Wireless", ALPHA_W)

NOVA7 = [_hsc("steelseries_arctis_nova_7.hpp", "sidetone, battery, chatmix, inactive time, equalizer, mic volume, mic LED, "
              "volume limiter, Bluetooth settings; 64-byte HID reports 00 <command>"),
         _p("usb-rea case study", DOCS + "case-studies/steelseries-arctis-nova-7.md",
            "ground truth: sidetone and mic volume as level // 32 and level // 16 capped at the top step, "
            "ten-band equalizer as 20 + gain, battery, game and chat volume in the status reply")]
_dev(0x1038, 0x2202, "SteelSeries Arctis Nova 7", NOVA7)
_dev(0x1038, 0x227E, "SteelSeries Arctis Nova 7 Wireless Gen 2", NOVA7)

NOVA_PRO = [_hsc("steelseries_arctis_nova_pro_wireless.hpp", "sidetone, battery, lights, inactive time, equalizer, equalizer presets; "
                 "31-byte HID reports 06 <command>, each setting followed by save report 06 09"),
            _p("usb-rea case study", DOCS + "case-studies/steelseries-arctis-nova-pro-wireless.md",
               "ground truth: sidetone and inactive time as threshold steps, 10-band equalizer in half steps "
               "as 0x14 + 2 * gain, battery raw 0..8 as raw * 100 // 8 and 3-state status byte (01 offline, 02 charging, 08 online)")]
_dev(0x1038, 0x12E0, "SteelSeries Arctis Nova Pro Wireless", NOVA_PRO)
_dev(0x1038, 0x12E5, "SteelSeries Arctis Nova Pro Wireless X", NOVA_PRO)

_dev(0x1038, 0x12C2, "SteelSeries Arctis 9", [
    _hsc("steelseries_arctis_9.hpp", "sidetone, battery, inactive time, chatmix; 31-byte HID reports, "
         "each setting followed by the save packet 90 00"),
    _p("usb-rea case study", DOCS + "case-studies/steelseries-arctis-9.md",
       "ground truth: log sidetone kept as a lookup of the captured levels, inactive time in seconds as u16be, "
       "battery, charging flag and chatmix in the status reply")])

ARCTIS7P = [_hsc("steelseries_arctis_7_plus.hpp", "sidetone, battery, chatmix, inactive time, equalizer, equalizer presets; "
                 "64-byte HID reports 00 <command>, each setting followed by the save packet 00 09"),
            _p("usb-rea case study", DOCS + "case-studies/steelseries-arctis-7-plus.md",
               "ground truth: sidetone as four threshold steps, equalizer in half steps as 0x18 + 2 * gain, "
               "presets as lookups, battery in steps of 25 %, charging flag and chatmix in the status reply")]
_dev(0x1038, 0x220E, "SteelSeries Arctis 7+", ARCTIS7P)
_dev(0x1038, 0x2212, "SteelSeries Arctis 7+ PS5", ARCTIS7P)
_dev(0x1038, 0x2216, "SteelSeries Arctis 7+ Xbox", ARCTIS7P)
_dev(0x1038, 0x2236, "SteelSeries Arctis 7+ Destiny", ARCTIS7P)

G933 = [_hsc("logitech_g633_g933_935.hpp", "sidetone, battery, lights; 20-byte HID++ long messages 11 ff <feature>"),
        _p("usb-rea case study", DOCS + "case-studies/logitech-g933.md",
           "ground truth: sidetone sent as the level and capped at 100, lights as two messages (strips, logo), "
           "battery read off the u16be voltage through calibration points and a charging bit in the reply")]
_dev(0x046D, 0x0A5C, "Logitech G633", G933)
_dev(0x046D, 0x0A89, "Logitech G635", G933)
_dev(0x046D, 0x0A5B, "Logitech G933", G933)
_dev(0x046D, 0x0A87, "Logitech G935", G933)
_dev(0x046D, 0x0AB5, "Logitech G733", G933)

G930 = [_hsc("logitech_g930.hpp", "sidetone, battery; 64-byte HID feature reports with report id 0xff (older than HID++)"),
        _p("usb-rea case study", DOCS + "case-studies/logitech-g930.md",
           "ground truth: sidetone level in byte 11, battery poll written as a feature report and read back "
           "with GET_REPORT, raw byte 44..91 mapped to 0..100 % with the fraction dropped and held at the ends")]
_dev(0x046D, 0x0A1F, "Logitech G930", G930)
_dev(0x046D, 0x0AFE, "Logitech G733 (variant 2)", G933)
_dev(0x046D, 0x0B1F, "Logitech G733 (variant 3)", G933)
_dev(0x046D, 0x0AC4, "Logitech G535", [
    _hsc("logitech_g535.hpp", "sidetone, battery, inactive time; 20-byte HID++ long messages 11 ff <feature>"),
    _p("usb-rea case study", DOCS + "case-studies/logitech-g535.md",
       "ground truth: sidetone as level * 100 // 128, inactive time moved up to the next of 0, 1, 2, 5, 10, "
       "15 or 30 minutes, battery read off the u16be voltage through calibration points and a charging bit in the reply")])

_dev(0x1E7D, 0x3A37, "ROCCAT Elo 7.1 Air", [
    _hsc("roccat_elo_7_1_air.hpp", "lights, inactive time; 64-byte HID reports, 75 ms apart"),
    _p("usb-rea case study", DOCS + "case-studies/roccat-elo-7.1-air.md",
       "ground truth: inactive time as u16be seconds (minutes * 60), lights as four reports in a row "
       "with a 75 ms pause before each later one")])

_dev(0x054C, 0x0EBF, "Sony INZONE H5", [
    _hsc("sony_inzone_h5.hpp", "sidetone, mic volume, battery, chatmix; 64-byte HID reports wrapping Sony vendor HCI frames with a shared transaction counter and sum8 checksum"),
    _p("usb-rea case study", DOCS + "case-studies/sony-inzone-h5.md",
       "ground truth: sidetone and mic volume (0..50), battery/charging and chatmix polls sharing one +1 transaction counter with sum8 over the inner vendor payload and 0xff offline sentinel")])

_dev(0x1395, 0x009A, "Sennheiser GSP 370", [
    _hsc("sennheiser_gsp370.hpp", "sidetone, battery; CDC ACM serial over USB bulk with Bluetooth-HCI-style vendor frames (01 <op> fc <len>)"),
    _p("usb-rea case study", DOCS + "case-studies/sennheiser-gsp370.md",
       "ground truth: two-packet sidetone with 0-off and linear 6..16 non-zero range, battery poll with shorter 7-byte offline reply and interleaved unsolicited events")])

# usb-rea case studies only
_dev(0x33C3, 0x7788, "Jungle Leopard HD 9.16\" panel", [
    _p("usb-rea case study", DOCS + "case-studies/jungle-leopard-9.16.md",
       "CDC serial protocol; info reply has no status field; not a full driver")],
     limits="the same ID is used by the JL Chill Arc 360 (480x960); this entry is the 9.16\" unit, which reports 1920x462 in its info reply")

# budget gaming mice: protocol notes in each project's repository
X39CTL = "https://github.com/DeoMatiz/x39ctl"
SHARKX11 = "https://github.com/MiguelSanzBr/attackshark-x11-linux"
ATKSOFT = "https://github.com/grivia0/ATKsoft"
MOUSEHUB = "https://github.com/N1xUser/attack-shark-ajazz-mouse-hub"
M693 = "https://github.com/rajchauhan28/redragon-mouse-linux"

_dev(0x36B7, 0xFD13, "Redragon / E-YOOSO X-39 PRO", [
    _p("x39ctl", X39CTL + "/blob/main/docs/protocol.md",
       "DPI, lighting, button maps, macros; register-block writes 02 f3 <addr le> <len> with the payload at byte 8, "
       "enter/leave configuration mode 02 f5 and commit packets 02 f1 02 <mask>"),
    _p("usb-rea case study", DOCS + "case-studies/redragon-x39-pro.md",
       "ground truth: register-block writes, DPI stage address following the stage number, inverted LED brightness, "
       "commit and leave packets shared by several commands")],
     limits="writing an active stage index above 4 or a wrong button map entry can make the mouse stop responding "
            "or disable a button until it is restored (see x39ctl's safety note)")

X11 = [_p("attackshark-x11-linux", SHARKX11 + "/blob/main/docs/PROTOCOL.md",
          "DPI stages, polling rate, lighting, buttons, battery; HID feature reports with a 16-bit big-endian sum"),
       _p("ATKsoft", ATKSOFT, "Linux driver and software for Attack Shark X6 and X11"),
       _p("usb-rea case study", DOCS + "case-studies/attack-shark-x11.md",
          "ground truth: polling rate with its complement byte, active DPI stage, lighting colour and brightness, "
          "16-bit big-endian sum checksums")]
_dev(0x1D57, 0xFA60, "Attack Shark X11 (2.4 GHz receiver, shared with X6, X1, X11 Pro and X11 SE)", X11 + [
    _p("OpenMouse HUB", MOUSEHUB, "supported models and their USB IDs")],
     limits="the receiver is shared by several Attack Shark models; the model comes from byte 1 of input report 0x03")
_dev(0x1D57, 0xFA55, "Attack Shark X11 (USB cable)", X11)
_dev(0x1D57, 0xFA61, "Attack Shark X6 (USB cable)", [
    _p("ATKsoft", ATKSOFT, "Linux driver and software for Attack Shark X6 and X11"),
    _p("OpenMouse HUB", MOUSEHUB, "supported models and their USB IDs")])
_dev(0x1D57, 0x2055, "Attack Shark X6 (USB cable, second ID)", [
    _p("OpenMouse HUB", MOUSEHUB, "supported models and their USB IDs")])
_dev(0x1D57, 0x2125, "Attack Shark X11 SE (USB cable)", [
    _p("OpenMouse HUB", MOUSEHUB, "supported models and their USB IDs")])

M693P = [_p("redragon-mouse-linux", M693 + "/blob/master/PROTOCOL.md",
            "DPI, polling rate, lighting, button map, macros, battery; 17-byte feature reports "
            "08 07 00 <addr be> <len> <data> with a checksum that makes the frame sum to 0x55"),
         _p("usb-rea case study", DOCS + "case-studies/redragon-m693.md",
            "ground truth: register writes to configuration memory, polling rate divisor, 0-based active DPI stage, "
            "button slot address following the slot number")]
_dev(0x25A7, 0xFA7B, "Redragon M693-RGB (USB cable)", M693P)
_dev(0x25A7, 0xFA7C, "Redragon M693-RGB (2.4 GHz receiver)", M693P)

AJ159 = [_p("OpenMouse HUB", MOUSEHUB, "supported models and their USB IDs")]
_dev(0x248A, 0x5C2E, "Ajazz AJ159 / AJ159P (USB cable)", AJ159)
_dev(0x248A, 0x5D2E, "Ajazz AJ159 / AJ159P (USB cable)", AJ159)
_dev(0x248A, 0x5E2E, "Ajazz AJ159 / AJ159P (USB cable)", AJ159)
_dev(0x248A, 0x5B2E, "Ajazz AJ159 / AJ159P (USB cable)", AJ159)
_dev(0x248A, 0x5C2F, "Ajazz AJ159 / AJ159P (2.4 GHz receiver)", AJ159)
_dev(0x249A, 0x5C2F, "Ajazz AJ159 / AJ159P (2.4 GHz receiver)", AJ159)
_dev(0x248A, 0x5B2F, "Ajazz AJ159 / AJ159P (2.4 GHz receiver)", AJ159)

NOTE = "A matching USB ID alone does not prove your unit speaks the same protocol; check the project's notes."

USB_IDS_PATHS = ("/usr/share/hwdata/usb.ids", "/usr/share/misc/usb.ids", "/usr/share/usb.ids",
                 "/var/lib/usbutils/usb.ids", "/usr/local/share/hwdata/usb.ids")

ODB_API = "https://opendevicedb.org/api"


def parse_id(text: str) -> tuple[int, int]:
    """'1e71:170e', '0x1e71:0x170e', '1e71 170e' or 'ID 1e71:170e' (lsusb) -> (0x1e71, 0x170e)."""
    m = re.fullmatch(
        r"\s*(?:ID\s+)?(?:0x)?([0-9a-fA-F]{1,4})\s*[:\s]\s*(?:0x)?([0-9a-fA-F]{1,4})\s*",
        text,
        re.IGNORECASE,
    )
    if not m:
        raise ValueError(
            f"not a VID:PID: {text!r}. Expected a USB ID like 1e71:170e (from lsusb), "
            f"or a path to a pcap/pcapng capture"
        )
    return int(m[1], 16), int(m[2], 16)


def usb_ids_names(text: str, vid: int, pid: int) -> tuple[str | None, str | None]:
    """Vendor and product name for vid:pid from the contents of a usb.ids file."""
    vendor = product = None
    v, p = f"{vid:04x}", f"{pid:04x}"
    in_vendor = False
    for line in text.splitlines():
        if not line or line[0] == "#":
            continue
        if line[0] == "\t":
            if in_vendor and line[1] != "\t" and line[1:5].lower() == p and line[5:7] == "  ":
                product = line[7:].strip()
                break
            continue
        if in_vendor or line.startswith("C "):  # the vendor's block ended, or the class list began
            break
        if line[:4].lower() == v and line[4:6] == "  ":
            vendor, in_vendor = line[6:].strip(), True
    return vendor, product


def find_usb_ids(path: str | Path | None = None) -> Path | None:
    for c in ([path] if path else [os.environ.get("USB_IDS"), *USB_IDS_PATHS]):
        if c and Path(c).is_file():
            return Path(c)
    return None


def _fetch(url: str, timeout: float = 15.0) -> bytes:
    from urllib.request import Request, urlopen
    with urlopen(Request(url, headers={"User-Agent": "usb-rea lookup"}), timeout=timeout) as r:
        return r.read()


def opendevicedb(vid: int, pid: int, fetch=None) -> dict:
    """Records in OpenDeviceDB whose USB identifiers include vid:pid. Never raises: errors are returned."""
    want = f"{vid:04x}:{pid:04x}"
    fetch = fetch or _fetch
    try:
        index = json.loads(fetch(f"{ODB_API}/index.json"))
        hits = [r for r in index if want in [u.lower() for u in (r.get("identifiers") or {}).get("usb", [])]]
        out = []
        for r in hits[:5]:
            rec = {"id": r["id"], "vendor": r.get("vendor"), "model": r.get("model"),
                   "status": r.get("status"), "sources": r.get("sources", []),
                   "url": f"https://opendevicedb.org/devices/{r['id']}", "projects": []}
            try:
                full = json.loads(fetch(f"{ODB_API}/devices/{r['id']}.json"))
                rec["projects"] = [{"project": p.get("name"), "url": p.get("url")} for p in full.get("projects", [])]
            except Exception:  # the summary from the index is still useful
                pass
            out.append(rec)
        return {"source": ODB_API, "records": out}
    except Exception as e:
        return {"source": ODB_API, "error": f"{type(e).__name__}: {e}", "records": []}


def lookup(vid: int, pid: int, online: bool = False, usb_ids: str | Path | None = None, fetch=None) -> dict:
    """What is known about vid:pid, offline unless `online` (OpenDeviceDB) is set."""
    known = KNOWN.get((vid, pid))
    out = {"id": f"{vid:04x}:{pid:04x}", "vendor": VENDORS.get(vid), "product": known["name"] if known else None,
           "names_from": "usb-rea" if known or vid in VENDORS else None,
           "status": "documented" if known else "unknown",
           "projects": list(known["projects"]) if known else [], "limits": (known or {}).get("limits"),
           "same_vendor": sorted({p["project"] for (v, _), k in KNOWN.items() if v == vid and k is not known
                                  for p in k["projects"] if not p["project"].startswith("usb-rea")}),
           "note": NOTE}
    ids = find_usb_ids(usb_ids)
    if ids:
        v, p = usb_ids_names(ids.read_text(errors="replace", encoding="utf-8"), vid, pid)
        if v or p:
            out["vendor"], out["product"] = v or out["vendor"], out["product"] or p
            out["usb_ids"] = {"vendor": v, "product": p}
            out["names_from"] = out["names_from"] or "usb.ids"
    if online:
        odb = opendevicedb(vid, pid, fetch)
        out["opendevicedb"] = odb
        if odb["records"] and out["status"] == "unknown":
            out["status"] = "listed in OpenDeviceDB"
    return out


def from_capture(capture: str | Path) -> list[tuple[int, int, int]]:
    """(device address, vid, pid) for every device whose descriptor is in the capture."""
    from .pcap import find_ids, read_transfers
    return [(d, v, p) for d, (v, p) in sorted(find_ids(read_transfers(capture)).items())]


def render(info: dict) -> str:
    v, p = info["vendor"], info["product"]
    name = f"{p} ({v})" if p and v else p or v or "unknown device"
    L = [f"{info['id']}  {name}", f"  protocol: {info['status']}"]
    for p in info["projects"]:
        L.append(f"  - {p['project']}: {p['url']}" + (f" ({p['note']})" if p.get("note") else ""))
    if info.get("limits"):
        L.append(f"  limits: {info['limits']}")
    if info["status"] == "unknown" and info["same_vendor"]:
        L.append(f"  other devices from this vendor are handled by: {', '.join(info['same_vendor'])}")
    odb = info.get("opendevicedb")
    if odb is not None:
        if odb.get("error"):
            L.append(f"  OpenDeviceDB: not reachable ({odb['error']}); offline answer above")
        elif not odb["records"]:
            L.append("  OpenDeviceDB: no record for this ID")
        for r in odb["records"]:
            L.append(f"  OpenDeviceDB: {r['vendor']} {r['model']}, {r['status']} ({', '.join(r['sources'])}): {r['url']}")
            L += [f"    - {p['project']}: {p['url']}" for p in r["projects"]]
    if info["status"] == "unknown" and odb is None:
        L.append("  nothing known offline; try --online (OpenDeviceDB) or capture it and find out")
    if info["projects"] or (odb and odb["records"]):
        L.append(f"  note: {info['note']}")
    return "\n".join(L)



