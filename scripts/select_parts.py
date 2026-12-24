from __future__ import annotations
import re
import rules

def parse_r_value(text) -> float | None:
    if isinstance(text, (int, float)):
        return float(text)
    s = str(text or "").strip()
    if not s:
        return None
    if re.fullmatch(r"\d+(?:\.\d+)?[kKmM]?", s):
        m = re.fullmatch(r"(\d+(?:\.\d+)?)([kKmM]?)", s)
        mult = {"": 1.0, "k": 1e3, "K": 1e3, "m": 1e-3, "M": 1e6}[m.group(2)]
        return float(m.group(1)) * mult
    return rules.parse_ohm(s)


def parse_c_value(text) -> float | None:
    if isinstance(text, (int, float)):
        return None
    s = str(text or "").strip()
    v = rules.parse_farad(s)
    if v is None and re.fullmatch(r"\d+(?:\.\d+)?[pnuPNU]", s):
        v = rules.parse_farad(s + "F")
    return v
