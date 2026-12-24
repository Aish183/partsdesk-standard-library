import csv
import json
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from catalog_io import catalog, export
import design_defaults
import normalize_design as n


class CatalogTests(unittest.TestCase):
    def test_export(self):
        lib = catalog()
        design_defaults.check_caps(design_defaults.DEFAULT_CAPS, lib)
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "export"
            export(lib, out)
            with (out / "parts.csv").open(encoding="utf-8-sig") as f:
                csv_rows = list(csv.DictReader(f))
            self.assertEqual(len(csv_rows), len(lib))
            self.assertEqual({r["ERP_ID"] for r in csv_rows}, set(lib))
            with closing(sqlite3.connect(out / "parts.sqlite3")) as db:
                self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
                self.assertEqual(dict(db.execute("SELECT ERP_ID,规格型号 FROM materials")),
                                 {k: r["规格型号"] for k, r in lib.items()})
            with self.assertRaises(FileExistsError):
                export(lib, out)

    def test_invalid(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sample = catalog()["R.0402.10K.1P"]
            for bad in [[sample, sample], [dict(sample, params={})],
                        [dict(sample, supplier="invalid")], [dict(sample, BOM分组="C")],
                        [dict(sample, ERP_ID="=INVALID")]]:
                (root / "R.jsonl").write_text("\n".join(map(json.dumps, bad)), encoding="utf-8")
                with self.assertRaises(ValueError):
                    catalog(root)

    def test_demo(self):
        rows, _ = n.read_input(ROOT / "examples/demo.csv")
        groups, audit, _ = n.normalize(rows, catalog())
        self.assertEqual(audit[0]["ERP_ID"], "R.0402.47K.1P")
        self.assertEqual(sum(r["实装数量"] for r in groups), 4)
        self.assertEqual({r["位号"] for r in audit if not r["ERP_ID"]}, {"C2"})

    def test_native_tsv(self):
        rows, _ = n.bom.parse_bom_bytes("Designator\tValue\tFootprint\nR1\t10k\tR0402\n".encode("utf-16"), design_mode=True)
        self.assertEqual(n.normalize(rows, catalog())[1][0]["ERP_ID"], "R.0402.10K.1P")

    def test_prefixed_package(self):
        def check(fp):
            row = n.row_from({"Designator":"R1","Value":"10k","Footprint":fp},1)
            return n.normalize([row], catalog())[1][0]["ERP_ID"]
        self.assertEqual(check("LAB_R0402_NS"), "R.0402.10K.1P")
        self.assertEqual(check("LAB_R0201_NS"), "R.0201.10K.1P")
        for fp in ("LAB_C0402_NS","LAB_R01005_NS","LAB_R0402_ARRAY","LAB_R0402_NS_0805"):
            self.assertFalse(check(fp))
