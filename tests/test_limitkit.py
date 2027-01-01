"""Checks the helpers against worked values from outside this code."""
import json, math, os, pathlib, sys, tempfile, unittest, zipfile
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "container"))
import limitkit as lk


class Kit(unittest.TestCase):
    def near(self, a, b, rel=1e-3):
        self.assertTrue(math.isclose(a, b, rel_tol=rel), "%s is not %s" % (a, b))

    def test_units(self):
        self.near(lk.conv(1, "ksf", "psf"), 1000)
        self.near(lk.conv(100, "gpm", "L/s"), 6.309)
        self.near(lk.conv(1, "ton", "Btu/h"), 12000)
        self.near(lk.conv(1, "mgd", "gpm"), 694.44)
        self.near(lk.f_to_c(212), 100)
        self.near(lk.f_diff_to_c(18), 10)
        with self.assertRaises(ValueError):
            lk.conv(1, "psi", "ft")

    def test_electrical(self):
        self.near(lk.amps(1000, 480), 1202.8)
        self.assertEqual(lk.ampacity("500"), 380)
        self.assertEqual(lk.ampacity("4/0", "al"), 180)
        self.near(lk.ambient_factor(40, 75), 0.882, 2e-3)  # the code table prints 0.88
        self.near(lk.ambient_factor(40, 90), 0.913, 2e-3)  # and 0.91
        self.near(lk.transformer_fault(1000, 480, 5.75), 20919)
        vd, pct = lk.voltage_drop(100, 200, lk.R_CU["1"], volts=480)
        self.near(vd, math.sqrt(3) * 100 * 0.2 * 0.154)
        self.near(pct, vd / 4.8)
        for k, row in lk.AMPACITY.items():
            row = [x for x in row if x]
            self.assertEqual(row, sorted(row), k)

    def test_fluids(self):
        rho, mu = lk.water(20)
        self.near(rho, 998.2)
        self.near(mu, 1.002e-3, 5e-3)
        self.near(lk.friction(1e5, 1e-4), 0.0185, 5e-3)  # Moody chart
        self.near(lk.friction(1000, 0), 0.064)
        self.near(lk.heat_gpm(12000, 10), 2.4)
        self.near(lk.tower_water(100, 5)[0], 25)
        self.near(lk.tower_water(100, 5)[1], 125)
        self.near(lk.tower_water(100, 5, 1)[1], 125)

    def test_money(self):
        self.near(lk.present_value(1, 0.03, 25), 17.413)
        self.near(lk.single_pv(1000, 0.03, 15), 641.86)
        self.near(lk.present_value(100, 0.05, 2, growth=0.05), 200)

    def test_structural(self):
        self.near(max(lk.lrfd(d=20, l=50).values()), 104)
        self.near(lk.lrfd(d=20, s=30)["1.2D+big roof+L"], 72)
        self.near(lk.lrfd(d=20, s=48, edition="7-22")["1.2D+big roof+L"], 72)
        self.near(lk.asd(d=10, w=-30)["0.6D+0.6W"], -12)
        d = lk.diaphragm(300, 200, 100)
        self.near(d["reaction"], 30000)
        self.near(d["unit_shear"], 300)
        self.near(d["chord"], 15000)
        walls = [dict(name="A", x=0, y=0, k=1, dir="y"), dict(name="B", x=100, y=0, k=1, dir="y")]
        s = lk.rigid_shares(100, walls, 60, 0)
        self.near(s["A"], 40)
        self.near(s["B"], 60)
        walls += [dict(name="C", x=0, y=0, k=1, dir="x"), dict(name="D", x=0, y=50, k=1, dir="x")]
        s = lk.rigid_shares(100, walls, 60, 0)
        self.near(s["A"] + s["B"], 100)
        self.assertAlmostEqual(s["C"] + s["D"], 0)
        # moments about the corner balance: wall forces against the load
        self.near(s["B"] * 100 - s["D"] * 50, 100 * 60)
        self.near(lk.tank_shell_1ft(100, 40, 1, 23200), 0.43707)

    def test_ground_and_water(self):
        nc, nq, ng = lk.bearing_factors(30)
        self.near(nc, 30.14); self.near(nq, 18.40); self.near(ng, 22.40)
        self.near(lk.bearing_factors(0)[0], 5.14)
        self.near(lk.stress_2to1(4, 10, 10, 10), 1)
        whole = lk.consolidation(120, 1.0, 0.3, 0.05, 1.0, 3.0, 2.0)
        self.near(whole, 60 * (0.05 * math.log10(2) + 0.3 * math.log10(2)))
        self.near(lk.manning(0.013, math.pi, 2 * math.pi, 0.01), 22.62, 2e-3)  # 24 in full pipe

    def test_choice(self):
        opts = lk.grid(size=[4, 6, 8], sets=[1, 2])
        best, tried, total = lk.best_feasible(opts, lambda o: o["size"] * o["sets"], [lambda o: o["size"] * o["sets"] > 6])
        self.assertEqual((best["size"] * best["sets"], total), (8, 6))
        self.assertEqual(lk.best_feasible([1, 2], lambda o: o, [lambda o: False])[0], None)
        self.assertEqual(lk.interpolate(1.5, [1, 2], [10, 20]), 15)
        with self.assertRaises(ValueError):
            lk.interpolate(3, [1, 2], [10, 20])

    def test_route(self):
        wall = ((4, -5, -5), (5, 5, 5))
        args = dict(width=0.4, height=0.4, clearance=0.1, bounds=((-10, -10, -10), (20, 20, 20)))
        path = lk.route((0, 0, 0), (10, 0, 0), [wall], **args)
        boxes = {"r#%d" % i: lk.segment_box(a, b, 0.4, 0.4) for i, (a, b) in enumerate(zip(path, path[1:]))}
        self.assertEqual(lk.clashes(boxes, {"wall": wall}, 0.1), [])
        length = sum(sum(abs(x - y) for x, y in zip(a, b)) for a, b in zip(path, path[1:]))
        self.near(length, 10 + 2 * 5.3)
        sealed = ((4, -50, -50), (5, 50, 50))
        self.assertIsNone(lk.route((0, 0, 0), (10, 0, 0), [sealed], **args))
        self.assertEqual(lk.route((0, 0, 0), (3, 0, 0), [], **args), [(0, 0, 0), (3, 0, 0)])
        self.near(lk.box_gap(((0, 0, 0), (1, 1, 1)), ((2, 0, 0), (3, 1, 1))), 1)
        self.assertLess(lk.box_gap(((0, 0, 0), (1, 1, 1)), ((.5, 0, 0), (3, 1, 1))), 0)

    def test_audit_and_recon(self):
        with tempfile.TemporaryDirectory() as d:
            def put(name, text):
                with open(os.path.join(d, name), "w") as f:
                    f.write(text)
                return os.path.join(d, name)
            self.assertEqual(lk.audit(put("a.json", '{"x": 1}')), ([], []))
            self.assertTrue(lk.audit(put("b.json", '{"x": NaN}'))[0])
            self.assertTrue(lk.audit(put("c.json", '{'))[0])
            self.assertTrue(lk.audit(put("d.csv", 'a,b\n1,nan\n'))[0])
            self.assertTrue(lk.audit(put("e.py", 'def'))[0])
            self.assertTrue(lk.audit(put("f.md", ''))[0])
            self.assertTrue(lk.audit(put("g.md", 'Load: [TBD]'))[1])
            self.assertTrue(lk.audit(os.path.join(d, "nothing.md"))[0])
            z = os.path.join(d, "h.zip")
            with zipfile.ZipFile(z, "w") as f:
                f.writestr("x.txt", "hi")
            self.assertEqual(lk.audit(z)[0], [])
            put("criteria.md", "Clearance shall be at least 50 mm. Cost must not exceed 9.")
            put("superseded_basis.txt", "This memo supersedes rev A.")
            text = lk.recon([d])
            self.assertIn("criteria.md", text.split("REQUIREMENT WORDS")[1])
            self.assertIn("suggests out of date", text)
            self.assertIn("supersedes rev A", text)


if __name__ == "__main__":
    unittest.main()
