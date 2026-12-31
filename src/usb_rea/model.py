"""Core data model."""
from __future__ import annotations
from dataclasses import dataclass, field

XFER_NAMES = {0: "iso", 1: "interrupt", 2: "control", 3: "bulk"}


@dataclass
class Transfer:
    """One USB data movement seen in a capture (an OUT submission or an IN completion)."""
    frame: int            # 1-based frame number in the capture (matches Wireshark)
    ts: float             # seconds since epoch
    bus: int
    device: int
    endpoint: int         # includes direction bit 0x80 for IN
    xfer_type: int        # 0 iso, 1 interrupt, 2 control, 3 bulk
    setup: bytes | None   # 8-byte setup packet for control transfers
    data: bytes

    @property
    def is_in(self) -> bool:
        return bool(self.endpoint & 0x80)

    @property
    def is_out(self) -> bool:
        return not self.is_in

    @property
    def is_vendor_control_out(self) -> bool:
        """Zero-length vendor control OUT request (e.g. USBXpress flush/flow-control)."""
        return (self.is_out and self.xfer_type == 2 and self.setup is not None
                and not self.data and ((self.setup[0] >> 5) & 3) == 2)

    @property
    def is_host_message(self) -> bool:
        """Host->device message carrying data, or a zero-length vendor control OUT request."""
        return self.is_out and (bool(self.data) or self.is_vendor_control_out)

    @property
    def kind(self) -> str:
        return XFER_NAMES.get(self.xfer_type, str(self.xfer_type))

    def key(self) -> tuple:
        """Channel identity used to align messages across actions."""
        s = self.setup[:4].hex() if self.setup else ""
        return (self.device, self.endpoint, self.xfer_type, s)


@dataclass
class Action:
    label: str
    start: float
    end: float
    transfers: list[Transfer] = field(default_factory=list)

    @property
    def name(self) -> str:
        return split_values(self.label)[0]

    @property
    def value(self) -> float | None:
        return split_label(self.label)[1]

    @property
    def values(self) -> list[float]:
        return split_values(self.label)[1]


def split_label(label: str) -> tuple[str, float | None]:
    """'brightness 50%' -> ('brightness', 50.0); 'power on' -> ('power', 1.0); 'reset' -> ('reset', None)."""
    import re
    label = label.strip()
    m = re.match(r"^(.*?)[\s=:]+(-?\d+(?:\.\d+)?)\s*%?$", label)
    if m:
        return m.group(1).strip().lower(), float(m.group(2))
    # the number can come first or in the middle: '50 DPI scan', 'scan at 75 dpi'
    toks = re.split(r"\s+", label)
    nums = [i for i, t in enumerate(toks) if re.fullmatch(r"-?\d+(?:\.\d+)?%?", t)]
    units = {"dpi", "hz", "khz", "mhz", "%", "rpm", "ms"}
    leading_or_unit = nums and (nums[0] == 0 or (nums[0] + 1 < len(toks) and toks[nums[0] + 1].lower() in units))
    if len(nums) == 1 and len(toks) >= 2 and leading_or_unit:
        i = nums[0]
        name = " ".join(toks[:i] + toks[i + 1:]).strip().lower()
        if name:
            return name, float(toks[i].rstrip("%"))
    words = label.lower().split()
    if len(words) >= 2 and words[-1] in ("on", "off", "true", "false", "yes", "no"):
        return " ".join(words[:-1]), 1.0 if words[-1] in ("on", "true", "yes") else 0.0
    return label.lower(), None


def split_values(label: str) -> tuple[str, list[float]]:
    """'color 255, 24, 0' or 'color #ff1800' -> ('color', [255, 24, 0]); falls back to split_label."""
    import re
    toks = []
    for t in re.split(r"[\s,=:;/]+", label.strip()):
        if not t:
            continue
        hx = re.fullmatch(r"#([0-9a-fA-F]{6})", t)
        if hx and toks:
            h = hx.group(1)
            toks.extend(str(int(h[i:i + 2], 16)) for i in (0, 2, 4))
        else:
            toks.append(t)
    name, nums = [], []
    for t in toks:
        m = re.fullmatch(r"(-?\d+(?:\.\d+)?)%?", t)
        if m and name:
            nums.append(float(m.group(1)))
        elif nums:
            break
        else:
            name.append(t)
    if len(nums) >= 2 and len(name) + len(nums) == len(toks):
        return " ".join(name).lower(), nums
    # 'led 1 color 255 0 0': one number inside the name (a channel or zone) and two or more after
    # it. The inner number becomes the first value, as if written 'led color 1 255 0 0'.
    num = [bool(re.fullmatch(r"-?\d+(?:\.\d+)?%?", t)) for t in toks]
    inner = [i for i in range(1, len(toks)) if num[i] and not num[i - 1]]
    if len(inner) == 2 and inner[0] + 1 < len(toks) and not num[inner[0] + 1] \
            and all(num[inner[1]:]) and len(toks) - inner[1] >= 2:
        i, j = inner
        words = toks[:i] + toks[i + 1:j]
        return " ".join(words).lower(), [float(toks[i].rstrip("%"))] + [float(t.rstrip("%")) for t in toks[j:]]
    n, v = split_label(label)
    return n, [] if v is None else [v]


def is_observation(label: str) -> bool:
    """'seen rpm 1180' notes what the vendor app displayed; it is not an action."""
    import re
    return bool(re.match(r"\s*seen\b", label, re.I))


def split_observation(label: str) -> list[tuple[str, float | str]]:
    """'seen rpm 1180, temp 34°C' -> [('rpm', 1180.0), ('temp', 34.0)]; [] for other labels.
    On/off states count as 1/0: 'seen pump on, alarm off' -> [('pump', 1.0), ('alarm', 0.0)].
    A word as the last of two or more words of a part is a mode or other enum value, kept as text:
    'seen mode turbo' -> [('mode', 'turbo')], 'seen rpm 1180 fan mode quiet' -> [..., ('fan mode', 'quiet')].
    A comma between digits is a thousands separator before exactly three digits ('1,180' -> 1180) and a
    decimal comma otherwise ('41,5' -> 41.5); a comma followed by a space still separates parts."""
    import re
    if not is_observation(label):
        return []
    body = label.strip()[4:]
    # numbers as Windows apps print them in many locales: '1,180 rpm' (thousands), '41,5 °C' (decimal)
    body = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", body)
    body = re.sub(r"(?<=\d),(?=\d)", ".", body)
    out = []
    for part in re.split(r"[,;]+", body):
        name = []
        for t in re.split(r"[\s=:]+", part.strip()):
            v = re.fullmatch(r"(-?\d+(?:\.\d+)?)(?:%|°?[a-zA-Z]{0,3})", t)
            state = {"on": 1.0, "off": 0.0, "true": 1.0, "false": 0.0, "yes": 1.0, "no": 0.0}.get(t.lower())
            if (v or state is not None) and name:
                out.append((" ".join(name).lower(), float(v.group(1)) if v else state))
                name = []
            elif t and not v:
                name.append(t)
        if len(name) >= 2:
            out.append((" ".join(name[:-1]).lower(), name[-1].lower()))
    return out
