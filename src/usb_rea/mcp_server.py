"""MCP server exposing usb-rea to AI agents (stdio). Requires `pip install usb-rea[mcp]`."""
from __future__ import annotations
import functools
import json
from typing import Annotated

from pydantic import Field


def build():
    try:  # mcp >= 2
        from mcp.server.mcpserver import MCPServer as FastMCP
    except ImportError:  # mcp 1.x
        from mcp.server.fastmcp import FastMCP
    from . import capture as cap
    from .actions import append_marker, read_labels
    from .pipeline import analyze, sha256, default_markers
    from .report import render
    from .scaffold import generate
    from .replay import replay as _replay

    from . import __version__
    try:
        app = FastMCP("usb-rea", version=__version__)
    except TypeError:  # mcp 1.x FastMCP has no version argument
        app = FastMCP("usb-rea")

    from .pcap import CaptureFormatError
    try:
        from mcp.server.mcpserver.exceptions import ToolError
    except ImportError:
        from mcp.server.fastmcp.exceptions import ToolError

    register = app.tool

    def tool(*args, **kwargs):
        decorate = register(*args, **kwargs)

        def wrap(fn):
            @functools.wraps(fn)
            def guarded(*a, **k):
                try:
                    return fn(*a, **k)
                except CaptureFormatError as exc:
                    raise ToolError(str(exc)) from None
            return decorate(guarded)
        return wrap

    app.tool = tool

    def _labels(labels: str | None) -> list[str] | None:
        return read_labels(labels) if labels else None

    @app.tool()
    def capture_start(
        out: Annotated[str, Field(description="Output pcapng path (overwritten if it already exists)")] = "capture.pcapng",
        bus: Annotated[int, Field(description="usbmon bus number N for /dev/usbmonN; ignored on Windows/USBPcap. Default 0")] = 0,
        device: Annotated[str | None, Field(description="VID:PID (e.g. '04b8:0131') or bus.addr of the device to focus on. On Linux only its bus is recorded, and later analysis uses only this device")] = None,
    ) -> str:
        """Start a USB traffic capture into `out` (usbmon on Linux, USBPcap on Windows).

        Side effects: launches a background capture process that keeps writing until capture_stop.
        Needs elevated privileges on Linux (usbmon; typically root or a usbmon group). Does not
        touch the device itself. Pair every start with capture_stop; do not start a second capture
        while one is running. Prefer this over analysis tools when you still need live traffic.
        """
        from . import devices as devmod
        snapshot = devmod.snapshot_connected()
        selected = None
        if device:
            selected = devmod.resolve_connected(device)
            if selected is None and snapshot:
                return json.dumps({"error": f"device {device} is not connected", "connected": snapshot})
            if selected is not None and not bus:
                bus = selected["bus"]
        pid = cap.start(out, bus)
        try:
            devmod.write_sidecar(out, snapshot, selected)
        except OSError:
            pass
        return json.dumps({"status": f"capturing to {out}, pid {pid}", "bus": bus,
                           "selected": selected, "connected": snapshot}, default=str)

    @app.tool()
    def capture_stop() -> str:
        """Stop the running capture started by capture_start.

        Side effects: terminates the background capture process. The pcapng at the path given to
        capture_start is left on disk for report/diff_actions/scaffold_driver. Returns
        'no capture running' if nothing was started (not an error). Call this before analysing.
        """
        if not cap.stop():
            return "no capture running"
        if cap.last_stop_note:
            return "stopped. " + cap.last_stop_note
        if getattr(cap, "last_stop_warning", None):
            return "stopped. " + cap.last_stop_warning
        return "stopped"

    @app.tool()
    def mark_action(
        label: Annotated[str, Field(description="Action label, ideally with a value, e.g. 'brightness 50%' or 'color 255 0 0'; or an observation starting with 'seen', e.g. 'seen rpm 1180 temp 34'")],
        capture: Annotated[str, Field(description="Capture path whose sidecar markers file (<capture>.actions.json) is updated")] = "capture.pcapng",
    ) -> str:
        """Record that the human is about to click this action in the vendor app.

        Side effects: appends {label, start, end} to <capture>.actions.json (creates the file).
        Call while capture_start is running, immediately before each click; end times are closed
        when the next mark arrives. Use the same label stem with different values (brightness 0%,
        50%, 100%) so inference can fit scales. For an already-finished Wireshark capture without
        markers, skip this and pass `labels` to report/diff_actions instead.
        A label starting with 'seen' ('seen rpm 1180', 'seen rpm 1180 temp 34') is an observation,
        not an action: what the vendor app displays right now. It does not end the current action
        and is never diffed; analysis uses it to name and scale the device's reply readings
        (rpm = raw, temp = (raw - 40) / 2). Mark it when the human reads a value off the screen.
        On/off states ('seen pump on', 'seen pump off, alarm on') name single status-flag bits; words
        ('seen mode silent', 'seen mode turbo, rpm 3900': the word last or before a comma) name a mode
        byte with a value -> word map; negative values ('seen temp -5') allow signed i8/i16 readings.
        """
        return json.dumps(append_marker(default_markers(capture), label))

    @app.tool()
    def diff_actions(
        capture: Annotated[str, Field(description="Path to a usbmon or USBPcap pcap/pcapng file")],
        markers: Annotated[str | None, Field(description="Markers JSON path; default <capture>.actions.json. Ignored when labels is set")] = None,
        device: Annotated[int | str | None, Field(description="Which device to analyse: VID:PID (e.g. '04b8:0131'), bus.addr (e.g. '1.4') or a device address. Default: picked automatically; if several devices are plausible the tool asks you to choose")] = None,
        labels: Annotated[str | None, Field(description="Marker-free mode: ';'-separated labels in click order, or a text file path (one label per line). Splits traffic at the largest pauses between host→device messages")] = None,
    ) -> str:
        """Diff packets per labelled action and infer the protocol (JSON: byte roles + evidence frames).

        The JSON also has `background` (periodic polls set aside) and `responses`: device replies paired
        with the query they answer (command, background poll or GET_REPORT), or status reports the
        device sends on its own at a steady rhythm (source "report", `period_ms`), with byte roles
        (const, echo of a query byte, value fitted to the labels, counter, checksum, or reading with
        its observed min/max) and query/reply frame numbers. A reading that 'seen' markers explain
        gets `name`, `scale` and `bias` (raw = value * scale + bias, `signed` for i8/i16, `frac` 10 or
        100 for a whole-number byte followed by a tenths/hundredths byte, `ratio` [n, d] when the
        app drops the fraction: value = (raw - bias) * n // d, `curve` [[raw, shown], ...] when the
        app reads it through calibration points, straight between them with the fraction dropped) plus the
        observations in `observed`; a named mode has `table` (raw value -> word the app showed);
        `observations` lists every 'seen' value and which reply bytes it matched. `handshake` lists the
        messages sent once before the first action (request, reply, `expect` with `??` for token and
        checksum bytes, `uses`/`tokens` for reply bytes reused later as a session token, checksums,
        `retries`, `reopens`, and `branches` on a step whose reply byte decided what the app sent next).
        `states` lists commands the app only sent after a mode command chose one value (also on the
        command as `requires`: state, value, count, other values seen, evidence frames), and with
        `source` "reply" those it only sent while a named status reply byte showed one mode or flag
        value (`reply`, `where`, `reply_frames`, and `setter`: the command seen to make the reply show it).
        `switches` lists actions where the app sent a state command first (`enter`) and maybe again
        after (`restore`: "previous", a value or null); that command's packets are kept out of the
        action, which carries the same `switch`.
        `streams` lists continuous image streams to a screen (JPEG/PNG/GIF/BMP/WEBP, or raw RGB565/RGB888 pixels
        found by size with `raw` true): endpoint, `endpoints` (every host->device endpoint the frame bytes
        go to, with `endpoint_layout` 'alternate' or 'blocks' when there are several) and
        `header_endpoint` (where the draw command goes, when not with the pixels), format, frame and packet counts, chunk size, per-packet
        header (`nn` packet count, `ii` index, 8 or 16 bit), image size, frame rate, the device's
        per-frame `ack` and for raw streams `header_packet` (the command before each frame, or at the start of its first packet when
        `header_inline` is true), `region`
        (x/y/width/height fields), `byteorder`, `size_alternatives` and `channel_order` ('rgb' or 'bgr',
        null = unknown; only settled by frames showing the `usb-rea testcard` picture, see
        `channel_evidence`), and `scan` (null, or `columns`/`flip_x`/`flip_y` when the test card
        shows the screen reads its pixels column by column or from another corner); those packets
        are kept out of the commands.

        Read-only analysis: does not write files or talk to hardware. Uses markers from mark_action
        or `labels` for a finished capture with pauses between clicks; when neither is given and no
        <capture>.actions.json exists, falls back to blind structural analysis (mode "blind": message
        groups, constant/varying bytes, candidate counters, checksums and periodic polls). Prefer
        report when the human wants a Markdown evidence write-up; prefer scaffold_driver /
        wireshark_dissector when they want generated code.
        """
        if not labels and not markers and not default_markers(capture).exists():
            from .blind import blind
            return json.dumps(blind(capture, device), default=str)
        return json.dumps(analyze(capture, markers, device, _labels(labels)).to_dict(), default=str)

    @app.tool()
    def report(
        capture: Annotated[str, Field(description="Path to a usbmon or USBPcap pcap/pcapng file")],
        markers: Annotated[str | None, Field(description="Markers JSON path; default <capture>.actions.json. Ignored when labels is set")] = None,
        device: Annotated[int | str | None, Field(description="Which device to analyse: VID:PID (e.g. '04b8:0131'), bus.addr (e.g. '1.4') or a device address. Default: picked automatically; if several devices are plausible the tool asks you to choose")] = None,
        labels: Annotated[str | None, Field(description="Marker-free mode: ';'-separated labels in click order, or a text file path (one label per line)")] = None,
    ) -> str:
        """Generate a Markdown evidence report: every claim links to frame numbers in the capture.

        Includes a 'Device responses' section when the device answers queries (status polls,
        command ACKs, GET_REPORT) or sends status reports on its own, saying which reply bytes could not be explained, a 'Handshake'
        section for messages sent once before the first action (session setup, tokens), and an
        'Observations' section for 'seen' markers (named readings and unmatched observations).

        Read-only: returns Markdown text (does not write a file). Same inputs as diff_actions;
        when neither markers nor labels is given and no <capture>.actions.json exists, returns a
        blind structural overview instead of failing on the missing markers file.
        Use after capture_stop (or on an existing pcap). Choose this over diff_actions when the
        human should read the protocol; choose scaffold_driver when they need a pyusb driver.
        """
        if not labels and not markers and not default_markers(capture).exists():
            from .blind import blind, render_blind
            return render_blind(blind(capture, device), capture)
        return render(analyze(capture, markers, device, _labels(labels)), capture, sha256(capture))

    @app.tool()
    def scaffold_driver(
        capture: Annotated[str, Field(description="Path to a usbmon or USBPcap pcap/pcapng file")],
        markers: Annotated[str | None, Field(description="Markers JSON path; default <capture>.actions.json. Ignored when labels is set")] = None,
        device: Annotated[int | str | None, Field(description="Which device to analyse: VID:PID (e.g. '04b8:0131'), bus.addr (e.g. '1.4') or a device address. Default: picked automatically; if several devices are plausible the tool asks you to choose")] = None,
        labels: Annotated[str | None, Field(description="Marker-free mode: ';'-separated labels in click order, or a text file path (one label per line)")] = None,
        backend: Annotated[str, Field(description="Driver backend: 'pyusb' (default) or 'hidapi' (for HID devices)")] = "pyusb",
    ) -> str:
        """Generate a standalone Python/pyusb driver source for the inferred protocol.

        One set_<command>() per command; when the device replies, also query_<name>() methods that
        send the command/poll (or GET_REPORT), read the reply and return it decoded as a dict
        (readings named by 'seen' markers come back scaled and modes as words, e.g.
        {'rpm': 1180, 'temp': 34, 'mode': 'turbo', 'ok': True}). When the capture has a handshake,
        Device() replays it in open() before any command and checks the fixed reply bytes. A command
        the app only sent in one mode first calls the mode setter (Device(auto_state=False) raises
        StateError instead). A capture with an image stream to a screen adds send_image(image), which
        takes JPEG bytes (or, for a raw stream, a Pillow image or RGB565/RGB888 bytes, optionally a
        region at x, y), chunks it behind the captured header and returns the device's ack.

        Read-only analysis that returns driver source as text (does not write a file or open the
        device). Same capture/markers/labels inputs as report. Prefer wireshark_dissector when the
        goal is to keep decoding traffic in Wireshark; use replay_packet only after the human
        approved a specific packet from this driver.
        """
        if backend not in ("pyusb", "hidapi"):
            raise ValueError("backend must be 'pyusb' or 'hidapi'")
        return generate(analyze(capture, markers, device, _labels(labels)), backend=backend)

    @app.tool()
    def wireshark_dissector(
        capture: Annotated[str, Field(description="Path to a usbmon or USBPcap pcap/pcapng file")],
        markers: Annotated[str | None, Field(description="Markers JSON path; default <capture>.actions.json. Ignored when labels is set")] = None,
        device: Annotated[int | str | None, Field(description="Which device to analyse: VID:PID (e.g. '04b8:0131'), bus.addr (e.g. '1.4') or a device address. Default: picked automatically; if several devices are plausible the tool asks you to choose")] = None,
        name: Annotated[str, Field(description="Wireshark protocol/filter prefix (fields become <name>.command, <name>.checksum_ok, …)")] = "usbrea",
        labels: Annotated[str | None, Field(description="Marker-free mode: ';'-separated labels in click order, or a text file path (one label per line)")] = None,
    ) -> str:
        """Generate a Wireshark Lua dissector for the inferred protocol.

        Read-only: returns Lua source as text. Labels commands, decodes values/counters/lookups,
        and verifies checksums (usbrea.checksum_ok + expert warning). Load with
        `wireshark -X lua_script:<file>.lua capture.pcapng` or the same flag on tshark. Prefer
        scaffold_driver for a pyusb driver; prefer hid_descriptor to inspect HID report layouts.
        """
        from .dissector import generate as dissector
        return dissector(analyze(capture, markers, device, _labels(labels)), name)

    @app.tool()
    def hid_descriptor(
        source: Annotated[str, Field(description="Capture path (searches for GET_DESCRIPTOR 0x22) or raw descriptor hex / hidraw report_descriptor bytes as hex")],
        decode_hex: Annotated[str | None, Field(description="Optional report payload hex to decode with the descriptor")] = None,
        report_type: Annotated[str, Field(description="Report type for decode_hex: Input, Output, or Feature")] = "Input",
    ) -> str:
        """Decode a HID report descriptor (and optionally one report payload).

        Read-only. When `source` is a capture path, finds GET_DESCRIPTOR type 0x22 transfers
        (replug the device while capturing if none are present). When `source` is hex, parses that
        descriptor directly (e.g. from /sys/class/hidraw/*/device/report_descriptor). Use this to
        understand report IDs/sizes before or alongside report/scaffold_driver; it does not infer
        vendor protocol fields from labelled actions.
        """
        from . import hid
        from .pcap import read_transfers
        if hid.is_file_source(source):
            capture_warnings: list[str] = []
            found = hid.from_transfers(read_transfers(source, warnings=capture_warnings))
            raws = {f"{d}:{i}": r for (d, i), r in found.items()}
        else:
            raws = {"hex": bytes.fromhex(source.replace("0x", "").replace(",", " "))}
        out = {}
        for k, raw in raws.items():
            desc = hid.parse(raw)
            out[k] = desc.to_dict()
            if decode_hex:
                out[k]["decoded"] = hid.decode(desc, report_type, bytes.fromhex(decode_hex))
        result = out or {"error": "no HID report descriptor in capture"}
        if hid.is_file_source(source) and capture_warnings:
            result["capture_warning"] = capture_warnings[0]
        return json.dumps(result)

    @app.tool()
    def lookup_device(
        device: Annotated[str, Field(description="USB VID:PID as hex, e.g. '1e71:170e', or a capture path (looks up every device whose descriptor it contains)")],
        online: Annotated[bool, Field(description="Also query OpenDeviceDB's read-only public API; default false (offline table and local usb.ids only)")] = False,
    ) -> str:
        """Before capturing: is this device's protocol already documented by an open-source project?

        Returns JSON per device: `vendor`/`product` names, `status` ('documented', 'unknown', or
        'listed in OpenDeviceDB'), `projects` (liquidctl, rivalcfg, turing-smart-screen-python,
        linux-thermalright-lcd-control, OpenRGB, OpenRazer, HeadsetControl, usb-rea's own case studies, with links and notes), `limits`
        (e.g. a generic chip ID shared by unrelated products), `same_vendor` and with online=true
        `opendevicedb` (matching records and their projects, or `error` when the network is down).
        Read-only: sends only the VID:PID, never capture contents. A matching ID is a hint, not proof
        of the same protocol; an unknown device stays 'unknown'. Use it before capture_start.
        """
        from pathlib import Path
        from . import lookup
        try:
            ids = ([(v, p) for _, v, p in lookup.from_capture(device)] if Path(device).is_file()
                   else [lookup.parse_id(device)])
        except ValueError as e:
            return json.dumps({"error": str(e)})
        if not ids:
            return json.dumps({"error": "no device descriptor in capture"})
        return json.dumps([lookup.lookup(v, p, online=online) for v, p in ids])

    @app.tool()
    def replay_packet(
        vid: Annotated[int, Field(description="USB vendor id (integer, e.g. 0x1234 or 4660)")],
        pid: Annotated[int, Field(description="USB product id (integer)")],
        endpoint: Annotated[int, Field(description="Endpoint address (e.g. 0x01 OUT); for control transfers use 0 with setup_hex")],
        hex_data: Annotated[str, Field(description="Payload bytes as hex (spaces optional), e.g. 'aa 01 ff 00 00 ab'")],
        user_confirmed: Annotated[bool, Field(description="Must be true only after a human approved this exact packet; otherwise the call is refused")] = False,
        setup_hex: Annotated[str | None, Field(description="Optional 8-byte control setup packet as hex; when set, sends a control transfer instead of bulk/interrupt")] = None,
    ) -> str:
        """Send one packet to real USB hardware (destructive / irreversible on the device).

        Side effects: opens the device via libusb/pyusb and writes the packet. Refuses unless
        user_confirmed=true after the human approved this exact vid/pid/endpoint/hex_data
        (and setup_hex if any). Needs OS permission to open the device. Prefer scaffold_driver to
        generate a driver first; never set user_confirmed from an agent guess.
        """
        try:
            return _replay(vid, pid, endpoint, bytes.fromhex(hex_data),
                           bytes.fromhex(setup_hex) if setup_hex else None, confirm=user_confirmed)
        except PermissionError as e:
            return f"refused: {e}"

    return app


def run():
    build().run()
