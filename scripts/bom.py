"""BOM header, row and assembly parsing."""
import csv, io, re

VALUE_NC_TOKENS = {"DNP", "DNI", "NC", "不贴", "不装", "不焊接", "不贴装", "不焊", "不装配", "不贴片", "不安装"}
_FIT_WORDS = {"FIT", "焊接", "贴装"}
_YES = {"是", "YES", "Y", "TRUE", "1"}
_NO = {"否", "NO", "N", "FALSE", "0"}
MOUNT_DNP = VALUE_NC_TOKENS | _NO
MOUNT_FIT = _FIT_WORDS | _YES
MOUNT_REVIEW = {"REVIEW", "装配待核", "待核", "待确认", "待定"}
# DNP 列回答的是“是否不贴装”，与装配列的布尔值方向相反。
DNP_FLAG_YES = VALUE_NC_TOKENS | _YES
DNP_FLAG_NO = _FIT_WORDS | _NO
NC_TOKENS = VALUE_NC_TOKENS | {"否"}
FIT_TOKENS = {"FIT", "焊接", "贴装", "是"}

DIELECTRICS = ("C0G", "NP0", "X7R", "X5R", "X8R", "X7S", "Y5V", "Z5U")
QTY_INT_RE = re.compile(r"^\d+(?:\.0+)?$")
C_CODE_RE = re.compile(r"^C\d+$")
_PKG_SEARCH_RE = re.compile(r"(?<![A-Z0-9])(01005|0201|0402|0603|0805|1206|1210|2010|2512)(?![A-Z0-9])", re.I)

HEADER_ALIASES = {
    "ref": ["位号", "Ref", "Designator", "References", "参考号", "标号"],
    "value": ["Value", "值", "参数", "标称值", "Comment", "原值"],
    "package": ["Footprint", "Package", "封装", "封装名", "封装尺寸"],
    "mpn": ["MPN", "Manufacturer Part", "Manufacturer Part Number", "型号", "制造商编号", "原厂型号", "完整型号", "ManufacturerPart"],
    "brand": ["Manufacturer", "品牌", "制造商", "Brand"],
    "lcsc": ["LCSC", "LCSC Part", "LCSC Part #", "立创编号", "立创商品号", "立创料号", "供应商编号", "Supplier Part"],
    "sku": ["ERP_ID", "ERP ID", "自用料号", "内部料号", "物料编码", "sku"],
    "qty": ["Quantity", "Qty", "数量", "用量", "设计数量"],
    "mount": ["装配", "Mount", "是否贴装", "Add into BOM", "贴装"],
    "dnp": ["DNP", "DNI", "是否DNP", "不贴装"],
    "spec": ["规格型号", "规格", "Description", "描述"],
}


def _norm_header(h) -> str:
    return re.sub(r"[\s_#.-]+", "", str(h or "").lower())


ALIAS_MAP = {_norm_header(a): k for k, arr in HEADER_ALIASES.items() for a in arr}


def parse_bom_bytes(raw: bytes, *, design_mode=False) -> tuple:
    """Return (rows_list_of_dicts_with_line, skipped_rows_count). Supports CSV/TSV/XLSX."""
    rows_raw = []
    if raw.startswith(b"PK"):
        import openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True, keep_links=False)
        try:
            ws = wb.worksheets[0]
            grid = list(ws.iter_rows(max_row=10001, max_col=80, values_only=True))
        finally:
            wb.close()
        rows_raw = [["" if c is None else str(c).strip() for c in r] for r in grid if r is not None]
    else:
        try:
            txt = raw.decode("utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig")
        except UnicodeDecodeError:
            txt = raw.decode("gb18030")
        sample = txt[:5000]
        delim = "\t" if sample.count("\t") > sample.count(",") else ("," if sample.count(",") >= sample.count(";") else ";")
        if delim == ";" and sample.count(";") < 1:
            delim = ","
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",\t;")
        except csv.Error:
            dialect = csv.excel()
            dialect.delimiter = delim
        rows_raw = [[c.strip() for c in r] for r in csv.reader(io.StringIO(txt), dialect) if any(c.strip() for c in r)]

    hdr_idx = None
    header = None
    for i, r in enumerate(rows_raw[:25]):
        keys = [_norm_header(x) for x in r]
        mapped = [ALIAS_MAP.get(k) for k in keys]
        if design_mode and "ref" in mapped and "name" in keys and "value" not in mapped:
            mapped[keys.index("name")] = "value"
        # OSHWHub exports a value in Name. Never treat a generic inventory name as Value.
        if "value" not in mapped and {"name","designator","footprint","supplierpart"} <= set(keys):
            mapped[keys.index("name")] = "value"
        is_design = {"处理状态", "原表数量合计", "bom分组"} <= set(keys)
        if is_design:
            design_aliases = {"指定立创商品号":"pin_code", "源立创商品号":"source_code",
                              "指定mpn":"mpn", "源mpn":"source_mpn", "指定品牌":"brand",
                              "处理状态":"prior_status", "原表数量合计":"qty", "原始数量":"raw_qty",
                              "提示汇总":"prior_note"}
            mapped = [design_aliases.get(k, field) for k, field in zip(keys,mapped)]
        if ("ref" in mapped or "qty" in mapped) and any(k in mapped for k in ("value", "mpn", "lcsc", "sku", "spec")):
            hdr_idx = i
            header = mapped
            break
    if hdr_idx is None:
        raise ValueError("未识别到 BOM 表头（需位号或数量列，及 Value/型号/料号/ERP_ID 之一）")

    out = []
    for line_no, r in enumerate(rows_raw[hdr_idx + 1:], hdr_idx + 2):
        if not any(r):
            continue
        d = {"_line": line_no, "_raw": {}}
        for idx, key in enumerate(header):
            if idx < len(r):
                val = r[idx]
                if key:
                    if key not in d or not d[key]:
                        d[key] = val
                d["_raw"][rows_raw[hdr_idx][idx]] = val
        if is_design:
            d["lcsc"] = d.get("pin_code") or d.get("source_code") or ""
            d["mpn"] = d.get("mpn") or d.get("source_mpn") or ""
            if d.get("raw_qty") and d.get("prior_status") == "待处理(数量非法)":
                d["qty"] = d["raw_qty"]
            if d.get("pin_code") and d.get("source_code") and d["pin_code"].upper() != d["source_code"].upper():
                d["input_error"] = "指定立创商品号与源立创商品号冲突"
            if d.get("mpn") and d.get("source_mpn") and d["mpn"].upper() != d["source_mpn"].upper():
                d["input_error"] = "指定 MPN 与源 MPN 冲突"
        # Skip title/notes rows without ref/value/mpn/sku
        if not any(str(d.get(k) or "").strip() for k in ("ref", "value", "mpn", "lcsc", "sku")):
            continue
        out.append(d)
    return out, 0


def split_refs(text: str) -> list:
    return [x.strip() for x in re.split(r"[\s,，;；]+", str(text or "").strip()) if x.strip()]


def parse_assembly(row: dict) -> tuple:
    """Return (fit_state, clean_value, note). fit_state in FIT/DNP/REVIEW.

    - `mount`（装配/是否贴装列）：是/FIT/贴装 → FIT；否/DNP/NC → DNP；REVIEW/待核 → REVIEW。
    - `dnp`（是否DNP列）：是/YES/1 → DNP；否/NO/0 → FIT。两列布尔含义相反，分别解析。
    - Value 中独立 token `NC`/`DNP`/`DNI` 触发 DNP 并剥离（保留真实主值）；纯 NC 返回 clean_value='NC'。
    - 装配证据同时出现 FIT 与 DNP、或 mount=REVIEW、或仅供应商栏为 NC → REVIEW（不进采购）。
    """
    mount = str(row["mount"] if row.get("mount") is not None else "").strip().upper()
    dnp_flag = str(row["dnp"] if row.get("dnp") is not None else "").strip().upper()
    lcsc = str(row.get("lcsc") or "").strip().upper()
    value = str(row.get("value") or row.get("spec") or "").strip()

    explicit_dnp = False
    explicit_fit = False
    explicit_review = False
    if mount in MOUNT_DNP:
        explicit_dnp = True
    elif mount in MOUNT_FIT:
        explicit_fit = True
    elif mount:
        explicit_review = True
    if dnp_flag in DNP_FLAG_YES:
        explicit_dnp = True
    elif dnp_flag in DNP_FLAG_NO:
        explicit_fit = True
    elif dnp_flag:
        explicit_review = True

    raw_tokens = [t for t in re.split(r"[\s/]+", value) if t]
    val_dnp = any(t.upper() in VALUE_NC_TOKENS for t in raw_tokens) or lcsc in ("DNP", "DNI")
    if lcsc == "NC" and not (explicit_dnp or val_dnp):
        return "REVIEW", value, "仅供应商栏为 NC（可能指未连接或物料未填），装配待人工核对，不进采购"
    if explicit_review:
        return "REVIEW", value, "装配或 DNP 标记待核或无法识别，单列待人工确认，不进采购"
    if (explicit_dnp and explicit_fit) or (val_dnp and explicit_fit):
        return "REVIEW", value, "焊接(FIT)与 DNP/NC 标记冲突，装配待核，禁止进入采购"

    dnp_any = explicit_dnp or val_dnp
    # Remove only NC markers and their adjacent slash. Preserve parameters and model suffixes.
    clean_value = value
    if val_dnp:
        clean_value = re.sub(r"(?<![^\s/])(?:" + "|".join(map(re.escape, VALUE_NC_TOKENS)) +
                             r")(?=[\s/]|$)", "", value, flags=re.I).strip(" /") or "NC"
        clean_value = re.sub(r"\s+", " ", clean_value)
    if dnp_any:
        note = "Value 含独立 NC/DNP 标识，保留原阻值/料号且实装为 0" if val_dnp else "装配/DNP 列指定不贴装（DNP），保留料号规格且实装为 0"
        return "DNP", clean_value, note
    return "FIT", value, ""
