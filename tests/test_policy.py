import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/"scripts"),str(ROOT/"eda")]
import normalize_design as n
import service
from test_eda_bridge import sample, UID


class Controls(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lib = n.catalog()

    def row(self, ref="R1", value="10k", package="R0402", sku="", **extra):
        return n.row_from(dict(Designator=ref,Value=value,Footprint=package,ERP_ID=sku,
                               规格型号=self.lib.get(sku,{}).get("规格型号",""),**extra),1)

    def solve(self, *rows, **options):
        return n.normalize(rows,self.lib,options=options)[1]

    def test_minimum(self):
        for profile, size in [("hand","0603"),("standard","0402"),("smt","0402"),
                              ("dense","0201"),("default","0402")]:
            self.assertIn("."+size+".", self.solve(self.row(package=""),profile=profile)[0]["ERP_ID"])
        denied = self.row(package="R0201",sku="R.0201.10K.1P")
        self.assertTrue(n.policy.conflict(self.solve(denied,profile="standard")[0]))
        self.assertTrue(self.solve(denied)[0]["ERP_ID"])
        self.assertTrue(n.policy.conflict(self.solve(self.row("U1","unknown","0201"),minimum="0402")[0]))

    def test_reuse(self):
        sku="R.0603.10K.1P"
        old=self.row(package="R0603",sku=sku)
        free=self.row("R2",package="")
        for seq in [(old,free),(free,old)]:
            audit=self.solve(*seq)
            self.assertEqual({r["ERP_ID"] for r in audit},{sku})
            self.assertTrue(any("复用项目" in r["说明"] for r in audit))
        for seed in [self.row(package="R0603",sku=sku,装配="DNP"),
                     self.row(package="R0603",sku=sku,value="47k")]:
            self.assertEqual(self.solve(seed,free)[1]["ERP_ID"],"R.0402.10K.1P")
        groups=n.normalize([old,free],self.lib)[0]
        self.assertEqual([(g["位号"],g["封装"]) for g in groups],[("R1,R2","R0603")])
        self.assertEqual(self.solve(old,free,reuse=False)[1]["ERP_ID"],"R.0402.10K.1P")
        self.assertEqual(self.solve(old,self.row("R2"))[1]["ERP_ID"],"R.0402.10K.1P")
        self.assertEqual(self.solve(self.row(package="R0201",sku="R.0201.10K.1P"),free)[1]["ERP_ID"],"R.0402.10K.1P")
        self.assertFalse(self.solve(dict(free,_id="part"))[0]["ERP_ID"])

    def test_forbidden(self):
        sku="R.0402.10K.1P"
        a=self.solve(self.row(sku=sku),blocked=[sku])[0]
        self.assertFalse(a["ERP_ID"])
        self.assertTrue(n.policy.conflict(a))
        self.assertFalse(self.solve(self.row("C1","100nF","C0402"),blocked=["C.0402.100N.16V.X7R.10P"])[0]["ERP_ID"])
        for options in [{"blocked":["unknown"]},{"minimum":"0603","preferred":"0402"},{"reuse":"no"}]:
            with self.assertRaises(ValueError):
                self.solve(self.row(),**options)

    def test_exact_label(self):
        self.assertEqual(self.solve(self.row(value="0402WGF1000TCE"))[0]["ERP_ID"],"R.0402.100R.1P")
        for val,fp in [("0402WGF1000TCE","R0603"),("0402WGF1000TCE 5%","R0402"),("0402WGF1000TCX","R0402")]:
            self.assertFalse(self.solve(self.row(value=val,package=fp))[0]["ERP_ID"])

    def test_offline(self):
        with tempfile.TemporaryDirectory() as tmp:
            f=Path(tmp)/"demo.csv"
            f.write_text("Designator,Value,Footprint\nR1,10k,R0201\nR2,10k,R0402\nQ1,2N7002,SOT23_125\n")
            f.with_suffix(".defaults.json").write_text('{"profile":"standard"}')
            d=Path(tmp)/"out"
            n.run(f,d)
            self.assertIn("R1",(d/"策略冲突.csv").read_text(encoding="utf-8-sig"))
            self.assertIn("Q.N.2N7002",(d/"待核检索.csv").read_text(encoding="utf-8-sig"))
            with (d/"设计BOM_部分已确认.csv").open(encoding="utf-8-sig") as stream:
                self.assertEqual([r["位号"] for r in csv.DictReader(stream)],["R2"])

    def test_editor_persistence(self):
        with tempfile.TemporaryDirectory() as tmp, patch.multiple(service,HOME=Path(tmp),OUT=Path(tmp)/"out"):
            p=service.profile_path(UID)
            p.parent.mkdir()
            p.write_text('{"minimum":"0805","blocked":["R.0402.100R.1P"]}')
            config=service.set_profile(UID,"standard")
            self.assertEqual(config["blocked"],["R.0402.100R.1P"])
            self.assertEqual(service.load_policy(UID,"0603",self.lib)["minimum"],"0603")
            other=service.load_policy("deadbeef","0201",self.lib)
            self.assertEqual(other["minimum"],"0201")
            r=service.plan(sample(footprint="R0201"),UID,"0201","preview")
            self.assertFalse(r["items"][0]["patch"])
            self.assertIn("冲突 1 行",r["summary"])
            self.assertEqual(json.loads((Path(r["folder"])/"生效策略.json").read_text(encoding="utf-8")),config)
