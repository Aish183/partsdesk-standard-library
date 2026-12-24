"""Read a JLC Pro snapshot. Only change instance attributes in a NEW archive."""
import hashlib
import json
import re
from collections import defaultdict
from pathlib import Path
from zipfile import ZipFile


def encode(head, body):
    return "||".join(json.dumps(x, ensure_ascii=False, separators=(",", ":"))
                     for x in (head, body)) + "|\n"


class Project:
    def __init__(self, path):
        self.path = Path(path)
        with ZipFile(path) as archive:
            names = [n for n in archive.namelist() if n.lower().endswith(".epru")]
            if len(names) != 1 or archive.getinfo(names[0]).file_size > 256 * 1024**2:
                raise ValueError("需要单个小于 256 MB 的 epru 快照")
            self.name = names[0]
            self.raw = archive.read(self.name)
        self.lines = self.raw.decode("utf-8-sig").splitlines(keepends=True)
        self.records, self.pages = {}, {}
        self.attrs = defaultdict(dict)
        devices, footprints = {}, {}
        page = None
        pads = defaultdict(list)
        self.footprints = {}
        for i, line in enumerate(self.lines):
            if not line.strip():
                continue
            head, sep, body = line.partition("||")
            if not sep:
                raise ValueError(f"工程快照第 {i+1} 行格式不支持")
            h = json.loads(head)
            kind = h["type"]
            if kind == "DOCHEAD":
                doc = json.loads(body.strip().removesuffix("|"))
                typ, uid = doc["docType"], doc["uuid"]
                page = uid if typ == "SCH_PAGE" else None
                if page:
                    if page in self.pages:
                        raise ValueError("同页多版本工程需先另存为快照")
                    self.pages[page] = dict(ticket=0, serial=0, title=uid)
            if kind == "PAD" and typ == "FOOTPRINT":
                pad = json.loads(body.strip().removesuffix("|"))
                pads[uid].append([pad.get(k) for k in ("num", "centerX", "centerY", "layerId",
                                                     "hole", "defaultPad", "padAngle")])
            if not page and kind != "META":
                continue
            b = json.loads(body.strip().removesuffix("|"))
            if kind == "META":
                if typ == "DEVICE":
                    devices[uid] = b.get("attributes") or {}
                elif typ == "FOOTPRINT":
                    footprints[uid] = b.get("title")
                elif page:
                    self.pages[page]["schematic"] = b.get("schematic", "")
                    self.pages[page]["title"] = b.get("title", page)
            if not page:
                continue
            p = self.pages[page]
            p["end"] = i
            p["ticket"] = max(p["ticket"], h["ticket"])
            serial = re.fullmatch(r"e(\d+)", str(h.get("id")))
            p["serial"] = max(p["serial"], int(serial[1]) if serial else 0, b.get("zIndex") or 0)
            if kind == "ATTR":
                group = self.attrs[page, b["parentId"]]
                if b["key"] in group:
                    raise ValueError(f"工程属性重复，需先核对 {p['title']} {b['parentId']} {b['key']}")
                group[b["key"]] = i
                self.records[i] = (h, b)
        self.pad_hash = {uid: hashlib.sha256(json.dumps(p,sort_keys=True).encode()).hexdigest()
                         for uid,p in pads.items()}
        self.parts = {}
        for key, ids in self.attrs.items():
            if "Designator" not in ids:
                continue
            props = {k: self.records[i][1].get("value") for k, i in ids.items()}
            device = devices.get(props.get("Device"), {})
            # Never import device Value, ERP or vendor electrical specs into design intent.
            for k in ("Manufacturer", "Manufacturer Part", "Supplier Part", "Add into BOM"):
                props.setdefault(k, device.get(k, ""))
            fp = props.get("Footprint") or device.get("Footprint")
            if fp:
                self.footprints[key] = fp
                props["Footprint"] = footprints.get(fp) or fp
            props["页"] = self.pages[key[0]]["title"]
            self.parts[key] = props

    def save_copy(self, dest, changes):
        """changes maps (sheet, component) to desired ERP_ID and 规格型号."""
        pages = {k: dict(p) for k, p in self.pages.items()}
        inserts, replace = defaultdict(list), {}
        for key, updates in changes.items():
            ids = self.attrs[key]
            page = pages[key[0]]
            for field, value in updates.items():
                if field not in ("ERP_ID", "规格型号"):
                    raise ValueError("只允许写自用料号和规范规格")
                if field in ids:
                    i = ids[field]
                    h, b = self.records[i]
                    if b.get("value") != value:
                        replace[i] = encode(h, dict(b, value=value))
                else:
                    page["serial"] += 1
                    page["ticket"] += 1
                    h = dict(type="ATTR", ticket=page["ticket"], id=f"e{page['serial']}")
                    template = self.records[ids.get("Value", ids["Designator"])][1]
                    b = dict(template, key=field, value=value, keyVisible=False,
                             valueVisible=False, x=None, y=None, zIndex=page["serial"])
                    inserts[page["end"]].append(encode(h, b))
        chunks = []
        for i, line in enumerate(self.lines):
            chunks.append(replace.get(i, line))
            if i in inserts:
                if not chunks[-1].endswith("\n"):
                    chunks.append("\n")
                chunks.extend(inserts[i])
        raw = "".join(chunks).encode("utf-8-sig" if self.raw.startswith(b"\xef\xbb\xbf") else "utf-8")
        with ZipFile(self.path) as src, ZipFile(dest, "x") as out:
            for entry in src.infolist():
                content = src.read(entry)
                if entry.filename == self.name:
                    if content != self.raw:
                        raise ValueError("源文件已变更，请重跑")
                    content = raw
                out.writestr(entry, content)
        check = Project(dest)
        if check.parts != {k: {**p, **changes.get(k, {})} for k, p in self.parts.items()}:
            raise ValueError("副本属性回读不一致")
        # All records except these two schematic properties must be byte-identical.
        def fixed(project):
            for i, line in enumerate(project.lines):
                if i not in project.records or project.records[i][1]["key"] not in ("ERP_ID","规格型号"):
                    yield line.rstrip("\r\n")
        if list(fixed(check)) != list(fixed(self)):
            raise ValueError("副本非目标记录发生变化")
