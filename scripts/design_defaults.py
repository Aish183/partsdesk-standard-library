"""Scoped drawing defaults. No supplier queries."""
import json
from pathlib import Path

import rules

DEFAULT_CAPS = json.loads((Path(__file__).resolve().parents[1] / "rules/design_defaults.json").read_text(encoding="utf-8"))["capacitors"]


def check_caps(ids, lib):
    if not isinstance(ids, list):
        raise ValueError("capacitors 需填写自用料号列表")
    seen = set()
    for sku in ids:
        if not isinstance(sku, str) or sku not in lib or lib[sku]["品种简称"] != "C":
            raise ValueError(f"无效的电容默认料号 {sku}")
        m = lib[sku]
        key = (m["封装尺寸"],m["params"]["cap_f"])
        if key in seen:
            raise ValueError("同一容值和封装只能指定一个默认值")
        seen.add(key)


# Use only known package names. Never strip arbitrary suffixes like EP, width or pin count.
ALIASES = {
    "SOT-23-5_L2.9-W1.6-H1.1-LS2.8-P0.95": "SOT-23-5",
    "SOP-16_L10.3-W7.5-H2.1-LS10.0-P1.27": "SOP-16",
    "SOP-8_L4.9-W3.9-P1.27-LS6.0-BL-1": "SOP-8",
    "SOP-4_L4.4-W3.9-P2.54-LS7.0-TL": "SOP-4",
    "SW-SMD_L3.9-W2.9-H2.0-LS4.8": "4x3mm",
    "SOT-23-3P_L2.9-W1.3-H1.0-LS2.4-P0.95": "SOT-23-3P",
}


MODEL_ALIASES = {(v,p):target for v,p,target in json.loads(
    (Path(__file__).resolve().parents[1]/"rules/common_parts.json").read_text(encoding="utf-8"))["aliases"]}


def capacitor(row, choices, size, notes):
    if not size:
        return None
    matched = [m for m in choices if m["ERP_ID"] in row.get("_caps", DEFAULT_CAPS)]
    if len(matched) == 1:
        notes.append(("项目" if "_caps" in row else "通用") + " 容值与封装默认规格，未验证电路降额")
        return matched[0]
    return None
