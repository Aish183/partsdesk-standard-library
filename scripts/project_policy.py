"""Project controls for both the editor bridge and offline normalization."""
import json
import re
from collections import defaultdict

import design_defaults
import rules

# Exact Value labels only. Never consult a stale supplier field or extrapolate another suffix.
RESISTOR_VALUES = {"0402WGF1000TCE":"100", "0402WGF5101TCE":"5.1k", "0402WGF5102TCE":"51k"}

# Minimum physical size and preferred package for unbound table entries.
PRESETS = {
    "default": ("兼容模式", "0201", "0402"),
    "standard": ("通用研发", "0402", "0402"),
    "hand": ("手工焊接", "0603", "0603"),
    "smt": ("SMT 量产", "0402", "0402"),
    "dense": ("高密度", "0201", "0201"),
}
FIELDS = {"profile", "minimum", "preferred", "reuse", "blocked", "capacitors"}


def read(path):
    if not path.exists():
        return {}
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("项目策略字段重复 " + key)
            result[key] = value
        return result
    obj = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique)
    if not isinstance(obj, dict) or set(obj) - FIELDS:
        raise ValueError("项目策略仅支持 " + ", ".join(sorted(FIELDS)))
    return obj


def configure(options, lib, minimum="0201"):
    profile = options.get("profile", "default")
    if not isinstance(profile, str) or profile not in PRESETS:
        raise ValueError("未知项目策略")
    label, floor, preferred = PRESETS[profile]
    floor = options.get("minimum", floor)
    preferred = options.get("preferred", preferred)
    if any(p not in rules.MINIMUMS for p in (minimum, floor, preferred)):
        raise ValueError("最小和优先封装须为 0201、0402、0603 或 0805")
    if "preferred" in options and rules.pkg_rank(preferred) < rules.pkg_rank(floor):
        raise ValueError("优先封装低于项目下限")
    floor = max(floor, minimum, key=rules.pkg_rank)
    preferred = max(floor, preferred, key=rules.pkg_rank)
    blocked = options.get("blocked", [])
    if not isinstance(blocked, list) or any(not isinstance(k, str) or k not in lib for k in blocked):
        raise ValueError("blocked 必须是已知自用料号列表")
    if "capacitors" in options:
        design_defaults.check_caps(options["capacitors"], lib)
        if set(blocked).intersection(options["capacitors"]):
            raise ValueError("项目电容默认值中存在禁用料号")
    reuse = options.get("reuse", True)
    if type(reuse) is not bool:
        raise ValueError("reuse 必须为布尔值")
    return dict(options, profile=profile, minimum=floor, preferred=preferred,
                reuse=reuse, blocked=sorted(set(blocked)))


def physical_size(fp):
    # Avoid matching a dimension or a substring of a component model number.
    m = re.fullmatch(r"(?:[A-Z]{2,4}_)?(?:R|C|L|D|LED|FB)?(01005|0201|0402|0603|0805)(?:[-_].*)?",
                     fp.strip().upper())
    return m[1] if m else ""


def check_size(fp, floor):
    size = physical_size(fp)
    if size and rules.pkg_rank(size) < rules.pkg_rank(floor):
        raise ValueError(f"实际封装 {size} 低于项目下限 {floor}")


def conflict(row):
    return any(key in row["待核原因"] for key in ("项目下限", "项目最小", "项目禁用", "01005 不在支持"))


def summary(policy, audit):
    count = sum(conflict(a) for a in audit)
    reused = sum("复用项目" in a["说明"] for a in audit if a["ERP_ID"])
    return (f'{PRESETS[policy["profile"]][0]} · 最小 {policy["minimum"]} · 优先 {policy["preferred"]}'
            f' · 禁用 {len(policy["blocked"])} 个料号 · 冲突 {count} 行 · 复用 {reused} 行')


def report(folder, policy, audit, lib, write):
    (folder / "生效策略.json").write_text(json.dumps(policy, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
    write(folder / "策略冲突.csv", [r for r in audit if conflict(r)], list(audit[0]))
    groups = defaultdict(list)
    for row in audit:
        if row["处理"] == "待核" and not conflict(row):
            key = tuple(row[f] for f in ("当前值","原封装","装配","待核原因","可选规格"))
            groups[key].append(row["位号"])
    used = {r["ERP_ID"] for r in audit if r["装配"]=="FIT" and r["ERP_ID"]}
    pool = [m for k,m in lib.items() if k not in policy["blocked"] and
            (not physical_size(m["封装尺寸"]) or rules.pkg_rank(physical_size(m["封装尺寸"])) >= rules.pkg_rank(policy["minimum"]))]
    result = []
    for (value, fp, state, reason, choices), refs in groups.items():
        candidates = []
        if choices:
            specs = set(choices.split(" | "))
            candidates = [m for m in pool if m["规格型号"] in specs]
        elif reason in ("需明确设计型号或补库", "型号或封装不唯一或不匹配"):
            token = re.sub(r"[-_ ]", "", value.upper())
            if len(token) >= 5 and re.search("[A-Z]",token) and re.search("[0-9]",token):
                candidates = [m for m in pool if re.sub(r"[-_ ]","",m["Value"].upper()).startswith(token)]
        candidates.sort(key=lambda m: (m["ERP_ID"] not in used, m["ERP_ID"]))
        hints = ["已用 " + m["ERP_ID"] if m["ERP_ID"] in used else m["ERP_ID"] for m in candidates[:5]]
        result.append([len(refs),", ".join(refs),value,fp,state,reason," | ".join(hints),choices])
    result.sort(key=lambda row: -row[0])
    write(folder / "待核检索.csv", [dict(zip(REVIEW, row)) for row in result], REVIEW)


REVIEW = ["源行数","位号","当前值","原封装","装配","待核原因","检索线索（仅供核对）","可选规格"]
