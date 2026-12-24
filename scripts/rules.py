from __future__ import annotations
from decimal import Decimal
import re

LARGER_PACKAGES = ["1206", "1210", "2010", "2512"]
DISABLED_PACKAGES = {"01005"}

IMPERIAL_ORDER = ["01005", "0201", "0402", "0603", "0805", "1206", "1210", "2010", "2512"]
AUTO_PACKAGES = ["0402", "0603", "0805"]
MINIMUMS = ["0201", *AUTO_PACKAGES]  # 0201 requires an explicit package.
PKG_ALIASES = {
    "SMA(DO-214AC)": "SMA",
    "SMA": "SMA",
    "DO-214AC": "SMA",
    "SMB(DO-214AA)": "SMB",
    "SMB": "SMB",
    "DO-214AA": "SMB",
    "SMC(DO-214AB)": "SMC",
    "SMC": "SMC",
    "DO-214AB": "SMC",
    "SOT-23-3L": "SOT-23",
    "SOT-23-3": "SOT-23",
    "SOT-23": "SOT-23",
    "SOT-23-5L": "SOT-23-5",
    "SOT-23-5": "SOT-23-5",
    "SOT-23-6L": "SOT-23-6",
    "SOT-23-6": "SOT-23-6",
    "SOT-223": "SOT-223",
    "SOT-223-3": "SOT-223",
    "SOT-223-3L": "SOT-223",
    "SOT-89": "SOT-89",
    "SOT-89-3": "SOT-89",
    "SOT-89-3L": "SOT-89",
    "DO-214AA(SMB)": "SMB",
    "DO-214AC(SMA)": "SMA",
    "DO-214AB(SMC)": "SMC",
    "DO-214AA": "SMB",
    "DO-214AC": "SMA",
    "DO-214AB": "SMC",
}
_PKG_ALIASES_UP = {k.upper(): v for k, v in PKG_ALIASES.items()}

_XTAL_SIZES = {
    "1.6X1.2": "1612", "2.0X1.6": "2016", "2.5X2.0": "2520", "3.2X2.5": "3225",
    "5.0X3.2": "5032", "7.0X5.0": "7050", "3.2X1.5": "3215", "2.0X1.2": "2012",
}


def _crystal_norm(p: str) -> str:
    """Normalize SMD crystal package labels to e.g. 3225-4P / 5032-2P when unambiguous."""
    u = p.upper().replace(" ", "").replace("×", "X")
    m = re.search(r"(1612|2016|2520|3215|3225|5032|7050)[-_]?(\d+)P", u)
    if m:
        return "%s-%sP" % (m.group(1), m.group(2))
    m2 = re.search(r"(1612|2016|2520|3215|3225|5032|7050)", u)
    mp = re.search(r"-(\d+)P\b", u) or re.search(r"SMD-(\d+)P", u)
    if m2 and mp:
        return "%s-%sP" % (m2.group(1), mp.group(1))
    # Dimension like 3.2x2.5mm + 4P
    md = re.search(r"(\d\.\d)X(\d\.\d)MM", u)
    if md and mp:
        key = md.group(1) + "X" + md.group(2)
        if key in _XTAL_SIZES:
            return "%s-%sP" % (_XTAL_SIZES[key], mp.group(1))
    return ""

def parse_ohm(text) -> float | None:
    if text is None:
        return None
    s = str(text).strip().replace("μ", "u").replace("µ", "u").replace("Ω", "Ω")
    s = re.sub(r"\s+", "", s)
    if "@" in s:
        s = s.split("@", 1)[0]
    s = re.split(r"[~～]", s)[0]
    raw = s.upper().replace("Ω", "R")
    em = re.fullmatch(r"(\d+(?:\.\d+)?)([RKM])(\d+)", raw)
    if em:
        return float(em.group(1) + "." + em.group(3)) * {"R": 1.0, "K": 1e3, "M": 1e6}[em.group(2)]
    m2 = re.fullmatch(r"([+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)(mΩ|mR|MR|kΩ|kr|KΩ|kR|KR|MΩ|Ω|R|r|K|k|M|m)?", s)
    if not m2:
        return None
    v = m2.group(1)
    u = m2.group(2) or ""
    mult = {
        "": "1", "Ω": "1", "R": "1", "r": "1",
        "mΩ": "1e-3", "mR": "1e-3", "m": "1e-3", "MR": "1e-3",
        "kΩ": "1e3", "kr": "1e3", "KΩ": "1e3", "kR": "1e3", "KR": "1e3", "K": "1e3", "k": "1e3",
        "MΩ": "1e6", "M": "1e6",
    }.get(u)
    return None if mult is None else float(Decimal(v) * Decimal(mult))


def parse_farad(text) -> float | None:
    if text is None:
        return None
    s = str(text).strip().replace("μ", "u").replace("µ", "u").replace(" ", "")
    m = re.search(r"(\d+(?:\.\d+)?(?:e-?\d+)?)\s*([pnumPNUmM]?)[Ff]", s)
    if not m:
        return None
    mult = {"": "1", "p": "1e-12", "P": "1e-12", "n": "1e-9", "N": "1e-9", "u": "1e-6", "U": "1e-6",
            "m": "1e-3", "M": "1e-3"}.get(m.group(2))
    if mult is None:
        return None
    return float(Decimal(m.group(1)) * Decimal(mult))
def norm_diel(s: str) -> str:
    u = str(s or "").strip().upper().replace(" ", "")
    return "C0G" if u == "NP0" else u

def pkg_display(pkg: str) -> str:
    p = str(pkg or "").strip()
    p = PKG_ALIASES.get(p) or _PKG_ALIASES_UP.get(p.upper()) or p
    xn = _crystal_norm(p)
    if xn:
        return xn
    for prefix in ("SMD,", "SMD，", "Through Hole,", "Through Hole，"):
        if p.startswith(prefix):
            p = p[len(prefix):].strip()
            break
    return p.replace("×", "x")
def imperial_size(pkg: str) -> str:
    m = re.match(r"^\s*(?:[RCL]\s*)?(01005|0201|0402|0603|0805|1206|1210|2010|2512)(?:\b|_|-|$)", str(pkg or "").upper())
    return m.group(1) if m else ""


def pkg_rank(pkg: str) -> int:
    s = imperial_size(pkg) or pkg
    return IMPERIAL_ORDER.index(s) if s in IMPERIAL_ORDER else -1


def allowed_auto_packages(minimum: str = "0402", allow_larger: bool = False) -> list:
    """v0.9 + task section 4 package rules."""
    minimum = minimum or "0402"
    if minimum in DISABLED_PACKAGES:
        minimum = "0402"
    mrank = pkg_rank(minimum)
    if mrank < 0:
        mrank = 2  # 0402
    base = [p for p in AUTO_PACKAGES if pkg_rank(p) >= mrank]
    if allow_larger:
        base += [p for p in LARGER_PACKAGES if pkg_rank(p) >= mrank]
    return base
