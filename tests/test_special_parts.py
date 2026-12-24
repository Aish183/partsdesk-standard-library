"""Ceilings are a catalog self-check, not independent field accuracy."""
import sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import normalize_design as n


def explicit(m):
    cat=m['品种简称']
    props={"Value":m["Value"],"封装":m["封装尺寸"],"器件类型":cat,
           "位号":("C1" if cat in n.design_special.POLAR else "FB1" if cat=="FB" else
                 "Y1" if cat in {"XTAL","OSC"} else "L1")}
    for key,(label,unit) in {
        "cl_pf":("CL","pF"),"ppm":("常温频差","ppm"),"volt_v":("额定电压","V"),
        "tol_pct":("精度","%"),"temp_c":("耐温","°C"),"isat_a":("Isat","A"),
        "irms_a":("Irms","A"),"current_a":("额定电流","A"),"freq_hz":("测试频率","Hz")
    }.items():
        if key in m["params"] and (key!="freq_hz" or cat=="FB"):
            props[label]=f"{m['params'][key]:g}{unit}"
    return props


class TestSpecial(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lib=n.catalog()

    def solve(self, ref, v, p, **extras):
        r=n.row_from(dict(位号=ref,Value=v,封装=p,**extras),1)
        return n.normalize([r], self.lib)[1][0]

    def test_all_explicit_and_reimport(self):
        passed=0
        for sku,m in self.lib.items():
            if m['品种简称'] not in (n.design_special.POLAR | n.design_special.COILS | {'OSC','XTAL','FB'}) or m.get('design_mode')=='MODEL':continue
            with self.subTest(sku=sku):
                props=explicit(m)
                first,audit,_=n.normalize([n.row_from(props,1)],self.lib)
                self.assertEqual(audit[0]['ERP_ID'],sku,audit[0]['待核原因'])
                second=n.normalize([n.row_from(first[0],1)],self.lib)[0]
                self.assertEqual(first,second)
                passed+=1
        self.assertEqual(passed,sum(m["品种简称"] in n.design_special.POLAR | n.design_special.COILS | {"OSC","XTAL","FB"} and m.get("design_mode")!="MODEL" for m in self.lib.values()))
        self.assertGreaterEqual(passed,116)

    def test_coils(self):
        pkg="IND-SMD_L4.0-W4.0"
        self.assertTrue(self.solve("L1","2.2uH Isat≥3.5A ±20%",pkg)['ERP_ID'])
        for v in ["2.2uH","2.2uH Irms3.5A 20%","2.2uH Isat4A 20%","2.2uH Isat3.5A 20% Irms2A"]:
            self.assertFalse(self.solve("L1",v,pkg)['ERP_ID'])
        self.assertFalse(self.solve("L1","4.7uH Isat2.5A 20%",pkg+"_LQH44PN2R2MP0L")['ERP_ID'])
        self.assertTrue(self.solve("FB1","600Ω@100MHz 1A","FB0603")['ERP_ID'])
        self.assertFalse(self.solve("FB1","600Ω@10MHz 1A","FB0603")['ERP_ID'])
        self.assertFalse(self.solve("FB1","600Ω","FB0603")['ERP_ID'])
        self.assertFalse(self.solve("L1","BLM18PG121SN1D","L0402")['ERP_ID'])
        self.assertTrue(self.solve("L1","BLM18PG121SN1D","L0603")['ERP_ID'])

    def test_clock(self):
        pkg="CRYSTAL-SMD_4P-L3.2-W2.5-BL"
        self.assertTrue(self.solve("Y1","12 MHz / CL 9pF ±10ppm",pkg)['ERP_ID'])
        for value in ["12MHz","12MHz CL9pF","12MHz CL10pF ±10ppm","12MHz 3.3V"]:
            self.assertFalse(self.solve("Y1",value,pkg)['ERP_ID'])
        self.assertFalse(self.solve("Y1","12MHz CL9pF 10ppm",pkg.replace("4P","2P"))['ERP_ID'])
        self.assertFalse(self.solve("Y1","12MHz CL9pF 10ppm",pkg,CL="20pF")['ERP_ID'])
        self.assertTrue(self.solve("Y1","12MHz 3.3V",pkg.replace("CRYSTAL","OSC"))['ERP_ID'])

    def test_polar(self):
        self.assertTrue(self.solve('C1','470uF 35V 20% 105°C','D10xL10.2mm',器件类型='贴片铝电解')['ERP_ID'])
        self.assertFalse(self.solve('C1','470uF 35V 20% 105°C','D10xL10.2mm',器件类型='直插铝电解')['ERP_ID'])
        self.assertFalse(self.solve('C1','470uF 35V','CAP-TH_BD10.0-P5.00-D0.6-FD_2')['ERP_ID'])
        self.assertFalse(self.solve('C1','10uF','0805',器件类型='极性电容')['ERP_ID'])
        self.assertFalse(self.solve('C1','10uF','0805',极性='有极性')['ERP_ID'])
