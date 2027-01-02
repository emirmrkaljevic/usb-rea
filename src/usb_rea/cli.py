"""usb-rea command line."""
from __future__ import annotations
import argparse
import json
import sys
from pathlib import Path

from . import __version__


def _int(s):
    return int(s, 0)


def _maybe_print_update_notice(argv) -> None:
    try:
        args = sys.argv[1:] if argv is None else list(argv)
        if not args or args[0] in ("mcp", "ui") or "--version" in args or "-h" in args or "--help" in args:
            return
        if not (sys.stderr.isatty() and sys.stdout.isatty()):
            return
        from .update_check import check_update_nonblocking, format_cli_notice
        info = check_update_nonblocking(timeout=1.5)
        if info:
            print(format_cli_notice(info), file=sys.stderr)
    except Exception:
        return


def _safe_streams() -> None:
    # Windows pipes default to cp1252, which can't print arrows and other symbols in reports.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass


def main(argv=None) -> int:
    _safe_streams()
    from .pcap import _CLI_CAPTURE_WARNING
    args = sys.argv[1:] if argv is None else list(argv)
    collected: list[str] = []
    # Long-running servers show capture warnings in their own results.
    token = _CLI_CAPTURE_WARNING.set(None if args and args[0] in ("ui", "mcp") else collected)
    try:
        try:
            rc = _main(argv)
        except (ValueError, OSError, RecursionError) as e:
            for warning in collected:
                print(f"warning: {warning}", file=sys.stderr)
            msg = "input is nested too deeply" if isinstance(e, RecursionError) else str(e)
            print(f"usb-rea: {msg}", file=sys.stderr)
            return 2
        for warning in collected:
            print(f"warning: {warning}", file=sys.stderr)
    finally:
        _CLI_CAPTURE_WARNING.reset(token)
    if rc == 0:
        _maybe_print_update_notice(argv)
    return rc


def _main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="usb-rea", description="Reverse Engineer any USB gadget")
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="cmd")

    c = sub.add_parser("capture", help="start/stop a usbmon/USBPcap capture")
    c.add_argument("op", choices=["start", "stop"])
    c.add_argument("-o", "--out", default="capture.pcapng")
    c.add_argument("--bus", type=int, default=0)
    c.add_argument("-d", "--device", help="record only this device's bus and analyse only this device: "
                   "VID:PID (e.g. 04b8:0131) or bus.addr (e.g. 1.4)")

    m = sub.add_parser("mark", help="mark the action you are about to do in the vendor app, "
                       "or what it shows right now ('seen rpm 1180 temp 34', 'seen mode turbo')")
    m.add_argument("label")
    m.add_argument("-m", "--markers", default="capture.pcapng.actions.json")

    for name, hlp in (("transfers", "list parsed transfers"), ("infer", "infer protocol (JSON)"),
                      ("report", "write evidence report (markdown)"), ("scaffold", "write pyusb driver"),
                      ("dissector", "write a Wireshark Lua dissector"),
                      ("panel", "write a standalone local control panel")):
        s = sub.add_parser(name, help=hlp)
        s.add_argument("capture")
        s.add_argument("-m", "--markers")
        s.add_argument("-l", "--labels", help="no markers? actions in the order you clicked them, "
                       "';'-separated or a file with one per line; split at the pauses between them")
        s.add_argument("-d", "--device", help="which device to analyse: VID:PID (e.g. 04b8:0131), bus.addr (e.g. 1.4) "
                       "or a device address")
        s.add_argument("-o", "--out")
        if name == "scaffold":
            s.add_argument("--firmware", metavar="PATH", help="firmware file to copy as firmware.bin (default: from capture or local SANE install)")
        if name == "dissector":
            s.add_argument("-n", "--name", default="usbrea", help="protocol/filter name in Wireshark")
        if name in ("scaffold", "panel"):
            s.add_argument(
                "--backend",
                default="pyusb",
                choices=["pyusb", "hidapi"],
                help="USB backend for generated code (default: pyusb; use hidapi for HID devices)",
            )

    bn = sub.add_parser("bundle", help="build a ready-to-run Windows or Linux driver ZIP bundle")
    bn.add_argument("capture")
    bn.add_argument("--os", dest="target_os", choices=["linux", "windows"], default="windows",
                    help="target OS for the bundle (windows or linux)")
    bn.add_argument("--backend", choices=["pyusb", "hidapi"], default="pyusb",
                    help="USB library for the generated script")
    bn.add_argument("-m", "--markers", help="markers json (default: <capture>.actions.json)")
    bn.add_argument("-l", "--labels", help="';'-separated labels or file when there are no markers")
    bn.add_argument("-d", "--device", help="which device to analyse: VID:PID or bus.addr")
    bn.add_argument("-o", "--out", help="output .zip path (default: <name>-<os>.zip)")
    bn.add_argument("--firmware", metavar="PATH", help="firmware file to include as firmware.bin (default: from capture or local SANE install)")
    h = sub.add_parser("hid", help="decode a HID report descriptor (from a capture or hex)")
    h.add_argument("source", help="capture file, or descriptor hex (e.g. from /sys/class/hidraw/*/device/report_descriptor)")
    h.add_argument("--decode", metavar="HEX", help="also decode one report payload")
    h.add_argument("--type", default="Input", choices=["Input", "Output", "Feature"], help="report type for --decode")
    h.add_argument("--items", action="store_true", help="print every descriptor item")

    d = sub.add_parser("demo", help="generate a synthetic capture and run the whole pipeline")
    d.add_argument("-o", "--outdir", default="usb-rea-demo")
    d.add_argument("--device", choices=["lamp", "fan", "dial", "lcd"], default="lamp")
    d.add_argument("--try", dest="try_it", action="store_true",
                   help="fan only: then plug the generated driver into a simulated fan and drive it")
    d.add_argument("--raw", choices=["rgb565", "rgb888"], default=None,
                   help="lcd only: stream raw pixels instead of a JPEG video")
    d.add_argument("--testcard", choices=["rgb", "bgr"], default=None,
                   help="with --raw: the screen shows the test card for a while, in this channel order")
    d.add_argument("--endpoints", choices=["alternate", "blocks", "command"], default=None,
                   help="lcd only: spread each frame over two endpoints (alternate, blocks) or send the draw "
                   "command on the command endpoint (command, needs --raw rgb565)")

    d.add_argument("--inline", action="store_true",
                   help="with --raw rgb565: the draw command starts the first pixel packet instead of its own packet")
    d.add_argument("--bmp", action="store_true",
                   help="lcd only: stream BMP frames instead of a JPEG video")
    d.add_argument("--webp", action="store_true",
                   help="lcd only: stream WebP frames instead of a JPEG video")
    tc = sub.add_parser("testcard", help="write the test card picture; show it on the screen while "
                        "capturing so the report can tell RGB from BGR")
    tc.add_argument("-o", "--out", default="usb-rea-testcard.png")
    tc.add_argument("--size", default="320x240", help="WIDTHxHEIGHT, best the screen's own size")

    r = sub.add_parser("replay", help="send one packet to a real device (requires --yes)")
    r.add_argument("vid", type=_int)
    r.add_argument("pid", type=_int)
    r.add_argument("endpoint", type=_int)
    r.add_argument("hex")
    r.add_argument("--setup", help="8-byte setup packet hex for control transfers")
    r.add_argument("--yes", action="store_true")

    lk = sub.add_parser("lookup", help="before capturing: is this VID:PID already documented by an open-source project?")
    lk.add_argument("device", help="VID:PID (e.g. 1e71:170e) or a capture file (uses the IDs in its descriptors)")
    lk.add_argument("--online", action="store_true", help="also ask OpenDeviceDB (opendevicedb.org); offline by default")
    lk.add_argument("--usb-ids", help="usb.ids file for vendor/product names (default: the system's, if installed)")
    lk.add_argument("--json", action="store_true", help="print JSON instead of text")

    ud = sub.add_parser("udev", help="generate Linux udev rules so the device works without sudo")
    ud.add_argument("source", help="VID:PID (e.g. 1038:1824 or 0x1038:0x1824) or a capture file (.pcap, .pcapng, .gz)")
    ud.add_argument("-o", "--output", help="write the rules to this file (default: print to stdout)")
    ud.add_argument("--name", help="device name to include in the comment")
    ud.add_argument("-d", "--device", type=int, help="device address to use from a capture")

    sub.add_parser("mcp", help="run the MCP server (stdio)")

    doc = sub.add_parser("doctor", help="check local capture tools, USB backends and permissions")
    doc.add_argument("--json", action="store_true", help="output check results as JSON")

    u = sub.add_parser("ui", help="open the local browser interface")
    u.add_argument("--port", type=int, default=8765, help="local port to listen on (default: 8765)")
    u.add_argument("--host", default="127.0.0.1", help="local address to bind (default: 127.0.0.1)")
    u.add_argument("--no-browser", action="store_true", help="do not open a browser window automatically")
    u.add_argument("--pcap", help="preload an existing .pcap or .pcapng file")
    u.add_argument("--labels", help="labels file or ';'-separated labels for --pcap")
    u.add_argument(
        "--allow-remote",
        action="store_true",
        help="allow --host to bind a non-local address (not recommended)",
    )

    a = p.parse_args(argv)
    if a.cmd is None:
        p.print_help()
        return 0
    if a.cmd == "capture":
        from . import capture
        if a.op == "start":
            from . import devices as devmod
            bus = a.bus
            selected = None
            snapshot = devmod.snapshot_connected()
            if a.device:
                sel = devmod.parse_selector(a.device)
                if sel[0] == "addr":
                    raise ValueError("use VID:PID (for example 04b8:0131) or bus.addr (for example 1.4) with capture start --device")
                selected = devmod.resolve_connected(a.device)
                if selected is None and snapshot:
                    known = ", ".join(f"{d['bus']}.{d['devnum']} {d['vid']:04x}:{d['pid']:04x} {d['name']}".rstrip() for d in snapshot)
                    raise ValueError(f"device {a.device} is not connected. Connected devices: {known}")
                if selected is not None and not bus:
                    bus = selected["bus"]
                    print(f"recording only bus {bus}, where {selected['bus']}.{selected['devnum']} "
                          f"{selected['vid']:04x}:{selected['pid']:04x} {selected['name']}".rstrip() + " is connected")
            pid = capture.start(a.out, bus)
            saved = True
            try:
                devmod.write_sidecar(a.out, snapshot, selected)
            except OSError as exc:
                saved = False
                print(f"warning: could not save the list of connected devices ({exc}). "
                      "The analysis still works, but devices may be shown by bus.addr only.", file=sys.stderr)
            print(f"capturing to {a.out} (pid {pid})")
            if selected is not None and saved:
                print(f"Saved {selected['vid']:04x}:{selected['pid']:04x} with the capture. "
                      "report, scaffold and dissector will use it; you do not need to replug the device.")
                print("If this device loads firmware from the computer (many old scanners do), "
                      "unplug it now and plug it back in after recording has started, so the firmware upload is recorded.")
                same = [d for d in snapshot if (d["vid"], d["pid"]) == (selected["vid"], selected["pid"])]
                if len(same) > 1:
                    print("warning: more than one connected device has this VID:PID. "
                          "Use --device bus.addr to choose one: "
                          + ", ".join(f"{d['bus']}.{d['devnum']}" for d in same), file=sys.stderr)
                if selected.get("hub"):
                    print("warning: this is a USB hub, probably not the device you want.", file=sys.stderr)
            elif a.device and selected is None:
                print("warning: could not look up the connected devices, so the device choice was not saved. "
                      "Pass --device VID:PID to report, scaffold and dissector.", file=sys.stderr)
            if snapshot and not selected:
                print("Connected devices (saved with the capture so they can be named later):")
                for d in snapshot:
                    tag = " [hub]" if d.get("hub") else ""
                    print(f"  {d['bus']}.{d['devnum']} {d['vid']:04x}:{d['pid']:04x} {d['name']}{tag}")
                print("To focus on one device next time: usb-rea capture start -o FILE --device VID:PID")
        else:
            stopped = capture.stop()
            print("stopped" if stopped else "no capture running")
            if stopped and capture.last_stop_note:
                print(capture.last_stop_note)
            if stopped and getattr(capture, "last_stop_info", None):
                print(capture.last_stop_info)
            if stopped:
                from .pcap import _CLI_CAPTURE_WARNING
                collected = _CLI_CAPTURE_WARNING.get()
                shown = " ".join(x for x in (capture.last_stop_note, capture.last_stop_info) if x)
                if collected and "The end of the capture was cut off" in shown:
                    collected.clear()
        return 0
    if a.cmd == "mark":
        from .actions import append_marker
        print(json.dumps(append_marker(a.markers, a.label)))
        return 0
    if a.cmd == "replay":
        from .replay import replay
        try:
            print(replay(a.vid, a.pid, a.endpoint, bytes.fromhex(a.hex),
                         bytes.fromhex(a.setup) if a.setup else None, confirm=a.yes))
        except PermissionError as e:
            print(e, file=sys.stderr)
            return 2
        return 0
    if a.cmd == "mcp":
        from .mcp_server import run
        run()
        return 0
    if a.cmd == "doctor":
        from .doctor import format_doctor, run_doctor
        rep = run_doctor()
        print(json.dumps(rep, indent=2) if a.json else format_doctor(rep))
        return 0
    if a.cmd == "ui":
        from .ui import serve
        return serve(
            host=a.host,
            port=a.port,
            open_browser=not a.no_browser,
            pcap=a.pcap,
            labels=a.labels,
            allow_remote=a.allow_remote,
        )
    if a.cmd == "hid":
        return _hid(a)
    if a.cmd == "lookup":
        return _lookup(a)
    if a.cmd == "udev":
        return _udev(a)
    if a.cmd == "demo":
        if a.raw and a.device != "lcd":
            p.error("--raw needs --device lcd")
        if a.testcard and not a.raw:
            p.error("--testcard needs --raw")
        if a.endpoints and a.device != "lcd":
            p.error("--endpoints needs --device lcd")
        if a.endpoints == "command" and a.raw != "rgb565":
            p.error("--endpoints command needs --raw rgb565")
        if a.inline and (a.raw != "rgb565" or a.endpoints):
            p.error("--inline needs --raw rgb565 and no --endpoints")
        if a.bmp and a.device != "lcd":
            p.error("--bmp needs --device lcd")
        if a.bmp and a.raw:
            p.error("--bmp cannot be used with --raw")
        if a.webp and a.device != "lcd":
            p.error("--webp needs --device lcd")
        if a.webp and a.raw:
            p.error("--webp cannot be used with --raw")
        if a.bmp and a.webp:
            p.error("--bmp and --webp cannot be used together")
        if a.try_it and a.device != "fan":
            p.error("--try needs --device fan")
        rc = _demo(Path(a.outdir), a.device, a.raw, a.testcard, a.endpoints, a.inline, a.bmp, a.webp)
        return _try_fan(Path(a.outdir)) if a.try_it and rc == 0 else rc
    if a.cmd == "testcard":
        from .streams import write_testcard
        try:
            w, h = (int(v) for v in a.size.lower().split("x"))
        except ValueError:
            p.error("--size is WIDTHxHEIGHT, e.g. 320x240")
        if not (8 <= w <= 4096 and 8 <= h <= 4096):
            p.error("--size must be 8 to 4096 pixels each way")
        write_testcard(a.out, w, h)
        print(f"wrote {a.out} ({w}x{h}): show it on the screen for a few seconds while capturing")
        return 0
    if a.cmd == "transfers":
        from .pcap import read_transfers
        for t in read_transfers(a.capture):
            print(f"{t.frame:6d} dev {t.device:3d} ep 0x{t.endpoint:02x} {t.kind:9s} "
                  f"{'OUT' if t.is_out else 'IN '} {(t.setup.hex() + ' | ') if t.setup else ''}{t.data.hex(' ')}")
        return 0

    from .pipeline import analyze, default_markers, sha256
    labels = None
    if getattr(a, "labels", None):
        from .actions import read_labels
        labels = read_labels(a.labels)
    if a.cmd in ("infer", "report") and not labels and not a.markers \
            and not default_markers(a.capture).exists():
        # no markers and no labels: structural overview instead of an error about the missing file
        from .blind import blind, render_blind
        d = blind(a.capture, a.device)
        if d.get("selection_note"):
            print(d["selection_note"], file=sys.stderr)
        text = json.dumps(d, indent=1, default=str) if a.cmd == "infer" else render_blind(d, a.capture)
        if a.out:
            Path(a.out).write_text(text, encoding="utf-8")
            print(f"wrote {a.out}")
        else:
            print(text)
        return 0
    proto = analyze(a.capture, a.markers, a.device, labels)
    if getattr(proto, "selection_note", ""):
        print(proto.selection_note, file=sys.stderr)
    if a.cmd == "infer":
        text = json.dumps(proto.to_dict(), indent=1, default=str)
    elif a.cmd == "report":
        from .report import render
        text = render(proto, a.capture, sha256(a.capture))
    elif a.cmd == "dissector":
        from .dissector import generate
        text = generate(proto, a.name)
    elif a.cmd == "panel":
        from .ui.control import generate_control_app
        from .ui.diagrams import detect_device_type
        dtype = detect_device_type(
            filename=Path(a.capture).name,
            command_names=[c.name for c in proto.commands],
            has_streams=bool(proto.streams),
        )
        text = generate_control_app(proto, device_type=dtype, backend=a.backend)
    elif a.cmd == "bundle":
        from .bundle import build_bundle
        from .sane_firmware import prepare_firmware
        if (getattr(proto, "bulk_data", None) and proto.commands and a.backend == "pyusb") or a.firmware:
            fw_message = prepare_firmware(proto, a.firmware)
            if fw_message:
                print(fw_message)
        stem = Path(a.capture).stem.split(".")[0] or "device"
        zip_name, zip_bytes = build_bundle(
            proto,
            target_os=a.target_os,
            backend=a.backend,
            slug=stem,
            device_name=getattr(proto, "device_name", None),
            firmware=a.firmware,
        )
        out_path = Path(a.out) if a.out else Path(zip_name)
        out_path.write_bytes(zip_bytes)
        print(f"wrote {out_path} ({len(zip_bytes)} bytes)")
        return 0
    else:
        from .scaffold import generate
        from .sane_firmware import prepare_firmware
        fw_message = prepare_firmware(proto, a.firmware)
        if fw_message:
            print(fw_message, file=sys.stdout if a.out else sys.stderr)
        text = generate(proto, backend=a.backend)
    if a.out:
        out_p = Path(a.out)
        out_p.write_text(text, encoding="utf-8")
        print(f"wrote {a.out}")
        fw_bytes = getattr(proto, "_firmware_bytes", None)
        if a.cmd == "scaffold" and fw_bytes:
            fw_path = out_p.parent / "firmware.bin"
            fw_path.write_bytes(fw_bytes)
            print(f"wrote {fw_path} ({len(fw_bytes)} bytes)")
    else:
        if a.cmd == "scaffold" and getattr(proto, "_firmware_bytes", None):
            fw_path = Path("firmware.bin")
            fw_bytes = proto._firmware_bytes
            if not fw_path.exists() or fw_path.read_bytes() == fw_bytes:
                fw_path.write_bytes(fw_bytes)
                print(f"wrote {fw_path} ({len(fw_bytes)} bytes)", file=sys.stderr)
            else:
                print("usb-rea: firmware.bin already exists with different content; use -o to choose an output folder",
                      file=sys.stderr)
                return 2
        print(text)
    return 0


def _hid(a) -> int:
    from . import hid
    src = Path(a.source)
    exists = hid.is_file_source(a.source)
    if exists and src.suffix in (".pcap", ".pcapng", ".cap"):
        from .pcap import read_transfers
        found = hid.from_transfers(read_transfers(src))
        if not found:
            print("no HID report descriptor (GET_DESCRIPTOR 0x22) in this capture; "
                  "replug the device while capturing, or pass the descriptor hex", file=sys.stderr)
            return 1
        descs = [(f"device {d}, interface {i}", raw) for (d, i), raw in sorted(found.items())]
    elif exists:
        raw = src.read_bytes()
        descs = [(str(src), raw)]
    else:
        try:
            descs = [("hex", bytes.fromhex(a.source.replace("0x", "").replace(",", " ")))]
        except ValueError:
            shown = a.source if len(a.source) <= 60 else a.source[:60] + "..."
            print(f"not a file and not descriptor hex: {shown}", file=sys.stderr)
            return 2
    for name, raw in descs:
        desc = hid.parse(raw)
        print(f"# {name}: {len(raw)} bytes, top level {', '.join(desc.top_usages) or '?'}")
        if a.items:
            print(hid.dump(desc))
        for r in desc.reports:
            print(f"\n{r.title()}")
            for f in r.fields:
                print(f"  {f.describe()}")
        if a.decode:
            print(f"\n{a.type} {a.decode}:")
            for label, v in hid.decode(desc, a.type, bytes.fromhex(a.decode)):
                print(f"  {label} = {v}")
    return 0


def _udev(a) -> int:
    import os
    from . import udev

    ids = udev.parse_device_id(a.source)
    if ids is not None:
        if a.device is not None:
            raise ValueError("--device can only be used with a capture file")
        vid, pid = ids
    else:
        src = Path(a.source)
        if not src.is_file():
            raise ValueError(
                f"not a VID:PID or a capture file: {a.source!r}. "
                "Expected a USB ID like 1038:1824, or a path to a .pcap, .pcapng or .gz capture"
            )
        vid, pid = udev.ids_from_capture(src, a.device)
        if a.output:
            out = Path(a.output)
            sources = [src, Path(str(src) + ".actions.json")]
            for protected in sources:
                if out.exists() and not out.is_symlink() and protected.exists() and os.path.samefile(out, protected):
                    raise ValueError("refusing to overwrite the input capture or its markers")
    name = a.name
    if name is None:
        from .lookup import KNOWN
        known = KNOWN.get((vid, pid))
        if known:
            name = known["name"]
    text = udev.generate_udev_rules(vid, pid, device_name=name)
    if a.output is not None:
        udev.write_udev_rules(a.output, text)
        print(f"wrote {a.output}")
    else:
        sys.stdout.write(text)
    return 0


def _lookup(a) -> int:
    from . import lookup
    if Path(a.device).is_file():
        ids = [(v, p) for _, v, p in lookup.from_capture(a.device)]
        if not ids:
            print("no device descriptor (GET_DESCRIPTOR) in this capture; replug the device while capturing, "
                  "or pass the VID:PID from lsusb", file=sys.stderr)
            return 1
    else:
        try:
            ids = [lookup.parse_id(a.device)]
        except ValueError as e:
            print(e, file=sys.stderr)
            return 2
    infos = [lookup.lookup(v, p, online=a.online, usb_ids=a.usb_ids) for v, p in ids]
    print(json.dumps(infos if len(infos) > 1 else infos[0], indent=1) if a.json
          else "\n\n".join(lookup.render(i) for i in infos))
    return 0


def _demo(outdir: Path, device: str = "lamp", raw: str | None = None, testcard: str | None = None,
          endpoints: str | None = None, inline: bool = False, bmp: bool = False,
          webp: bool = False) -> int:
    from .synth import make_capture
    from .pipeline import analyze, sha256
    from .report import render
    from .scaffold import generate
    outdir.mkdir(parents=True, exist_ok=True)
    # the fan's vendor app also polls its status, so the demo shows decoded replies too
    # and the markers note what its screen showed ('seen rpm 1186 temp 39 mode auto'), which names the readings
    # it also opens a session first (hello, auth with the token from the hello reply, start) and twice more
    # later, once with a calibrate step because the fan answered auth with "needs calibration";
    # its app only sets a color in mode 3, which the driver then does first
    # the lcd's app streams a JPEG video to the screen the whole time, which is set apart from brightness
    # (with --raw it sends raw pixels instead, behind a draw command that names the screen region;
    # with --bmp/--webp it streams BMP or WebP frames instead of JPEG)
    cap, _ = make_capture(outdir / f"{device}.pcap", device=device, poll=0.5 if device == "fan" else 0.0,
                          observe=device == "fan", handshake=device == "fan", branch=device == "fan",
                          states=device == "fan", image_stream=device == "lcd", raw=raw,
                          testcard=testcard, endpoints=endpoints, inline=inline, bmp=bmp, webp=webp)
    proto = analyze(cap)
    (outdir / "report.md").write_text(render(proto, str(cap), sha256(cap)), encoding="utf-8")
    (outdir / f"{device}_driver.py").write_text(generate(proto), encoding="utf-8")
    from .dissector import generate as dissector
    (outdir / f"{device}.lua").write_text(dissector(proto), encoding="utf-8")
    (outdir / "__init__.py").touch()
    print(f"captured {sum(len(c.samples) for c in proto.commands)} labelled actions, "
          f"device {proto.vid:04x}:{proto.pid:04x}\n")
    for c in proto.commands:
        print(f"{c.name:12s} {c.confidence:4.0%}  " + " | ".join(f.describe() for f in c.fields))
    for st in proto.streams:
        from .streams import describe
        print(f"\nimage stream, kept out of the commands: {describe(st)} (driver: send_image())")
    from .states import fmt
    for r in proto.states:
        if r.get("source") == "reply":
            print(f"  {r['command']} only sent while the device reported {r['state']} {fmt(r['value'])} "
                  f"({r['count']}x; other commands ran while it reported {', '.join(map(fmt, r['other_values']))}): "
                  "the driver reads it first" + (f" and switches with {r['setter']['command']} "
                                                 f"{fmt(r['setter']['value'])}" if r["setter"] else ""))
            continue
        print(f"  {r['command']} only sent while {r['state']} {r['value']:g} ({r['count']}x; other commands "
              f"ran in {r['state']} {', '.join(f'{v:g}' for v in r['other_values'])}): the driver sets it first")
    for sw in proto.switches:
        print(f"  {sw['command']} switches {sw['state']} to {fmt(sw['enter'])} inside the action ({sw['count']}x)"
              + (", then back" if sw["restore"] == "previous" else
                 f", then to {fmt(sw['restore'])}" if sw["restore"] is not None else "")
              + ": the driver does the same")
    if proto.handshake:
        print(f"\nhandshake ({len(proto.handshake)} messages sent once when the app opens the device):")
        for st in proto.handshake:
            reuse = "".join(f", bytes {u['offset']}-{u['offset'] + u['width'] - 1} = token from step {u['step']}"
                            for u in st["uses"])
            if st.get("retries"):
                reuse += f", sent {len(st['retries']) + 1}x (the app retried)"
            if st.get("reopens"):
                reuse += f", sent again {len(st['reopens'])}x later (session reopened)"
            print(f"  {st['step']}. {st['request'] or '(control read)'} -> {st['expect'] or 'no reply'}{reuse}")
            br = st.get("branches")
            for v, c in (br["cases"].items() if br else ()):
                then = "the steps below" if c["main"] else ", ".join(
                    f"{x['request']} -> {x['expect'] or 'no reply'}" for x in c["steps"])
                print(f"     reply byte {br['offset']} = {v} ({c['count']}x"
                      f"{', most common' if v == br['default'] else ''}): {then}")
    if proto.responses:
        print("\ndevice replies:")
        for r in proto.responses:
            print(f"{r.query:12s} {r.explained}/{r.length}  " + " | ".join(f.describe() for f in r.fields))
    if proto.observations:
        hit = sum(bool(o["matched"]) for o in proto.observations)
        print(f"\n{hit} of {len(proto.observations)} 'seen' observations matched a reply byte "
              f"({', '.join(sorted({o['name'] for o in proto.observations if o['matched']}))})")
    print(f"\nwrote {outdir}/report.md, {outdir}/{device}_driver.py and the Wireshark dissector {outdir}/{device}.lua")
    return 0


def _try_fan(outdir: Path) -> int:
    """Load the generated fan driver and drive a simulated fan with it (simfan.py follows the real protocol,
    not the inferred one, so a wrong CRC, token or mode byte is rejected the way a device would)."""
    import importlib.util
    from .simfan import SimFan
    spec = importlib.util.spec_from_file_location("fan_driver", outdir / "fan_driver.py")
    drv = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(drv)
    fan = SimFan(seed=2026)
    print("\nplugging fan_driver.py into a simulated fan (new session token, checks every CRC):")
    seen = 0

    def wire(what):
        nonlocal seen
        print(f"  {what}")
        for d, data in fan.log[seen:]:
            print(f"      {'->' if d == 'out' else '<-'} {data.hex(' ')}")
        seen = len(fan.log)
    try:
        dev = drv.Device(fan)
        wire("Device()  opens the session: hello, auth with the token, start")
        dev.set_fan(2400)
        wire("set_fan(2400)")
        dev.set_color(255, 64, 0)
        wire("set_color(255, 64, 0)  (switches to turbo first, as the app did)")
        for _ in range(2):
            r = dev.query_poll_1()
        wire(f"query_poll_1()  -> rpm {r.get('rpm')}, temp {r.get('temp')}, mode {r.get('mode')}")
    except (IOError, RuntimeError) as e:
        print(f"\nthe simulated fan rejected the driver: {e}")
        return 1
    print(f"\nfan state: {fan.state()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
