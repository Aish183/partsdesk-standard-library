"""Normalize the drawing's current design intent, independently of procurement."""
from __future__ import annotations

import argparse
import csv
import json
import hashlib
import math
import re
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

import bom
from catalog_io import catalog
import project_policy as policy
import design_defaults
import design_special
import rules
import select_parts
from design_project import Project

ROOT = Path(__file__).resolve().parents[1]
PASSIVES = {"R", "RZ", "RP", "RS", "C"}
OTHER_PARAMS = {"CE", "CETH", "CT", "CPOLY", "FB", "L", "LM", "LP", "XTAL", "OSC", "LED"}
FIELDS = {"tol_pct": "精度", "volt_v": "耐压", "diel": "介质"}
VAL_KEYS = ("Value", "值", "标称值", "参数", "Comment", "原值", "Name")



def row_from(props, line):
    raw = {k: str(v if v is not None else "").strip() for k, v in props.items()}
    r = {"_raw": raw, "_line": line}
    for k, v in raw.items():
        alias = bom.ALIAS_MAP.get(bom._norm_header(k))
        if alias and v and alias not in r:
            r[alias] = v
    for field, attr in (("sku", "ERP_ID"), ("spec", "规格型号"), ("ref", "Designator")):
        if attr in raw:
            r[field] = raw[attr]
    return r


def read_input(path):
    if path.suffix.lower() == ".epro2":
        project = Project(path)
        return [dict(row_from(p, i), _id=k)
                for i, (k, p) in enumerate(project.parts.items(), 1)], project
    if path.suffix.lower() == ".json":
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        obj = data.get("value", data)
        components = obj.get("components") or obj.get("n", {}).get("components", {})
        return [row_from(c["props"], i) for i, c in enumerate(components.values(), 1)
                if "Designator" in c.get("props", {})], None
    if path.suffix.lower() not in {".xlsx", ".csv", ".tsv"}:
        raise ValueError("支持 .epro2、网表 .json、.csv、.tsv 和 .xlsx")
    if path.suffix.lower() == ".xlsx":
        import openpyxl
        book = openpyxl.load_workbook(path, read_only=True, keep_links=False)
        try:
            sheet = book.worksheets[0]
            if (sheet.max_row or 0) > 10001 or (sheet.max_column or 0) > 80:
                raise ValueError("首张表超过 10001 行或 80 列，请先另存为 CSV")
        finally:
            book.close()
    rows, _ = bom.parse_bom_bytes(path.read_bytes(), design_mode=True)
    return rows, None


def current(r):
    raw = {k.casefold(): v for k, v in r["_raw"].items()}
    # An explicitly cleared Value must never be filled from an obsolete Name/spec.
    for key in VAL_KEYS:
        if key.casefold() in raw:
            return raw[key.casefold()]
    return r.get("value", "") or raw.get("规格", "")


def package_size(text):
    s = text.strip().upper()
    tagged = re.fullmatch(r"[A-Z]{2,4}_([RC](?:0201|0402|0603|0805|1206))_NS", s)
    if tagged:
        s = tagged[1]
    if s in {"RES-TH_BD2.7-L6.2-P10.20-D0.4","D2.7X6.2-P10.2"}:
        return "D2.7x6.2-P10.2"
    return rules.imperial_size(s)


def model_key(text):
    return re.sub(r"[\s_-]", "", text.upper())


def resolve(r, value, package, lib, minimum, notes):
    refs = bom.split_refs(r.get("ref"))
    kinds = {re.match(r"[A-Za-z]*", x)[0].upper() for x in refs}
    # Namespaced references on large boards, e.g. YR92,MR113 or YC13,BYC4.
    # A bare suffix alone cannot establish the type of a component.
    if kinds and all(k.endswith("R") for k in kinds) and ("Ω" in value or r["_raw"].get("分组") == "R") and package_size(package):
        kinds = {"R"}
    if kinds and all(k.endswith("C") for k in kinds) and re.search(r"[pnuµμ]F",value,re.I) and package_size(package):
        kinds = {"C"}
    if kinds and all(k.endswith("FB") for k in kinds):
        kinds = {"FB"}
    if len(kinds) != 1:
        if package and not kinds.intersection({"R","C"}) and package.startswith(("KEY-","SW-","CONN-","HDR-")):
            kinds={"MIXED"}
        else:
            raise ValueError("位号类别不一致")
    kind = next(iter(kinds))
    if re.search(r"(?<![0-9])01005(?![0-9])",package):
        raise ValueError("01005 不在支持范围")
    if re.search(r"(?<![0-9])0201(?![0-9])", package):
        if minimum != "0201":
            raise ValueError(f"实际封装 0201 低于项目下限 {minimum}")
        if kind in ("R", "C") and not re.fullmatch(
                r"(?:[RC]?0201(?:_[1-9][0-9]?)?|[RC]0201_L0\.6-W0\.3(?:-[A-Z0-9.]+)*|[A-Z]{2,4}_[RC]0201_NS)", package.upper()):
            raise ValueError("0201 封装需核对焊盘")
        mark = re.search(r"(?:^|_)([RC])0201", package.upper())
        if mark and kind in ("R", "C") and mark[1] != kind:
            raise ValueError("0201 封装与器件类型冲突，需核对焊盘")
    if kind == "C":
        polar = design_special.resolve(r, kind, value, package, lib, minimum, notes)
        if polar:
            return polar
    if kind not in ("R", "C"):
        led_size = re.match(r"(?:LED|D|FB|L)(0201|0402|0603|0805)(?:[-_]|$)", package, re.I)
        if led_size and rules.pkg_rank(led_size[1]) < rules.pkg_rank(minimum):
            raise ValueError("实际封装低于项目最小封装")
        special = design_special.resolve(r, kind, value, package, lib, minimum, notes)
        if special:
            return special
        matches = [m for m in lib.values() if (m["品种简称"] not in PASSIVES | OTHER_PARAMS
                   or m.get("design_mode") == "MODEL")
                   and m["Value"].casefold() == value.casefold()]
        if not matches:
            raise ValueError("需明确设计型号或补库")
        if package:
            canonical = design_defaults.MODEL_ALIASES.get((value,package),design_defaults.ALIASES.get(package, package))
            if all(m["品种简称"]=="FB" for m in matches):
                canonical = design_special.size(package,"FB")
                if package.upper() == "R0201" and kind in ("B", "FB", "L"):
                    canonical = "0201"
                    notes.append("按磁珠完整型号及 0201 尺寸关联，请核对焊盘")
                if any(r["_raw"].get(k) for k in ("测试频率","额定电流","阻抗","直流电阻","DCR")):
                    raise ValueError("磁珠型号与额外电气要求需核对")
            if canonical != package:
                notes.append("已核对的封装别名 " + canonical)
            matches = [m for m in matches if model_key(canonical) in
                       (model_key(m["封装尺寸"]), model_key(m["封装原文参考"]))]
        if len(matches) != 1:
            raise ValueError("型号或封装不唯一或不匹配")
        if matches[0]["品种简称"]=="FB":
            if rules.pkg_rank(matches[0]["封装尺寸"]) < rules.pkg_rank(minimum):
                raise ValueError("实际封装低于项目最小尺寸")
            notes.append("按完整磁珠型号关联，未推断电流")
        if not package:
            notes.append("按型号补标准封装")
        if matches[0]["封装尺寸"] == "0201" and not package:
            raise ValueError("0201 需明确封装，不自动选用")
        return matches[0]

    is_r = kind == "R"
    raw = r["_raw"]
    old = lib.get(r.get("sku"))
    if is_r and old and old["品种简称"] == "RP" and (r.get("spec") != old["规格型号"] or package_size(package) != old["封装尺寸"]) and (
            "%" not in value and not any(raw.get(k) for k in ("精度","公差","Tolerance"))):
        raise ValueError("原精密电阻需明确精度")
    if old and old["品种简称"] in ({"RS"} if is_r else {"CE", "CETH", "CT", "CPOLY"}):
        raise ValueError("特殊电阻或有极性电容需单独核对")
    if raw.get("功率") or raw.get("温漂") or raw.get("Power"):
        raise ValueError("有专项功率或温漂要求")
    tokens = re.split(r"[\s,，;/；]+", re.sub(r"^" + kind + r"\s+", "", value, flags=re.I))
    if not is_r and len(tokens)>1 and re.fullmatch(r"\d+(?:\.\d+)?[vV]",tokens[0]):
        tokens.append(tokens.pop(0))
    main = tokens.pop(0).replace("μ", "u").replace("µ", "u")
    if is_r and main.upper() in policy.RESISTOR_VALUES:
        if not re.fullmatch(r"R?0402(?:_[1-9][0-9]?)?", package.upper()):
            raise ValueError("阻值型号与实际封装需核对")
        main = policy.RESISTOR_VALUES[main.upper()]
        tokens.append("1%")
        notes.append("按当前 Value 的完整电阻型号和封装匹配")
    if is_r:
        if not re.fullmatch(r"\d+(?:\.\d+)?(?:[kKMm]?[ΩΩRr]?|[RrKkM]\d+)", main) or re.search(r"MR$", main):
            raise ValueError("请核对阻值及单位")
        number = select_parts.parse_r_value(main)
    else:
        number = (select_parts.parse_c_value(main) if
                  re.fullmatch(r"\d+(?:\.\d+)?[pPnNuU](?:[Ff])?", main) else None)
    if is_r and number is not None and 0 < number < 1:
        raise ValueError("低阻值需核对功率、温漂和采样用途")
    if number is None:
        raise ValueError("请核对标称值及单位")
    name = raw.get("Name", "")
    if name and name != value and not name.startswith("="):
        display = select_parts.parse_r_value(name) if is_r else select_parts.parse_c_value(name)
        if display is not None and not math.isclose(display, number, rel_tol=1e-8):
            notes.append("显示名与 Value 不同，按 Value 处理，请同步显示名")
    if not is_r and re.match(r"^R *[0-9]",package,re.I):
        notes.append("电容使用 R 前缀封装，需核对实际焊盘")
    sizes, params = set(), {}
    if package:
        tagged = re.fullmatch(r"[A-Z]{2,4}_([RC])(?:0201|0402|0603|0805|1206)_NS", package.upper())
        if tagged:
            if tagged[1] != kind:
                raise ValueError("封装标识与器件类别冲突")
            notes.append("按带前缀的阻容封装尺寸关联，未校验焊盘")
        size = package_size(package)
        if not size:
            raise ValueError("无法确认现有封装")
        sizes.add(size)

    def put(key, v):
        if key in params and v != params[key]:
            raise ValueError(FIELDS[key] + "存在冲突")
        params[key] = v

    min_volts = 0.0
    if not is_r:
        for name in ("detail","Detail","设计要求","补充要求","备注"):
            detail = str(raw.get(name,"")).strip()
            if not detail:
                continue
            if re.search("固态|电解|钽电容|超级电容|安规",detail):
                raise ValueError("特殊电容类型需核对")
            if re.search(r"耐压|额定电压|[0-9]\s*[vV]\b|[0-9]\s*[vV]及",detail):
                match = re.fullmatch(r"(?:[0-9.]+[pnumµμ]F?\s*-?\s*)?(?:耐压|额定电压)?\s*(≥|>=|不低于)?\s*(\d+(?:\.\d+)?)\s*V\s*(及以上|以上)?",detail,re.I)
                if not match:
                    raise ValueError("补充耐压要求需核对")
                if match[1] or match[3]:
                    min_volts = max(min_volts, float(match[2]))
                else:
                    put("volt_v",float(match[2]))
        if min_volts:
            notes.append(f"设计最低耐压 {min_volts:g}V")
    for token in tokens:
        if not token or token in ("Ω", "Ω") and is_r:
            continue
        if re.fullmatch(r"±?\d+(?:\.\d+)?%", token):
            put("tol_pct", float(token.strip("±%")))
        elif not is_r and re.fullmatch(r"\d+(?:\.\d+)?[Vv]", token):
            put("volt_v", float(token[:-1]))
        elif not is_r and token.upper() in bom.DIELECTRICS:
            put("diel", rules.norm_diel(token))
        elif re.fullmatch(r"[RC]?\d{4,5}", token, re.I) and package_size(token):
            sizes.add(package_size(token))
        else:
            raise ValueError("请核对附加参数 " + token)
    for key, names in (("tol_pct", ("精度", "公差", "Tolerance")),
                       ("volt_v", ("耐压", "额定电压", "Voltage Rating")),
                       ("diel", ("介质", "温度系数", "Dielectric", "Temperature Coefficient"))):
        if is_r and key != "tol_pct":
            continue
        for name in names:
            if not raw.get(name):
                continue
            s = raw[name].upper().replace(" ", "")
            if key == "diel" and s in bom.DIELECTRICS:
                put(key, rules.norm_diel(s))
            elif key == "tol_pct" and re.fullmatch(r"±?\d+(?:\.\d+)?%", s):
                put(key, float(s.strip("±%")))
            elif key=="volt_v" and re.fullmatch(r"(?:≥|>=|不低于)\d+(?:\.\d+)?V?|\d+(?:\.\d+)?V及?以上",s):
                min_volts = max(min_volts, float(re.search(r"\d+(?:\.\d+)?",s)[0]))
                notes.append(f"设计最低耐压 {min_volts:g}V")
            elif key == "volt_v" and re.fullmatch(r"\d+(?:\.\d+)?V?", s):
                put(key, float(s.rstrip("V")))
            else:
                raise ValueError("请核对" + name)
    if len(sizes) > 1:
        raise ValueError("标注与实际封装冲突")
    size = next(iter(sizes), "")
    if size == "D2.7x6.2-P10.2":
        if not is_r:
            raise ValueError("轴向电阻封装不能用于电容")
        notes.append("按直插本体尺寸及脚距匹配，未推断功率")
    elif size and rules.pkg_rank(size) < rules.pkg_rank(minimum):
        raise ValueError(f"实际封装 {size} 低于项目下限 {minimum}")
    if not package and r.get("_id"):
        raise ValueError("工程未指定有效封装，需先核实焊盘")
    # Carry over only independent constraints in a verified previous internal spec.
    expected = ["tol_pct"] if is_r else list(FIELDS)
    if old and old["品种简称"] in ({"R","RP"} if is_r else {"C"}) and (
            r.get("spec") == old["规格型号"] and size == old["封装尺寸"]):
        for field in expected:
            if field not in params and not (is_r and number == 0):
                put(field, old["params"][field])
                notes.append("沿用原自用规格" + FIELDS[field])
    if is_r and number and "tol_pct" not in params:
        params["tol_pct"] = 1.0
        notes.append("普通电阻默认 ±1%")
    if is_r and not number:
        params.pop("tol_pct", None)
    kinds = ({"RZ"} if not number else {"R", "RP"}) if is_r else {"C"}
    key = "ohm" if is_r else "cap_f"
    packages = [size] if size else rules.allowed_auto_packages(minimum)
    if not size and r["_policy"]["preferred"] == "0201":
        packages = ["0201", *packages]
    choices = [m for m in lib.values() if m["品种简称"] in kinds and m["封装尺寸"] in packages
               and math.isclose(m["params"].get(key, 0), number, rel_tol=1e-8)
               and (is_r or m["params"]["volt_v"] >= min_volts)
               and all(m["params"].get(k) == v for k, v in params.items())]
    allowed = [m for m in choices if m["ERP_ID"] not in r["_policy"]["blocked"]]
    excluded = [m for m in choices if m["ERP_ID"] in r["_policy"]["blocked"]]
    if choices and not allowed:
        raise ValueError("项目禁用料号 " + ", ".join(m["ERP_ID"] for m in choices))
    choices = allowed
    if min_volts and not choices:
        raise ValueError(f"无满足最低耐压 {min_volts:g}V 的自用规格")
    r["_choices"] = " | ".join(m["规格型号"] for m in choices)
    if r.get("_confirmed"):
        selected = [m for m in choices if m["规格型号"] == r["_confirmed"]]
        if len(selected) != 1:
            raise ValueError("确认规格与图纸或库不符")
        notes.append("使用本次确认的设计规格")
        return selected[0]
    # Reuse only a unique, validated FIT part. Never infer a voltage from a different net.
    reused = [m for m in choices if m["ERP_ID"] in r["_used"]]
    if len(reused) == 1 and r["_fit"] and not r.get("sku") and (
            is_r or len(params) == 3):
        sku = reused[0]["ERP_ID"]
        if not package and len(r["_used"][sku]) == 1:
            r["_reuse_fp"] = next(iter(r["_used"][sku]))
        notes.append("复用项目已用规格 " + sku)
        return reused[0]
    if not is_r and len(params) < 3:
        defaults = set(r.get("_caps", design_defaults.DEFAULT_CAPS))
        if size and any(m["ERP_ID"] in defaults and m["ERP_ID"] in r["_policy"]["blocked"]
                        for m in excluded):
            raise ValueError("项目禁用默认电容料号，需指定替代规格")
        default = design_defaults.capacitor(r, choices, size, notes)
        if default and default in reused and r["_fit"] and not r.get("sku"):
            notes.append("复用项目已用规格 " + default["ERP_ID"])
        if default:
            return default
        raise ValueError("需补" + "、".join(FIELDS[k] for k in expected if k not in params))
    if not choices:
        raise ValueError("当前设计参数无对应自用料号")
    if not size:
        preferred = r["_policy"]["preferred"]
        size = min((m["封装尺寸"] for m in choices), key=lambda p: (p != preferred, rules.pkg_rank(p)))
        notes.append("按项目默认封装 " + size)
        choices = [m for m in choices if m["封装尺寸"] == size]
    if len(choices) != 1:
        raise ValueError("多条自用料号符合，需确认")
    return choices[0]


def board_feature(row, value, fp):
    # Only identify bare board features. Never classify a screw or a probe connector by its reference alone.
    if row.get("sku") or row.get("mount") or row.get("dnp"):
        return ""
    if fp.upper() in {"TEST-POINT-0.5MM","TESTPOINT_2MM"} and (
            value.casefold()=="test-point" or all(re.fullmatch(r"TP\d+", x, re.I)
                                                 for x in bom.split_refs(row.get("ref")))):
        return "裸测试焊盘"
    if fp.upper()=="JLC-QRCODE-6X6" and value=="嘉立创二维码6x6":
        return "板面二维码"
    return ""


SMT = "0201 需 SMT 贴装"


def smt_summary(audit):
    fit = [ref for row in audit if row["装配"] == "FIT" and row["工艺提示"]
           for ref in bom.split_refs(row["位号"])]
    if not fit:
        return ""
    return f"{SMT}，含待核共 {len(fit)} 个位号（{', '.join(fit[:8])}{'…' if len(fit)>8 else ''}）"


def normalize(rows, lib, minimum="0201", options=None):
    config = policy.configure(options or {}, lib, minimum)
    prepared = [dict(r, _policy=config, _used=set()) for r in rows]
    for r in prepared:
        if "capacitors" in config:
            r["_caps"] = config["capacitors"]
    first = _pass(prepared, lib, config["minimum"])
    if not config["reuse"]:
        return first
    used = defaultdict(set)
    for a in first[1]:
        sku = a["ERP_ID"]
        if (a["装配"] == "FIT" and a["处理"] == "一致" and a["原封装"]
                and sku and lib[sku]["品种简称"] in {"R","RZ","C"}):
            used[sku].add(a["原封装"])
    if not used:
        return first
    for r in prepared:
        r["_used"] = used
    return _pass(prepared, lib, config["minimum"])


def _pass(rows, lib, minimum):
    if not rows:
        raise ValueError("未找到器件，未输出空 BOM")
    if minimum not in rules.MINIMUMS:
        raise ValueError("最小封装支持 0201、0402、0603、0805")
    seen = Counter(ref.upper() for r in rows for ref in bom.split_refs(r.get("ref")))
    audit, groups, changes = [], defaultdict(list), {}
    for r in rows:
        raw = r["_raw"]
        r.pop("_choices", None)
        value = current(r)
        package = raw.get("FootprintName") or r.get("package") or raw.get("PackageRef", "")
        refs = bom.split_refs(r.get("ref"))
        qty = r.get("qty", "") or str(len(refs))
        assembly = dict(r, value=value, spec="")
        if "Add into BOM" in raw and not any(k in raw for k in ("装配","Mount","是否贴装","贴装")):
            if raw["Add into BOM"].upper() in bom.MOUNT_FIT:
                assembly.pop("mount", None)  # BOM inclusion does not override DNP.
        state, clean, msg = bom.parse_assembly(assembly)
        notes, error, m = [], "", None
        feature = board_feature(r,clean,package) if state=="FIT" and refs else ""
        try:
            if "Add into BOM" in raw and raw["Add into BOM"].upper() in bom._NO:
                state = "REVIEW"
                raise ValueError("图纸已排除 BOM，单独核对")
            switch_names = package.startswith(("SW-","KEY-")) and all(
                ref.upper() in {"BOOT","RESET","RST","MODE","USER"} for ref in refs)
            if not refs or not switch_names and any(not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*\d+[A-Za-z]*", ref) for ref in refs):
                raise ValueError("位号缺失或需展开")
            if any(seen[ref.upper()] != 1 for ref in refs):
                raise ValueError("位号重复")
            if not bom.QTY_INT_RE.fullmatch(qty) or int(qty.split(".")[0]) != len(refs):
                raise ValueError("数量与位号不符")
            if state == "REVIEW":
                raise ValueError(msg.split("，")[0])
            r["_fit"] = state == "FIT"
            policy.check_size(package, minimum)
            if not clean or clean == "NC":
                raise ValueError("缺少当前设计值")
            candidate = resolve(r, clean, package, lib, minimum, notes)
            policy.check_size(candidate["封装尺寸"], minimum)
            if candidate["ERP_ID"] in r["_policy"]["blocked"]:
                raise ValueError("项目禁用料号 " + candidate["ERP_ID"])
            if r.get("_confirmed") and r["_confirmed"] != candidate["规格型号"]:
                raise ValueError("确认规格与当前参数或封装不一致")
            m = candidate
        except ValueError as e:
            error = str(e)
        sku = m["ERP_ID"] if m else ""
        spec = m["规格型号"] if m else ""
        status = "待核"
        if feature and not r.get("_confirmed") and not m and bom.QTY_INT_RE.fullmatch(qty) and int(qty.split(".")[0])==len(refs) and all(seen[ref.upper()]==1 for ref in refs):
            state,status,error = "PCB","板面特征",""
            notes.append(feature)
        if m:
            status = ("新增" if not r.get("sku") else "换号" if r["sku"] != sku else
                      "更新规格" if r.get("spec") != spec else "一致")
            fp = package or r.get("_reuse_fp") or m["封装尺寸"]
            groups[sku, state, fp].extend(refs)
            if "_id" in r:
                changes[r["_id"]] = {"ERP_ID": sku, "规格型号": spec}
        small = (m and m["封装尺寸"] == "0201") or re.search(r"(?<![0-9])0201(?![0-9])", package)
        hint = SMT if small and state != "DNP" else ""
        if hint:
            notes.append(hint)
        audit.append({"工艺提示": hint, "页": raw.get("页", ""), "源行": r["_line"], "位号": r.get("ref", ""),
                      "当前值": value, "原封装": package, "原数量": qty, "装配": state,
                      "处理": status, "原自用料号": r.get("sku", ""), "原规格": r.get("spec", ""),
                      "ERP_ID": sku, "规格型号": spec, "待核原因": error, "说明": "，".join(notes),
                      "可选规格": r.get("_choices", "") if error else "",
                      "原品牌": r.get("brand", ""), "原制造商型号": r.get("mpn", ""),
                      "原立创号": r.get("lcsc", "")})
    def sort_key(group):
        sku, state, fp = group
        m = lib[sku]
        return (m["BOM分组"], m["封装尺寸"], m["BOM数值排序"], sku, state != "FIT", fp)
    result = []
    for sku, state, fp in sorted(groups, key=sort_key):
        m = lib[sku]
        refs = sorted(groups[sku, state, fp], key=lambda ref: re.sub(r"\d+", lambda n: n[0].zfill(10), ref))
        result.append({"分组": m["BOM分组"], "品名": m["品名"], "ERP_ID": sku, "位号": ",".join(refs),
                       "Value": m["Value"], "规格型号": m["规格型号"], "封装": fp, "标准尺寸": m["封装尺寸"],
                       "装配": state, "设计数量": len(refs), "实装数量": len(refs) if state == "FIT" else 0,
                       "工艺提示": SMT if m["封装尺寸"] == "0201" and state == "FIT" else ""})
    return result, audit, changes


def write_table(file, rows, columns):
    with file.open("x", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


CONFIRM_FIELDS = ["确认规格", "位号", "当前值", "原封装", "装配", "待核原因", "可选规格", "来源校验"]


def confirmation_sheet(pending, digest):
    grouped = defaultdict(list)
    for a in pending:
        key = tuple(a[k] for k in CONFIRM_FIELDS[2:-1])
        grouped[key].append(a["位号"])
    return [dict(zip(CONFIRM_FIELDS, ("", ", ".join(refs), *key, digest)))
            for key, refs in grouped.items()]


def apply_confirmations(file, rows, digest):
    selected = {}
    with file.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        if not set(CONFIRM_FIELDS) <= set(reader.fieldnames or []):
            raise ValueError("请选择本次生成的分组确认表")
        for a in reader:
            choice = a["确认规格"].strip()
            if not choice:
                continue
            if a["来源校验"] != digest:
                raise ValueError("源图或项目物料策略已变化，请用最新确认表")
            for ref in bom.split_refs(a["位号"]):
                if ref in selected:
                    raise ValueError("确认位号重复 " + ref)
                selected[ref] = choice
    for r in rows:
        refs = bom.split_refs(r.get("ref"))
        values = {selected.pop(ref, "") for ref in refs}
        if len(values) > 1:
            raise ValueError("同一 BOM 行需统一确认或先拆分位号")
        if values:
            r["_confirmed"] = values.pop()
    if selected:
        raise ValueError("存在图纸中没有的确认位号")


def run(path, dest, minimum="0201", copy=False, confirm=None, defaults="auto"):
    rows, project = read_input(path)
    lib = catalog()
    settings = policy.read(path.with_suffix(".defaults.json"))
    if defaults == "off":
        settings["capacitors"] = []
        for r in rows:
            r["_mt16h"] = False
    config = policy.configure(settings, lib, minimum)
    minimum = config["minimum"]
    digest = hashlib.sha256(path.read_bytes() + json.dumps({k:v for k,v in config.items() if k != "capacitors"},sort_keys=True).encode()).hexdigest()
    design_defaults.check_caps(design_defaults.DEFAULT_CAPS, lib)
    if defaults not in ("auto", "off"):
        raise ValueError("未知的设计参数模板")
    if confirm:
        apply_confirmations(confirm, rows, digest)
    result, audit, changes = normalize(rows, lib, minimum, config)
    pending = [a for a in audit if a["处理"] == "待核"]
    features = [a for a in audit if a["装配"]=="PCB"]
    dest.mkdir(parents=True, exist_ok=False)
    policy.report(dest, config, audit, lib, write_table)
    if features:
        write_table(dest / "板面特征.csv", features, list(audit[0]))
    name = "设计BOM_部分已确认.csv" if pending else "设计BOM.csv"
    write_table(dest / name, result, ["分组","品名","ERP_ID","位号","Value","规格型号","封装",
                                      "标准尺寸","装配","设计数量","实装数量","工艺提示"])
    write_table(dest / "变更对照.csv", audit, list(audit[0]))
    write_table(dest / "待核清单.csv", pending, list(audit[0]))
    grouped = confirmation_sheet(pending, digest)
    write_table(dest / "分组确认.csv", grouped, CONFIRM_FIELDS)
    summary = (f"{path.name} 共 {len(rows)} 行，已规范 {len(rows)-len(pending)-len(features)} 行，板面特征 {len(features)} 行，待核 {len(pending)} 行，合并为 {len(grouped)} 组。\n"
               f"最小封装 {minimum}。设计 BOM 共 {len(result)} 组，已确认实装 {sum(g['实装数量'] for g in result)} 件。\n"
               "设计 BOM 仅含已确认行。待核项可填写分组确认表，或补齐原图后重跑。DNP 不计入实装。\n")
    summary += policy.summary(config, audit) + "\n"
    if smt_summary(audit):
        summary += smt_summary(audit) + "\n"
    if config.get("capacitors", True):
        count = sum("容值与封装默认规格" in a["说明"] for a in audit)
        summary += f"电容默认规则补齐 {count} 行电容。以变更对照为准，仍需按实际电路检查裕量。\n"
    if copy and project and changes:
        target = dest / (path.stem + "_属性副本.epro2")
        project.save_copy(target, changes)
        summary += "副本只写已确认位号的 ERP_ID 和规格型号。待核位号原样保留。品牌、立创号及原显示名未改。\n"
    (dest / "结果说明.txt").write_text(summary, encoding="utf-8")
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--min-package", choices=rules.MINIMUMS, default="0201")
    parser.add_argument("--copy", action="store_true", help="另存 epro2 属性副本")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--confirm", type=Path, help="已填写的分组确认.csv")
    parser.add_argument("--defaults", choices=["auto", "off"], default="auto")
    args = parser.parse_args()
    dest = args.out or ROOT / "exports" / "图纸规范化" / (args.source.stem + datetime.now().strftime("_%Y%m%d_%H%M%S_%f"))
    print(run(args.source, dest, args.min_package, args.copy, args.confirm, args.defaults))
    print(dest.resolve())
