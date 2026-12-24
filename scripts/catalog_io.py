"""Read versioned JSON Lines and export disposable CSV and SQLite views."""
import argparse
import csv
import json
import math
import re
import sqlite3
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEXT = "ERP_ID 品种简称 品名 Value 规格型号 封装尺寸 封装原文参考 BOM分组".split()
FIELDS = TEXT + ["BOM数值排序", "params", "design_mode"]
NUMERIC = set(("ind_h isat_a temp_c imp_ohm irms_a ohm current_a cl_pf volt_v cap_f "
               "tcr_req_ppm tcr_ppm tol_pct power_w freq_hz ppm").split())
STRING = {"direction", "mount_zh", "color_en", "diel"}


def unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("重复字段 " + key)
        result[key] = value
    return result


def number(v):
    return type(v) in (int, float) and math.isfinite(v)


def validate(row, group):
    if not isinstance(row, dict) or set(row) - set(FIELDS):
        raise ValueError("记录类型或字段不符合规范")
    for field in TEXT:
        value = row.get(field)
        if not isinstance(value, str) or not value.strip() or value != value.strip():
            raise ValueError("缺失或无效字段 " + field)
        if value[0] in "=+@-" or not value.isprintable():
            raise ValueError("非法文本 " + field)
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9_./-]{0,79}", row["ERP_ID"]):
        raise ValueError("非法 ERP_ID")
    if row["BOM分组"].split(".")[0] != group:
        raise ValueError("BOM分组与文件名不一致")
    if not number(row.get("BOM数值排序")):
        raise ValueError("无效排序值")
    if row.get("design_mode") not in (None, "R", "RZ", "C", "MODEL", "XTAL"):
        raise ValueError("未知匹配模式")
    params = row.get("params")
    if not isinstance(params, dict):
        raise ValueError("params 必须是对象")
    for key, value in params.items():
        if key in NUMERIC and number(value):
            continue
        if key in STRING and isinstance(value, str) and value.strip():
            continue
        raise ValueError("参数无效 " + key)
    if row["品种简称"] == "C" and not {"cap_f", "volt_v", "tol_pct", "diel"} <= params.keys():
        raise ValueError("电容缺少容量、耐压、精度或介质")
    if row["品种简称"] == "R" and not {"ohm", "tol_pct"} <= params.keys():
        raise ValueError("电阻缺少阻值或精度")


def catalog(directory=ROOT / "catalog"):
    lib, seen = {}, set()
    for path in sorted(directory.glob("*.jsonl")):
        previous = ""
        for line, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            try:
                row = json.loads(raw, object_pairs_hook=unique)
                validate(row, path.stem)
                sku = row["ERP_ID"]
                key = (row["品种简称"], row["规格型号"])
                if sku in lib or key in seen:
                    raise ValueError("料号或同类规格重复 " + sku)
                if sku <= previous:
                    raise ValueError("请按 ERP_ID 字符顺序排列")
                previous = sku
                lib[sku] = row
                seen.add(key)
            except ValueError as exc:
                raise ValueError(f"{path.name} 第 {line} 行 {exc}") from exc
    if not lib:
        raise ValueError("空物料库")
    return lib


def export(lib, folder):
    folder.mkdir(parents=True, exist_ok=False)
    rows = []
    for m in sorted(lib.values(), key=lambda m: (m["BOM分组"], m["封装尺寸"], m["BOM数值排序"], m["ERP_ID"])):
        row = dict(m, params=json.dumps(m["params"], ensure_ascii=False, sort_keys=True))
        rows.append(tuple(row.get(k, "") for k in FIELDS))
    with (folder / "parts.csv").open("x", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(FIELDS)
        writer.writerows(rows)
    with closing(sqlite3.connect(folder / "parts.sqlite3")) as db, db:
        columns = ["ERP_ID TEXT PRIMARY KEY"] + [f"{k} TEXT" for k in TEXT[1:]]
        columns += ["BOM数值排序 REAL", "params TEXT", "design_mode TEXT"]
        db.execute("CREATE TABLE materials (" + ",".join(columns) + ")")
        db.executemany("INSERT INTO materials VALUES (" + ",".join("?" for _ in FIELDS) + ")", rows)
        db.execute("CREATE INDEX by_group ON materials(BOM分组,封装尺寸,BOM数值排序)")


if __name__ == "__main__":
    import design_defaults
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export", type=Path)
    args = parser.parse_args()
    lib = catalog()
    design_defaults.check_caps(design_defaults.DEFAULT_CAPS, lib)
    print(len(lib), "种物料", len({m["品种简称"] for m in lib.values()}), "个品种")
    if args.export:
        export(lib, args.export)
