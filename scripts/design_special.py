"""Structured design matching for magnetics, clocks and polarized capacitors."""
import math
import re
import rules

FAMILIES = {
    "功率电感": "LP", "一体成型电感": "LM", "信号电感": "L", "磁珠": "FB",
    "晶体": "XTAL", "无源晶振": "XTAL", "有源振荡器": "OSC", "有源晶振": "OSC",
    "贴片铝电解": "CE", "直插铝电解": "CETH", "固态电容": "CPOLY", "钽电容": "CT",
}
POLAR = {"CE","CETH","CPOLY","CT"}
COILS = {"LP","LM","L"}
FIELDS = {
    "cl_pf": ("负载电容","CL"), "ppm": ("常温频差","频差","ppm"),
    "volt_v": ("耐压","额定电压","供电电压","Voltage Rating"),
    "tol_pct": ("精度","公差","Tolerance"), "temp_c": ("耐温","最高温度"),
    "isat_a": ("饱和电流","Isat"), "irms_a": ("有效值电流","Irms"),
    "current_a": ("额定电流","允许电流"), "freq_hz": ("测试频率","测量频率"),
}
NUM=r"(\d+(?:\.\d+)?)"
SCALES={"":1,"k":1e3,"m":1e-3,"M":1e6,"u":1e-6,"n":1e-9,"p":1e-12}


def size(fp, family):
    s=fp.strip().upper().replace("×","X")
    if family in COILS | {"FB"}:
        m=re.fullmatch(r"(?:L|FB)?(0201|0402|0603|0805|1008|1206|1210)(?:_\d+)?",s)
        if m:
            return m[1]
        m=re.fullmatch(r"(?:SMD,)?(\d+(?:\.\d+)?)X(\d+(?:\.\d+)?)MM",s)
        if not m:
            m=re.match(r"IND-SMD_L(\d+(?:\.\d+)?)-W(\d+(?:\.\d+)?)(?=[_-]|$)",s)
        if m:
            return f"{float(m[1]):g}x{float(m[2]):g}mm"
    if family in {"XTAL","OSC"}:
        m=re.fullmatch(r"(?:SMD)?(\d{4})-([24])P",s)
        if m:
            return f"{m[1]}-{m[2]}P"
        m=re.match(r"(?:CRYSTAL|OSC|XTAL)-SMD_([24])P-L(\d+(?:\.\d)?)-W(\d+(?:\.\d)?)(?=[_-]|$)",s)
        if m:
            return f"{round(10*float(m[2])):02}{round(10*float(m[3])):02}-{m[1]}P"
        raise ValueError("时钟器件需确认尺寸与焊盘数")
    return rules.pkg_display(fp)


def scalar(key, text):
    token=str(text).strip().replace(" ","").replace("±","").replace("℃","°C")
    if key in ("isat_a","irms_a","current_a","temp_c"):
        token=re.sub(r"^(?:≥|>=)","",token)
    if key in ("isat_a","irms_a","current_a","freq_hz"):
        pat=r"(m?)A" if key.endswith("_a") else r"([kM]?)Hz"
        m=re.fullmatch(r"(\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)"+pat,token)
        if m:
            return float(m[1])*SCALES[m[2]]
    else:
        suffix={"cl_pf":r"(?:pF)?","ppm":r"(?:ppm)?","tol_pct":"%","volt_v":r"V?","temp_c":r"(?:°?C)?"}
        m=re.fullmatch(NUM+suffix[key],token,re.I)
        if m:
            return float(m[1])
    raise ValueError("请核对"+FIELDS[key][0]+"及单位")


def resolve(r, kind, value, fp, lib, minimum, notes):
    """Return None for unrelated parts. Never select on frequency or inductance alone."""
    raw=r["_raw"]
    label=raw.get("器件类型") or raw.get("元件类型") or ""
    family=FAMILIES.get(label,label.upper())
    s=value.replace("µ","u").replace("μ","u").replace("Ω","Ω").strip()
    s=re.sub(r"^(?:L|C|FB)\s+","",s)
    s=re.sub(r"(?<=\d)\s+(?=(?:[kM]?Hz|[num]H|[pnu]F|ppm|[m]?A|V)\b)","",s)
    pkg=fp.upper()
    old=lib.get(r.get("sku"))
    verified=old and r.get("spec")==old["规格型号"] and s==old["Value"]
    if not family and verified and old["品种简称"] in POLAR|COILS|{"XTAL","OSC","FB"}:
        family=old["品种简称"]
    if kind=="C" and family not in POLAR and (raw.get("极性") in ("是","有","有极性","正负极") or raw.get("Polarized","").lower() in ("yes","true","1")):
        raise ValueError("有极性电容需明确技术类型和完整封装")
    if family not in POLAR|COILS|{"XTAL","OSC","FB"}:
        if label and kind=="C" and label.upper() not in ("C","MLCC","陶瓷电容","贴片陶瓷电容"):
            raise ValueError("电容类型需核对，不能直接套用陶瓷电容")
        family=""
    polar_shape=pkg.startswith(("CAP-TH","CAP-SMD","EC1P","CASE-")) or re.match(r"^(?:SMD,|THROUGH HOLE,)?D\d.*XL",pkg)
    if kind=="C" and not family and not polar_shape:
        return None
    if not family and not polar_shape and not re.match(r"^(?:IND-SMD|L\d|FB\d|XTAL|OSC-|CRYSTAL-|SMD\d{4})",pkg) and kind not in {"X","Y","XTAL","OSC","L","FB","EC","CY","Z","AFB"}:
        return None
    if s.upper()=="FERRITE BEAD":
        raise ValueError("磁珠需补阻抗、测试频率和额定电流")
    if family and s.upper() in ("NC","DNP"):
        return None
    v=re.fullmatch(r"(\d+(?:\.\d+)?V)\s+(.+)",s)
    if v:
        s=v[2]+" "+v[1]
    m=re.fullmatch(NUM+r"([kMmunp]?)(Hz|H|F|Ω)(.*)",s)
    if not m:
        if family in POLAR or (kind=="C" and polar_shape):
            raise ValueError("极性或直插电容需核对容值、类型、耐压及尺寸")
        if polar_shape and re.search(r"\d+uF",s):
            raise ValueError("电容值含未识别后缀，需核对类型、极性和高度")
        if pkg.startswith("IND-SMD") or pkg.startswith("MAGIC "):
            raise ValueError("电感需明确感值与额定条件")
        return None
    n,scale,unit,rest=m.groups()
    val=float(n)*SCALES[scale]
    if kind=="C" and unit!="F":
        raise ValueError("电容主值需带容量单位")
    if unit=="Hz":
        if kind in {"BUZ","BZ"} or pkg.startswith("BUZ"):
            return None
        if not family:
            if pkg.startswith(("CRYSTAL","XTAL")): family="XTAL"
            elif pkg.startswith("OSC-"): family="OSC"
            elif re.search(r"CL\s*[=:]?\s*\d",rest,re.I) or raw.get("CL") or raw.get("负载电容"):family="XTAL"
            else:raise ValueError("时钟器件需注明无源晶体或有源振荡器")
        if family not in {"XTAL","OSC"} or (family=="OSC" and pkg.startswith(("CRYSTAL","XTAL"))) or (family=="XTAL" and pkg.startswith("OSC-")):
            raise ValueError("晶体和振荡器类型冲突")
        cats={family}
        key="freq_hz"
        need=["cl_pf","ppm"] if family=="XTAL" else ["volt_v"]
    elif unit=="H":
        if family and family not in COILS:raise ValueError("电感类型冲突")
        family=family or ("LP" if pkg.startswith("IND-SMD") else "L")
        cats={family} if label or verified else COILS
        key="ind_h"
        need=["tol_pct"]
        if "LP" in cats and not (pkg in ("0201","0402","0603","0805","L0201","L0402","L0603","L0805") and not label):
            need.insert(0,"isat_a")
        code=re.search(r"(\d+)R(\d+)",pkg)
        if code and not math.isclose(float(code[1]+"."+code[2])*1e-6,val):
            raise ValueError("感值与封装名中疑似感值编码不一致，请核实")
    elif unit=="Ω":
        if family not in ("","FB"):raise ValueError("磁珠类型冲突")
        family="FB"
        cats={"FB"}
        key="imp_ohm"
        need=["freq_hz","current_a"]
    else:
        if not family and not polar_shape:return None
        if family not in POLAR:
            if pkg.startswith("CAP-TH_L"):
                raise ValueError("直插电容需核对介质、耐压、精度及脚距")
            raise ValueError("电容需明确类型、极性、耐压和完整尺寸")
        if (pkg.startswith("CAP-TH") and family!="CETH") or (pkg.startswith("CAP-SMD") and family=="CETH"):
            raise ValueError("电容安装方式冲突")
        cats={family}
        key="cap_f"
        need=["volt_v","tol_pct"] + (["temp_c"] if family in {"CE","CETH"} else [])
        if any(raw.get(k) for k in ("介质","Dielectric","ESR","纹波电流")):
            raise ValueError("电容另有介质、ESR 或纹波要求")
    if not fp:raise ValueError("需提供实际封装")
    pack=size(fp,family)
    if pack in rules.MINIMUMS and rules.pkg_rank(pack)<rules.pkg_rank(minimum):
        raise ValueError("实际封装低于项目最小尺寸")
    if pack!=fp:notes.append("识别封装 "+pack)
    attrs={key:val}
    def put(k,t):
        x=scalar(k,t)
        if k in attrs and not math.isclose(attrs[k],x):
            raise ValueError(FIELDS[k][0]+"存在冲突")
        attrs[k]=x
    for field,names in FIELDS.items():
        for name in names:
            if raw.get(name):put(field,raw[name])
    if raw.get("DCR") or raw.get("直流电阻") or raw.get("频率稳定度"):
        raise ValueError("附加电气要求需核对")
    rest=re.sub(r"(CL|Isat|Irms)\s*(?:[=:]|≥|>=)?\s*",r"\1",rest,flags=re.I)
    for t in re.split(r"[@/\s,，]+",rest):
        if not t:continue
        for prefix,k in [("CL","cl_pf"),("Isat","isat_a"),("Irms","irms_a")]:
            if t.lower().startswith(prefix.lower()):
                put(k,t[len(prefix):])
                break
        else:
            k=next((k for suffix,k in [('ppm','ppm'),('Hz','freq_hz'),('pF','cl_pf'),('V','volt_v'),('%','tol_pct'),('A','current_a'),('°C','temp_c'),('℃','temp_c')] if t.endswith(suffix)),None)
            if not k:raise ValueError("请核对附加条件 "+t)
            put(k,t)
    if family=="FB" and "current_a" in attrs and raw.get("Impedance"):
        raise ValueError("请核对磁珠独立阻抗字段")
    if key=="ind_h" and "current_a" in attrs:raise ValueError("请区分饱和电流 Isat 与有效值电流 Irms")
    choices=[a for a in lib.values() if a["品种简称"] in cats and a.get("design_mode")!="MODEL"
             and a["封装尺寸"].casefold()==pack.casefold() and all(k in a["params"] and math.isclose(a["params"][k],x,rel_tol=1e-9) for k,x in attrs.items())]
    r["_choices"]=" | ".join(a["规格型号"] for a in choices)
    if r.get("_confirmed"):
        selected=[a for a in choices if a["规格型号"]==r["_confirmed"]]
        if len(selected)!=1:raise ValueError("确认规格不符")
        notes.append("按本次设计确认表关联")
        return selected[0]
    if verified and old in choices:
        notes.append("原自用规格与主值及约束一致")
        return old
    if key=="ind_h" and len(choices)==1 and not choices[0]["params"].get("tol_pct") and "isat_a" in attrs:
        need.remove("tol_pct")
        notes.append("自用标准未约定电感精度")
    missing=[FIELDS[k][0] for k in need if k not in attrs]
    if missing:
        raise ValueError({"ind_h":"电感","freq_hz":"时钟器件","cap_f":"极性电容","imp_ohm":"磁珠"}[key]+"需补"+"、".join(missing)+("" if choices else "，现有库无对应组合"))
    if len(choices)!=1:raise ValueError("封装及电气参数无唯一对应规格")
    return choices[0]
