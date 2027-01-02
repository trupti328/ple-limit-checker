"""Checks the helpers against worked values from outside this code."""
import json, math, os, pathlib, subprocess, sys, tempfile, unittest, zipfile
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
        vd, pct = lk.voltage_drop(100, 200, lk.R_CU["1"], 0, 1, 480)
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

    def test_audit(self):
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
            with zipfile.ZipFile(z, "w") as f:
                f.writestr("in/x.json", "{")
                f.writestr("basis.md", "Load: TBD")
            bad, notes = lk.audit(z)
            self.assertTrue(any("in/x.json" in b for b in bad))
            self.assertTrue(any("basis.md" in n and "placeholder" in n for n in notes))

    def test_intake_and_sources(self):
        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as store:
            def put(name, text):
                os.makedirs(os.path.dirname(os.path.join(d, name)), exist_ok=True)
                with open(os.path.join(d, name), "w") as f:
                    f.write(text)
            put("criteria/design criteria.md", "Document No: DC-101  Rev 3  2026-04-02\nClearance shall be at least\n50 mm to"
                " any pipe. Walls are grey. The feeder drop must not exceed 3%.")
            put("superseded/design criteria old.md", "Clearance shall be at least 40 mm to any pipe.")
            put("memo.txt", "DRAFT, not for construction.\nThe drop must not exceed 5%.")
            put("plan.png", "x")
            docs, rules = lk.intake([d], store)
            by = {os.path.basename(x["path"]): x for x in docs}
            first = by["design criteria.md"]
            self.assertEqual((first["number"], first["revision"], first["date"]), ("DC-101", "3", "2026-04-02"))
            self.assertEqual(first["flags"], [])
            self.assertTrue(by["design criteria old.md"]["flags"] and by["memo.txt"]["flags"])
            self.assertEqual(by["plan.png"]["look"], ["whole"])
            said = [r[2] for r in rules]
            self.assertIn("Clearance shall be at least 50 mm to any pipe.", said)
            self.assertFalse(any("grey" in s for s in said))
            view = lk.overview(docs, rules, store)
            self.assertIn("LOOK AT whole", view)
            self.assertIn("must not exceed 3%", view)
            self.assertLess(len(lk.overview(docs, rules * 2000, store, 6000)), 7000)
            check = lambda *a: lk.source_check(store, *a)
            self.assertEqual(check("design criteria.md", "shall be at least 50 mm", "50")[0], "ok")
            self.assertEqual(check("DC-101", "must not exceed 3%", "3")[0], "ok")
            self.assertEqual(check("design criteria.md", "shall be at least 50 mm", "75")[0], "missing")
            self.assertEqual(check("design criteria.md", "shall be at least 90 mm")[0], "missing")
            self.assertEqual(check("no such file.pdf", "x")[0], "missing")
            self.assertIn("warning", check("memo.txt", "must not exceed 5%", "5")[1])

    def test_map_follows_the_question(self):
        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as store:
            def put(name, text):
                os.makedirs(os.path.dirname(os.path.join(d, name)), exist_ok=True)
                with open(os.path.join(d, name), "w") as f:
                    f.write(text)
            for n in range(30):
                put("site/note%02d.md" % n, "# Paint and fence notes, part %d\nThe fence must be at least %d.5 m high and the paint must not exceed 3 coats." % (n, n))
            put("std/a1.md", "# Relay trip settings\nDocument No: STD-014\nRevision: C\nDate: 2026-08-01\nThe inverter shall trip within 2.0 seconds.")
            put("std/old/a1.md", "# Relay trip settings\nDocument No: STD-014\nRevision: B\nDate: 2024-02-10\nSUPERSEDED\nThe inverter shall trip within 5.0 seconds.")
            put("mail/x7.eml", "From: a@b\nSubject: Inverter 2 witness result\n\nThe inverter tripped in 4.1 seconds.")
            docs, rules = lk.intake([d], store)
            question = "Read the project files and say whether the inverter relay test passed. Save the report in /app/output/paint/memo.md."
            view = lk.overview(docs, rules, store, 5000, question)
            near, _, rest = view.partition("FILES (")
            self.assertIn("std/a1.md: ", near)
            self.assertIn("mail/x7.eml: ", near)
            self.assertIn("std/old/a1.md  !! may be out of date", near)
            self.assertNotIn("note", near)  # 'paint' is only in the path of the output file
            self.assertIn("STD-014: ", near)
            self.assertIn("revision B, date 2024-02-10", near)
            self.assertIn("Inverter 2 witness result", rest)  # what a file with an empty name is about
            self.assertIn("shall trip within 2.0 seconds", rest)
            self.assertLess(len(view), 6000)
            # with little room, the rule that the question is about is the one that stays
            small = lk.overview(docs, rules, store, 9000, question).rpartition("RULE SENTENCES")[2]
            self.assertIn("trip within 2.0", small)
            plain = lk.overview(docs, rules, store)
            self.assertNotIn("NEAREST", plain)
            self.assertIn("FILES (33)", plain)

    def test_map_of_nothing(self):
        with tempfile.TemporaryDirectory() as store:
            self.assertIn("FILES (0)", lk.overview([], [], store, question="Size the cable."))

    # ------------------------------------------- published worked examples (see the engineering study)
    def test_electrical_examples(self):
        w = lk.pull_weight_factor(1.60, 5.07)
        self.near(w, 1.283, 1e-3)  # EC&M, three 500 kcmil cables in a 5 in conduit
        self.near(lk.pull([("bend", 90)], 0, 0.5, 1.0, 1.0)[0], 2.193, 1e-3)
        up, back = lk.pull_both([("slope", 100, 30), ("bend", 90)], 2, 0.3)
        self.assertGreater(up[-1], back[-1])
        self.near(lk.sidewall(900, 3, 1.2, 3, True), 1.6 * 900 / 9)
        self.near(lk.conduit_fill([1, 1, 1], 3), 33.333, 1e-4)
        self.near(lk.transformer_fault(1500, 480, 5.75 + lk.source_z_pct(1500, 13.2 * math.sqrt(3) * 6740)), 26835, 1e-3)  # IAEI
        self.near(lk.ampacity("3", "cu", 90) * 0.91 * lk.bundle_factor(6), 83.72)  # IAEI
        self.assertEqual(lk.next_ocpd(156.33), 175)  # ELEK
        self.near(lk.fault_at_end(1000, 1e-9, 1, 480), 1000)
        self.near(lk.light_level(1, 6300, 0.48, 0.78, 1), 2358.7, 1e-4)  # Cornell
        self.assertEqual(lk.lights_needed(100, 600, 6300, 0.48, 0.78), 26)
        self.near(lk.room_cavity_ratio(30, 20, 7), 2.9167, 1e-3)
        self.near(lk.generator_dip(0.15, 500, 500), 0.15 / 1.15)
        one = lk.buried_rise((0, 1), [(0.2, 1, 30)], 0.9)
        self.near(lk.buried_rise((0, 1), [(0.2, 1, 30), (-0.2, 1, 30)], 0.9), 2 * one)
        self.assertGreater(one, lk.buried_rise((0, 1), [(0.4, 1, 30)], 0.9))

    def test_reviewed_rules(self):
        """The points that an outside review of the design raised, each against a published example or table."""
        r, x = lk.RX_CU_STEEL["12"]
        vd, pct = lk.voltage_drop(14, 200, r, x, 0.85, 480)  # PDHonline E426, 10 hp motor
        self.near(vd, 8.418, 1e-3)
        self.near(pct, 1.754, 1e-3)
        with self.assertRaises(TypeError):
            lk.voltage_drop(14, 200, r)  # reactance and power factor must be given
        self.assertEqual(lk.terminal_ampacity("6", 60), 55)  # 60 C column at 100 A or less
        self.assertEqual(lk.terminal_ampacity("6", 60, listed_75=True), 65)
        self.assertEqual(lk.terminal_ampacity("1/0", 150), 150)
        self.assertEqual((lk.small_wire_limit("12"), lk.small_wire_limit(10, "al"), lk.small_wire_limit("8")), (20, 25, None))
        self.near(lk.wall_anchor_force(48, 1.0, 50), 28.8)  # Structure magazine, Aug 2018
        self.near(lk.wall_anchor_force(48, 0.2, 50), 14.4)  # the floor governs under SDS 0.5
        self.near(lk.wall_anchor_force(48, 1.0, 300), 0.4 * 2 * 48)
        step = lk.drift_at_step(30, 37, 25, 13.8)  # SkyCiv, Madison
        self.near(step["height"], 2.1, 0.01)
        self.near(step["width"], 8.4, 0.01)
        self.assertEqual(step["governs"], "leeward")
        self.near(lk.drift_at_step(30, 25, 600, 50)["height"], 0.75 * lk.snow_drift(30, 600)[0])
        low = lk.drift_at_step(30, 400, 25, 2.0)
        self.assertEqual((low["height"], low["width"]), (2.0, 16.0))
        self.near(lk.snow_drift(300, 100)[3], 30)  # the density cap
        self.near(lk.punching_demand(203514, 76264 * 12, 24, 24, 7.625), 246, 3e-3)  # RISA TN192
        self.near(lk.punching_demand(203514, 0, 24, 24, 7.625), 211, 1e-3)
        self.near(lk.lrfd(d=10, l=50, w=20)["1.2D+W+L+small roof"], 12 + 20 + 50)

    def test_check_with_the_file_hidden(self):
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "answer.json")
            with open(out, "w") as f:
                f.write('{"v": 1}')
            with zipfile.ZipFile(os.path.join(d, "pack.zip"), "w") as z:
                z.write(out, "in/answer.json")

            def ghost(program, *hidden):
                p = os.path.join(d, "check.py")
                with open(p, "w") as f:
                    f.write(program)
                r = subprocess.run([sys.executable, lk.__file__, "ghost", p, *hidden], capture_output=True, text=True,
                                   env={**os.environ, "PYTHONPATH": os.path.dirname(lk.__file__)})
                return r.returncode, r.stdout
            honest = "import json\nv = json.load(open(%r))['v']\nprint('a PASS', v)" % out
            self.assertNotEqual(ghost(honest, out)[0], 0)
            self.assertEqual(ghost(honest, os.path.join(d, "pack.zip")), (0, "a PASS 1\n"))  # reads the working copy only
            self.assertEqual(ghost("print('a PASS')", out)[1], "a PASS\n")
            inside = "import limitkit as lk, json\nf = lk.unpack(%r)\nprint('a PASS', open(f['in/answer.json']).read())"
            self.assertNotEqual(ghost(inside % os.path.join(d, "pack.zip"), os.path.join(d, "pack.zip"))[0], 0)
            self.assertNotEqual(ghost("import subprocess\nsubprocess.check_output(['cat', %r])\nprint('a PASS')" % out, out)[0], 0)
            seen = "import os\nprint('a', 'PASS' if os.path.exists(%r) else 'FAIL')" % out  # as a C library would look
            self.assertEqual(ghost(seen, out)[1], "a FAIL\n")
            self.assertEqual(lk.shown(out, '"v": 1')[0], "ok")
            self.assertEqual(lk.shown(os.path.join(d, "pack.zip"), '"v": 1')[0], "ok")
            self.assertEqual(lk.shown(out, "v is 2 today")[0], "missing")
            self.assertEqual(lk.shown(os.path.join(d, "none.txt"), "x")[0], "missing")

    def test_mechanical_examples(self):
        self.near(lk.gpm_velocity(1545, 12.0), 4.38, 0.01)  # Open Compute, 12 in pipe
        self.near(lk.gpm_for(lk.gpm_velocity(77, 4.026), 4.026), 77)
        self.near(lk.sat_pressure(20), 2339, 1e-3)
        self.near(lk.humidity_ratio(30, 0.5), 0.01331, 2e-3)
        self.near(lk.humidity_ratio(20, wet_bulb_c=20), lk.humidity_ratio(20, 1.0), 1e-3)
        for rate, years, factor in ((0.03, 25, 17.413), (0.03, 10, 8.530)):
            self.near(lk.upv(rate, years), factor, 1e-4)
        self.near(lk.upv(0.03, 20, 0.03), 20)
        b3, m3 = lk.tower_water(100, 3)
        b6, m6 = lk.tower_water(100, 6)
        self.near(1 - m6 / m3, 0.20)
        self.near(1 - b6 / b3, 0.60)
        phs = lk.saturation_ph(320, 25, 150, 34)
        self.near(lk.ryznar(7.5, phs), 7.5 - 2 * lk.lsi(7.5, phs))
        self.near(lk.fire_diameter(1000), 0.96, 5e-3)
        self.near(lk.puffing_hz(1), 1.5)

    def test_structural_examples(self):
        self.near(lk.diaphragm_sag(0.02, 2400, 1440, 54), 0.185, 2e-3)  # Vulcraft, shear part, kip and inch
        self.near(lk.diaphragm_sag(0.02, 2400, 1440, 54, 29000 * 801000), 0.557, 2e-3)
        self.near(1 / lk.pier_stiffness(12, 50, 1, 1), 0.7753, 1e-4)  # Walla Walla University
        hd, pd, width, density = lk.snow_drift(20, 175)
        self.near(hd, 4.12, 3e-3)  # FEMA
        self.near(pd, 68.4, 3e-3)
        for w2, change in ((0.25, 0.6), (0.45, 0.9), (0.65, 1.25)):  # Structure magazine: change against 7-16
            self.near(lk.snow_drift(30, 100, "7-22", w2)[0] / lk.snow_drift(30, 100)[0], change, 0.1)
        self.near(lk.punching_stress(4000, 25.5, 198), 253, 1e-3)  # ACI
        self.assertLess(lk.punching_stress(4000, 25.5, 198, size_effect=True), 253)
        w = 199 / (0.2 * 1.2)  # NEHRP example: floor and cap of the roof force
        self.near(lk.floor_force([0], [w], 0, 1.2), 199)
        self.near(lk.floor_force([1e6], [w], 0, 1.2), 397, 3e-3)

    def test_ground_examples(self):
        self.near(lk.footing_pressure(100, 6, 6, 1.0)[0], 2 * 100 / 36)
        self.assertEqual(lk.footing_pressure(100, 6, 6, 1.0)[1], 0)
        self.near(lk.footing_pressure(100, 6, 6, 1.5)[0], 4 * 100 / (3 * 6 * 3))
        self.near(lk.earth_coefficients(30)[0], 1 / 3)
        pier, soil = lk.pier_stress(5, 0.33, 15)
        self.near(0.33 * pier + 0.67 * soil, 5)
        self.near(lk.dry_density(134.4, 0.12), 120)
        self.near(lk.oversize_density(120, 0), 120)
        self.assertGreater(lk.oversize_density(120, 0.2), 120)
        self.near(lk.bearing_capacity(0, 1, 0, 2, 4, 30), 18.401 * (1 + 0.5 * math.tan(math.radians(30))), 1e-3)

    def test_schedule(self):
        plan = lk.schedule({"a": (3, []), "b": (2, ["a"]), "c": (6, [("a", "SS", 1)]), "d": (1, ["b", "c"])})
        self.assertEqual([plan[k]["start"] for k in "abcd"], [0, 3, 1, 7])
        self.assertEqual([plan[k]["float"] for k in "abcd"], [0, 2, 0, 0])
        self.assertEqual(lk.double_booked(plan, {"b": "crane", "c": "crane", "d": "crane"}), [("crane", "c", "b")])
        with self.assertRaises(ValueError):
            lk.schedule({"a": (1, ["b"]), "b": (1, ["a"])})

    def test_many_routes(self):
        run = dict(width=.4, height=.4, clearance=.1)
        nets = {"a": dict(start=(0, 5, 1), end=(10, 5, 1), **run), "b": dict(start=(5, 0, 1), end=(5, 10, 1), **run),
                "c": dict(start=(0, 5.2, 2), end=(10, 5.2, 2), kind="tray", **run)}
        room = ((0, 0, 0.2), (10, 10, 3))
        routes, total, lost = lk.route_many(nets, [((4, 3, 0), (4.5, 7, 1.6))], room)
        self.assertEqual(lost, [])
        boxes = {"%s#%d" % (n, i): lk.segment_box(p, q, .4, .4) for n, pts in routes.items() for i, (p, q) in enumerate(zip(pts, pts[1:]))}
        self.assertEqual(lk.clashes(boxes, {"wall": ((4, 3, 0), (4.5, 7, 1.6))}, 0.1), [])
        self.near(total, sum(lk.route_length(p) for p in routes.values()))


if __name__ == "__main__":
    unittest.main()
