import csv
import sys
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import normalize_design as n
from design_project import Project, encode


class DesignTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lib = n.catalog()

    def solve(self, *props, minimum="0201"):
        rows = [n.row_from(p,i) for i,p in enumerate(props,1)]
        return n.normalize(rows, self.lib, minimum)[:2]

    def test_rebind_ignores_vendor_and_stale_spec(self):
        row = dict(Designator="R1", Value="47k", Name="10k", Footprint="R0402",
                   ERP_ID="R.0402.10K.1P", 规格型号="10kΩ 0402 ±1%")
        expected, audit = self.solve(row)
        self.assertEqual(audit[0]["处理"],"换号")
        self.assertEqual(expected[0]["ERP_ID"],"R.0402.47K.1P")
        self.assertEqual(expected[0]["规格型号"], "47kΩ 0402 ±1%")
        for code in ("C000000001","C000000000", "乱填"):
            actual, _ = self.solve({**row,"Manufacturer":"随意","Manufacturer Part":"OLD",
                                   "Supplier Part":code, "LCSC Part Name":"22Ω 1% 0805"})
            self.assertEqual(actual,expected)
        self.assertEqual(self.solve(*expected)[0],expected)

    def test_cap_explicit_and_partial(self):
        row = dict(位号="C1", Value="0.1µF", 封装="C0402_2", ERP_ID="C.0402.10U.10V.X5R.20P",
                   规格型号="无关旧规格")
        self.assertEqual(self.solve(row)[0][0]["ERP_ID"],"C.0402.100N.16V.X7R.10P")
        parts, _ = self.solve(dict(row,耐压="16V",介质="X7R",精度="±10%"))
        self.assertEqual(parts[0]["规格型号"],"100nF 0402 ±10% 16V X7R")
        self.assertEqual(self.solve(*parts)[0],parts)
        conflict = dict(row, Value="100nF 50V X7R ±10%", 耐压="16V")
        self.assertFalse(self.solve(conflict)[0])

    def test_assembly_sort_quantity_and_footprint(self):
        parts,a = self.solve(*[dict(位号=ref,Value=val,封装="0402") for ref,val in
            [("R10","10k"),("R2","10K"),("R3","4K7"),("R4","0Ω"),("R1","10k/NC"),("R6","NC")]])
        self.assertEqual([x["位号"] for x in parts],["R4","R3","R2,R10","R1"])
        self.assertEqual(parts[-1]["实装数量"],0)
        self.assertEqual(a[-1]["装配"],"DNP")
        self.assertFalse(a[-1]["ERP_ID"])
        self.assertEqual(self.solve(*parts)[0], parts)
        for fp in ["R0201","0402","R0402_L","unknown"]:
            self.assertFalse(self.solve(dict(位号="R1",Value="10K",封装=fp),minimum="0603")[0])
        self.assertEqual(self.solve(dict(位号="R1",Value="10K"),minimum="0603")[0][0]["封装"],"0603")
        self.assertFalse(self.solve(dict(位号="R1",Value="10K 0603",封装="0402"))[0])

    def test_no_fallback_or_silent_loss(self):
        for row in [dict(Value="",Name="10k",规格型号="10kΩ 0402 ±1%"),
                    dict(Value="47k",数量=2),dict(Value="10k",装配="待定"),
                    dict(Value="10k 1/4W"),dict(Value="1M 10k"),dict(Value="10k",功率="1W"),
                    dict(Value="47k",ERP_ID="RP.0402.10K.0_1P.25PPM")]:
            self.assertFalse(self.solve(dict(row,位号="R1"))[0])
        self.assertFalse(self.solve(*[dict(位号="R1",Value="1k")]*2)[0])
        self.assertFalse(self.solve(dict(位号="Q1",Value="unknown",MPN="AO3400A"))[0])
        self.assertEqual(self.solve(dict(位号="Q1",Value="AO3400A",MPN="old"))[0][0]["ERP_ID"],"Q.N.AO3400A")

    def test_second_pass_guardrails(self):
        for ref,value,fp in [
                ("C1","10uF 16V","C0402"),("C1","22uF 25V","0603"),
                ("C1","100nF 50V","C0402"),("C1","4.7uF 10%","0402"),
                ("C1","1uF 25V X7R","C0402"),("C1","10uF","C0201"),
                ("R1","5mΩ","R0805"),("R1","3.4k 0.1%","R0402"),
                ("Q1","AO3400AXXX","SOT-23"),("Q1","AO3400A","SOT-23-6"),
                ("D1","1N4148WS","SOD-123"),("D1","B5819WS","SOD-323_unknown"),
                ("D1","ESD5451N","DFN1006-2L-BI"),("U1","MT9700-N","0201"),
                ("J1","TYPE-C 16PIN 2MD(073)","USB-C-SMD_TYPE-C-6PIN-2MD-073")]:
            with self.subTest(value=value,fp=fp):
                self.assertFalse(self.solve(dict(位号=ref,Value=value,封装=fp))[0])
        for ref,value,fp,expected in [
                ("C1","10uF","0402","C.0402.10U.10V.X5R.20P"),
                ("C2","10uF","0603","C.0603.10U.16V.X5R.10P"),
                ("C3","10uF 25V 10% X5R","0603","C.0603.10U.25V.X5R.10P"),
                ("R1","3.4k","R0402","R.0402.3K4.1P"),
                ("Q1","AO3400","SOT-23","Q.N.AO3400"),
                ("Q1","AO3400A","SOT-23-3_L2.9-W1.3-P1.90-LS2.4-BR","Q.N.AO3400A")]:
            with self.subTest(value=value,fp=fp):
                row=dict(位号=ref,Value=value,封装=fp,ERP_ID="R.0402.10K.1P")
                self.assertEqual(self.solve(row)[0][0]["ERP_ID"],expected)

    def test_project_overrides(self):
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp)
            src=base/"demo.csv"
            src.write_text("Designator,Value,Footprint\nC1,100nF,C0402\nC2,100nF 16V 10% X7R,C0402\n")
            n.run(src,base/"auto")
            self.assertIn("16V", (base/"auto"/"设计BOM.csv").read_text())
            src.with_suffix(".defaults.json").write_text('{"capacitors":["C.0402.100N.50V.X7R.10P"]}')
            n.run(src,base/"override")
            bom=(base/"override"/"设计BOM.csv").read_text()
            self.assertIn("50V",bom)
            self.assertIn("16V",bom)
            src.with_suffix(".defaults.json").write_text('{"capacitors":[]}')
            n.run(src,base/"disabled")
            self.assertIn("C1",(base/"disabled"/"待核清单.csv").read_text())

    def test_confirm_and_roundtrip_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp)
            src=base/"input.csv"
            src.write_text("Designator,Name,Footprint\nC1,100nF,C0402\nC2,100nF,C0402\n")
            n.run(src,base/"out",defaults="off")
            sheet=base/"out"/"分组确认.csv"
            with sheet.open(encoding="utf-8-sig") as f:
                groups=list(csv.DictReader(f))
            self.assertEqual(len(groups),1)
            groups[0]["确认规格"]="100nF 0402 ±10% 16V X7R"
            confirmed=base/"confirmed.csv"
            n.write_table(confirmed,groups,n.CONFIRM_FIELDS)
            n.run(src,base/"result",confirm=confirmed)
            result=base/"result"/"设计BOM.csv"
            n.run(result,base/"again")
            self.assertEqual(result.read_bytes(),(base/"again"/"设计BOM.csv").read_bytes())
            self.assertIn("C1,C2",result.read_text())
            src.write_text(src.read_text().replace("100nF","1uF"))
            with self.assertRaises(ValueError):
                n.run(src,base/"bad",confirm=confirmed)

    def test_epro2_changed_value_copy(self):
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp)
            props={"Designator":"R1","Value":"47k","Name":"10k","Footprint":"R0402",
                   "ERP_ID":"R.0402.10K.1P","Supplier Part":"C000000001","Manufacturer":"原品牌"}
            text=encode(dict(type="DOCHEAD",ticket=1),dict(docType="SCH_PAGE",uuid="page"))
            text+=encode(dict(type="COMPONENT",ticket=2,id="e1"),dict(x=1,y=2))
            for i,(k,v) in enumerate(props.items(),3):
                text+=encode(dict(type="ATTR",ticket=i,id=f"e{i}"),dict(key=k,value=v,parentId="e1"))
            text+=encode(dict(type="WIRE",ticket=20,id="e20"),dict(path=[1,2,3,4]))
            src=base/"input.epro2"
            with ZipFile(src,"x") as f:
                f.writestr("demo.epru",text)
                f.writestr("project2.json","{}")
            initial=src.read_bytes()
            n.run(src,base/"out",copy=True)
            self.assertEqual(src.read_bytes(),initial)
            new=next((base/"out").glob("*.epro2"))
            p=Project(new).parts["page","e1"]
            self.assertEqual(p["ERP_ID"],"R.0402.47K.1P")
            self.assertEqual(p["规格型号"],"47kΩ 0402 ±1%")
            self.assertEqual(p["Supplier Part"],"C000000001")
            n.run(new,base/"again",copy=True)
            self.assertEqual(Project(new).raw,Project(next((base/"again").glob("*.epro2"))).raw)


class CommonPartsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lib=n.catalog()

    def one(self,ref,value,fp,**extra):
        row=n.row_from(dict(位号=ref,Value=value,封装=fp,**extra),1)
        return n.normalize([row],self.lib)[1][0]

    def test_voltage_and_type(self):
        self.assertEqual(self.one("C1","16V 0.1uF","C0402")["ERP_ID"],"C.0402.100N.16V.X7R.10P")
        self.assertFalse(self.one("C1","10uF","0603",备注="10uF 耐压35V及以上")["ERP_ID"])
        self.assertTrue(self.one("C1","10uF","1206",detail="10uF - 耐压35V及以上")["ERP_ID"])
        self.assertFalse(self.one("C1","10uF","1206",耐压="≥63V")["ERP_ID"])
        self.assertFalse(self.one("C1","10uF","0805",设计要求="固态电容")["ERP_ID"])
        self.assertFalse(self.one("U1","ESD3V3","DFN1006-2L-RD")["ERP_ID"])

    def test_board_features(self):
        self.assertEqual(self.one("TP1","GND","Test-Point-0.5mm")["装配"],"PCB")
        self.assertEqual(self.one("TP1","GND","Test-Point-0.5mm",装配="FIT")["处理"],"待核")
        self.assertEqual(self.one("TP1","GND","Test-Point-0.5mm",装配="DNP")["装配"],"DNP")
        self.assertEqual(self.one("SCREW1","M3螺丝","M3螺丝")["处理"],"待核")
        self.assertEqual(self.one("TP2","Test-Point","CONN-TH")["处理"],"待核")

    def test_matching_footprints(self):
        self.assertTrue(self.one("R3","10k","RES-TH_BD2.7-L6.2-P10.20-D0.4")["ERP_ID"].startswith("R.D"))
        self.assertFalse(self.one("R3","10k","RES-TH_BD2.7-L6.2-P7.62-D0.4")["ERP_ID"])
        self.assertFalse(self.one("C1","1uF","CAP-TH_BD5.0-P2.00-D0.8-FD")["ERP_ID"])
        self.assertEqual(self.one("YR92,MR113","75kΩ","R0402")["ERP_ID"],"R.0402.75K.1P")
        self.assertEqual(self.one("YR92,MR113","75kΩ","R0201")["ERP_ID"],"R.0201.75K.1P")
        self.assertFalse(self.one("YR92,YC113","75kΩ","R0402")["ERP_ID"])
        self.assertTrue(self.one("U6","LM4871N","PDIP-8_L9.5-W6.4-P2.54-LS7.6-BL")["ERP_ID"])
        self.assertFalse(self.one("U6","LM4871N","SOIC-8")["ERP_ID"])
