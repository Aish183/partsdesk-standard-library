import csv
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import normalize_design as n


class SmtTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lib = n.catalog()

    def check(self, value, fp, ref="R1", minimum="0201"):
        r = n.row_from({"Designator":ref,"Value":value,"Footprint":fp},1)
        return n.normalize([r], self.lib, minimum)[1][0]

    def test_explicit(self):
        self.assertEqual(self.check("10k", "")["ERP_ID"], "R.0402.10K.1P")
        self.assertEqual(self.check("10k 0201", "")["ERP_ID"], "R.0201.10K.1P")
        self.assertEqual(self.check("100nF", "C0201_2","C1")["ERP_ID"], "C.0201.100N.10V.X5R.10P")
        self.assertEqual(self.check("100nF 16V 10% X5R","0201","C1")["ERP_ID"], "C.0201.100N.16V.X5R.10P")
        self.assertEqual(self.check("0Ω","R0201")["ERP_ID"], "R.0201.0R")
        for minimum in ("0402","0603","0805"):
            self.assertFalse(self.check("10k","R0201",minimum=minimum)["ERP_ID"])
        for fp in ("R01005","R0201_ARRAY","C0201","R0201_0805"):
            self.assertFalse(self.check("10k",fp)["ERP_ID"])
        self.assertFalse(self.check("100nF 50V","C0201","C1")["ERP_ID"])

    def test_smt_warning(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp)/"demo.csv"
            source.write_text("Designator,Value,Footprint\nR1,10k,R0201\nR2,10k/NC,R0201\nR3,10k,R0402\n",encoding="utf-8")
            dest = Path(tmp)/"out"
            summary = n.run(source, dest)
            self.assertIn("SMT",summary)
            with (dest/"设计BOM.csv").open(encoding="utf-8-sig") as f:
                items = {r["位号"]:r for r in csv.DictReader(f)}
            self.assertIn("SMT",items["R1"]["工艺提示"])
            self.assertEqual(items["R2"]["实装数量"],"0")
            for ref in ("R2","R3"):
                self.assertFalse(items[ref]["工艺提示"])

    def test_full_0201_roundtrip(self):
        for part in self.lib.values():
            if part["封装尺寸"]!="0201":
                continue
            ref={"C":"C1","R":"R1","RZ":"R1","FB":"FB1"}[part["品种简称"]]
            row=n.row_from(dict(Designator=ref,Value=part["Value"],Footprint="0201",
                                ERP_ID=part["ERP_ID"],规格型号=part["规格型号"]),1)
            audit=n.normalize([row],self.lib)[1][0]
            self.assertEqual(audit["处理"],"一致",audit)
            self.assertIn("SMT",audit["工艺提示"])
