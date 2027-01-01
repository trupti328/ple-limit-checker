"""limitkit: small engineering helpers that run inside the task container.

Standard library only; ifcopenshell, openpyxl, docx, ezdxf and fitz are used when
the container has them. Every function takes plain numbers in the units its
docstring names. Project documents always win over the tables in this file.

    import sys; sys.path.insert(0, "/tmp/limitbook")
    import limitkit as lk

Command line:
    python3 limitkit.py recon DIR...      map of the project files
    python3 limitkit.py audit FILE...     can each deliverable be opened and read
    python3 limitkit.py page FILE N OUT   render one page or sheet as a PNG
"""
import csv
import heapq
import io
import itertools
import json
import math
import os
import re
import sys
import zipfile

# ------------------------------------------------------------------ units
_UNITS = {
    # length, base m
    "m": ("L", 1.0), "mm": ("L", 1e-3), "cm": ("L", 1e-2), "km": ("L", 1e3),
    "in": ("L", 0.0254), "ft": ("L", 0.3048), "yd": ("L", 0.9144), "mi": ("L", 1609.344),
    # area, base m2
    "m2": ("A", 1.0), "mm2": ("A", 1e-6), "in2": ("A", 0.0254 ** 2), "ft2": ("A", 0.3048 ** 2),
    "acre": ("A", 4046.8564224), "ha": ("A", 1e4),
    # volume, base m3
    "m3": ("V", 1.0), "L": ("V", 1e-3), "gal": ("V", 3.785411784e-3), "ft3": ("V", 0.3048 ** 3),
    "yd3": ("V", 0.9144 ** 3), "kgal": ("V", 3.785411784),
    # flow, base m3/s
    "m3/s": ("Q", 1.0), "L/s": ("Q", 1e-3), "m3/h": ("Q", 1 / 3600.0), "gpm": ("Q", 3.785411784e-3 / 60),
    "cfs": ("Q", 0.3048 ** 3), "cfm": ("Q", 0.3048 ** 3 / 60), "mgd": ("Q", 3785.411784 / 86400),
    # force, base N
    "N": ("F", 1.0), "kN": ("F", 1e3), "lbf": ("F", 4.4482216152605), "kip": ("F", 4448.2216152605),
    # pressure or stress, base Pa
    "Pa": ("P", 1.0), "kPa": ("P", 1e3), "MPa": ("P", 1e6), "bar": ("P", 1e5),
    "psi": ("P", 6894.757293168), "ksi": ("P", 6894757.293168), "psf": ("P", 47.88025898),
    "ksf": ("P", 47880.25898), "ftH2O": ("P", 2989.06692), "inH2O": ("P", 249.08891),
    # power, base W
    "W": ("W", 1.0), "kW": ("W", 1e3), "MW": ("W", 1e6), "hp": ("W", 745.6998715823),
    "Btu/h": ("W", 0.29307107), "ton": ("W", 3516.8528421), "kBtu/h": ("W", 293.07107),
    # mass, base kg
    "kg": ("M", 1.0), "lb": ("M", 0.45359237), "t": ("M", 1000.0), "ston": ("M", 907.18474),
}


def conv(value, src, dst):
    """Convert value between units of one kind. ton is a ton of cooling. Raises on a mixed kind."""
    a, b = _UNITS[src], _UNITS[dst]
    if a[0] != b[0]:
        raise ValueError("cannot convert %s to %s" % (src, dst))
    return value * a[1] / b[1]


def f_to_c(f):
    """Temperature reading, F to C. For a difference use f_diff_to_c."""
    return (f - 32.0) / 1.8


def c_to_f(c):
    return c * 1.8 + 32.0


def f_diff_to_c(df):
    """Temperature difference, F to C (no 32 offset)."""
    return df / 1.8


# ------------------------------------------------------------- limits, choice
def margin(value, limit, sense="<="):
    """Return (ok, margin): margin is the share of the limit left, negative when broken."""
    if sense not in ("<=", ">="):
        raise ValueError("sense is <= or >=")
    gap = (limit - value) if sense == "<=" else (value - limit)
    return gap >= -1e-9 * max(1.0, abs(limit)), gap / abs(limit) if limit else gap


def best_feasible(options, cost, limits):
    """Cheapest option that passes every limit.

    options: iterable; cost: option -> number; limits: list of option -> bool.
    Returns (best option or None, number tried, total options). Tries the cheapest first.
    """
    ranked = sorted(((cost(o), i, o) for i, o in enumerate(options)), key=lambda x: x[:2])
    for n, (_, _, opt) in enumerate(ranked, 1):
        if all(f(opt) for f in limits):
            return opt, n, len(ranked)
    return None, len(ranked), len(ranked)


def grid(**axes):
    """Every combination of the named lists, as dicts."""
    names = list(axes)
    for combo in itertools.product(*(axes[k] for k in names)):
        yield dict(zip(names, combo))


def interpolate(x, xs, ys):
    """Linear interpolation in ascending xs. Raises outside the table, never extrapolates."""
    if len(xs) != len(ys) or any(b <= a for a, b in zip(xs, xs[1:])):
        raise ValueError("xs must ascend and match ys")
    if x < xs[0] or x > xs[-1]:
        raise ValueError("%s is outside the table %s to %s" % (x, xs[0], xs[-1]))
    for i in range(len(xs) - 1):
        if x <= xs[i + 1]:
            return ys[i] + (ys[i + 1] - ys[i]) * (x - xs[i]) / (xs[i + 1] - xs[i])
    return ys[-1]


# --------------------------------------------------------------- electrical
SIZES = ["14", "12", "10", "8", "6", "4", "3", "2", "1", "1/0", "2/0", "3/0", "4/0",
         "250", "300", "350", "400", "500", "600", "750"]
# NEC Table 310.16, not more than three conductors in raceway, 30 C ambient, amperes
AMPACITY = {
    ("cu", 75): [20, 25, 35, 50, 65, 85, 100, 115, 130, 150, 175, 200, 230, 255, 285, 310, 335, 380, 420, 475],
    ("cu", 90): [25, 30, 40, 55, 75, 95, 115, 130, 145, 170, 195, 225, 260, 290, 320, 350, 380, 430, 475, 535],
    ("al", 75): [None, 20, 30, 40, 50, 65, 75, 90, 100, 120, 135, 155, 180, 205, 230, 250, 270, 310, 340, 385],
}
# NEC Chapter 9 Table 8, stranded uncoated copper, DC ohms per 1000 ft at 75 C
R_CU = dict(zip(SIZES, [3.14, 1.98, 1.24, 0.778, 0.491, 0.308, 0.245, 0.194, 0.154, 0.122, 0.0967,
                        0.0766, 0.0608, 0.0515, 0.0429, 0.0367, 0.0321, 0.0258, 0.0214, 0.0171]))


def ampacity(size, metal="cu", temp=75):
    """Table ampacity before any correction. size such as '4/0' or '500'."""
    value = AMPACITY[(metal, temp)][SIZES.index(str(size))]
    if value is None:
        raise ValueError("no table value")
    return value


def ambient_factor(ambient_c, rating_c, table_c=30.0):
    """NEC 310.15(B) equation: sqrt((Tc - Ta) / (Tc - Ttable))."""
    if ambient_c >= rating_c:
        return 0.0
    return math.sqrt((rating_c - ambient_c) / (rating_c - table_c))


def bundle_factor(n):
    """NEC Table 310.15(C)(1), n current-carrying conductors in a raceway."""
    for top, f in ((3, 1.0), (6, 0.8), (9, 0.7), (20, 0.5), (30, 0.45), (40, 0.4)):
        if n <= top:
            return f
    return 0.35


def amps(kva, volts_ll, phases=3):
    return kva * 1000.0 / (volts_ll * (math.sqrt(3) if phases == 3 else 1.0))


def voltage_drop(current, length_ft, r_per_kft, x_per_kft=0.0, pf=1.0, volts=480.0, phases=3, sets=1):
    """(volts dropped, percent). One-way length. Ohms per 1000 ft per conductor."""
    k = math.sqrt(3) if phases == 3 else 2.0
    sin = math.sqrt(max(0.0, 1 - pf * pf))
    vd = k * current * (length_ft / 1000.0) * (r_per_kft * pf + x_per_kft * sin) / sets
    return vd, 100.0 * vd / volts


def transformer_fault(kva, volts_ll, z_pct):
    """Secondary bolted three-phase fault, infinite bus, amperes."""
    return amps(kva, volts_ll) * 100.0 / z_pct


# --------------------------------------------------------- fluids, mechanical
def water(temp_c):
    """(density kg/m3, dynamic viscosity Pa s) for liquid water, 0 to 100 C."""
    if not 0 <= temp_c <= 100:
        raise ValueError("0 to 100 C only")
    rho = 1000 * (1 - (temp_c + 288.9414) * (temp_c - 3.9863) ** 2 / (508929.2 * (temp_c + 68.12963)))
    return rho, 2.414e-5 * 10 ** (247.8 / (temp_c + 273.15 - 140.0))


def velocity(q_m3s, d_m):
    return q_m3s / (math.pi * d_m ** 2 / 4)


def reynolds(v, d, rho, mu):
    return rho * v * d / mu


def friction(re_, rel_rough):
    """Darcy friction factor: 64/Re when laminar, Colebrook above 4000, and the larger in between."""
    if re_ <= 0:
        raise ValueError("Re must be positive")
    if re_ < 2300:
        return 64.0 / re_
    r = max(re_, 4000.0)
    x = -1.8 * math.log10((rel_rough / 3.7) ** 1.11 + 6.9 / r)
    for _ in range(50):
        x, old = -2 * math.log10(rel_rough / 3.7 + 2.51 * x / r), x
        if abs(x - old) < 1e-12:
            break
    f = 1 / x ** 2
    return f if re_ >= 4000 else max(f, 64.0 / re_)


def pipe_loss(q_m3s, d_m, length_m, rough_m=4.5e-5, k_minor=0.0, temp_c=20.0):
    """Darcy-Weisbach loss for water, Pa, straight pipe plus minor K."""
    rho, mu = water(temp_c)
    v = velocity(q_m3s, d_m)
    f = friction(reynolds(v, d_m, rho, mu), rough_m / d_m)
    return (f * length_m / d_m + k_minor) * rho * v * v / 2


def heat_gpm(btu_h, dt_f, factor=500.0):
    """Water flow, gpm, for a heat load and a temperature difference in F."""
    return btu_h / (factor * dt_f)


def tower_water(evap, cycles, drift=0.0):
    """(blowdown, makeup) in evap's units. Drift leaves with solids, so it counts toward blowdown."""
    if cycles <= 1:
        raise ValueError("cycles must be over 1")
    blow = max(0.0, evap / (cycles - 1) - drift)
    return blow, evap + blow + drift


def fan_law(power, flow_ratio, exponent=3.0):
    return power * flow_ratio ** exponent


def present_value(amount, rate, years, growth=0.0, first=1):
    """PV of a yearly amount, paid at the end of years first..years. growth and rate on one basis."""
    return sum(amount * (1 + growth) ** (t if growth else 0) / (1 + rate) ** t for t in range(first, years + 1))


def single_pv(amount, rate, year):
    return amount / (1 + rate) ** year


def tank_shell_1ft(d_ft, h_ft, sg, stress_psi, ca_in=0.0, e=1.0):
    """API one-foot method, inches: 2.6 D (H - 1) G / (S E) + CA."""
    return 2.6 * d_ft * (h_ft - 1) * sg / (stress_psi * e) + ca_in


def remaining_life(t_actual, t_required, rate):
    """Years of life left at a corrosion rate; 0 when already under."""
    return max(0.0, (t_actual - t_required) / rate)


# --------------------------------------------------------------- structural
def lrfd(d=0, l=0, lr=0, s=0, r=0, w=0, e=0, f1=0.5, edition="7-16"):
    """ASCE 7 basic strength combinations as a dict. f1 is 1.0 for heavy or public live load.

    edition "7-16" (snow 1.6 and 0.5, also 7-10) or "7-22" (strength-level snow, 1.0 and 0.3).
    """
    new = edition == "7-22"
    big = max(1.6 * lr, (1.0 if new else 1.6) * s, 1.6 * r)
    small = max(0.5 * lr, (0.3 if new else 0.5) * s, 0.5 * r)
    return {"1.4D": 1.4 * d, "1.2D+1.6L+small roof": 1.2 * d + 1.6 * l + small,
            "1.2D+big roof+L": 1.2 * d + big + f1 * l, "1.2D+big roof+0.5W": 1.2 * d + big + 0.5 * w,
            "1.2D+W+L+small roof": 1.2 * d + w + f1 * l + small,
            "1.2D+E+L+S": 1.2 * d + e + f1 * l + (0.15 if new else 0.2) * s,
            "0.9D+W": 0.9 * d + w, "0.9D-W": 0.9 * d - w, "0.9D+E": 0.9 * d + e, "0.9D-E": 0.9 * d - e}


def asd(d=0, l=0, lr=0, s=0, r=0, w=0, e=0, edition="7-16"):
    """ASCE 7 basic allowable combinations as a dict. In 7-22 snow is taken at 0.7."""
    s = 0.7 * s if edition == "7-22" else s
    roof = max(lr, s, r)
    return {"D": d, "D+L": d + l, "D+roof": d + roof, "D+0.75L+0.75roof": d + 0.75 * l + 0.75 * roof,
            "D+0.6W": d + 0.6 * w, "D+0.75L+0.45W+0.75roof": d + 0.75 * l + 0.45 * w + 0.75 * roof,
            "0.6D+0.6W": 0.6 * d + 0.6 * w, "0.6D-0.6W": 0.6 * d - 0.6 * w, "D+0.7E": d + 0.7 * e,
            "D+0.75L+0.525E+0.75S": d + 0.75 * l + 0.525 * e + 0.75 * s, "0.6D+0.7E": 0.6 * d + 0.7 * e,
            "0.6D-0.7E": 0.6 * d - 0.7 * e}


def beam_udl(w, span, ei=None):
    """Simple span, uniform load: (max moment, end shear, mid deflection or None). One unit system."""
    return w * span ** 2 / 8, w * span / 2, None if ei is None else 5 * w * span ** 4 / (384 * ei)


def diaphragm(w, span, depth):
    """Simple-span flexible diaphragm: end reaction, unit shear, chord force."""
    r = w * span / 2
    return {"reaction": r, "unit_shear": r / depth, "chord": w * span ** 2 / 8 / depth}


def rigid_shares(force, walls, load_x, load_y, axis="y"):
    """Rigid diaphragm: force to each wall, direct plus torsion.

    walls: dicts with name, x, y, k, dir ('x' or 'y' = the way it resists). The load acts along axis
    through (load_x, load_y). Returns {name: force}. Torsion that helps is kept; drop it if the code asks.
    """
    ky = [w for w in walls if w["dir"] == "y"]
    kx = [w for w in walls if w["dir"] == "x"]
    xr = sum(w["k"] * w["x"] for w in ky) / sum(w["k"] for w in ky) if ky else 0.0
    yr = sum(w["k"] * w["y"] for w in kx) / sum(w["k"] for w in kx) if kx else 0.0
    j = sum(w["k"] * (w["x"] - xr) ** 2 for w in ky) + sum(w["k"] * (w["y"] - yr) ** 2 for w in kx)
    t = force * (load_x - xr) if axis == "y" else -force * (load_y - yr)
    main = ky if axis == "y" else kx
    total = sum(w["k"] for w in main)
    out = {}
    for w in walls:
        direct = force * w["k"] / total if w in main else 0.0
        arm = (w["x"] - xr) if w["dir"] == "y" else -(w["y"] - yr)
        out[w["name"]] = direct + (t * w["k"] * arm / j if j else 0.0)
    return out


# -------------------------------------------------------- geotechnical, civil
def bearing_factors(phi_deg):
    """(Nc, Nq, Ngamma): Prandtl, Reissner and Vesic."""
    if phi_deg == 0:
        return math.pi + 2, 1.0, 0.0
    p = math.radians(phi_deg)
    nq = math.exp(math.pi * math.tan(p)) * math.tan(math.pi / 4 + p / 2) ** 2
    return (nq - 1) / math.tan(p), nq, 2 * (nq + 1) * math.tan(p)


def stress_2to1(q, b, l, z):
    """Added stress under a b by l footing at depth z below its base, 2:1 spread."""
    return q * b * l / ((b + z) * (l + z))


def consolidation(h, e0, cc, cr, p0, dp, pc):
    """Primary settlement of one layer in h's units, recompression then virgin."""
    p1 = p0 + dp
    if p1 <= pc:
        return cr * h / (1 + e0) * math.log10(p1 / p0)
    if p0 >= pc:
        return cc * h / (1 + e0) * math.log10(p1 / p0)
    return h / (1 + e0) * (cr * math.log10(pc / p0) + cc * math.log10(p1 / pc))


def rational_cfs(c, i_in_h, area_acre):
    return c * i_in_h * area_acre


def manning(n, area, perimeter, slope, us=True):
    """Flow, cfs with ft units or m3/s with m units."""
    return (1.486 if us else 1.0) / n * area * (area / perimeter) ** (2 / 3.0) * math.sqrt(slope)


def weir(c, length, head):
    """Broad or sharp crested weir, Q = C L H^1.5 in C's units."""
    return c * length * max(head, 0.0) ** 1.5


# --------------------------------------------------- sound, a sum on a log scale
def sum_db(levels):
    return 10 * math.log10(sum(10 ** (x / 10.0) for x in levels))


# ------------------------------------------------------------ boxes and routes
def box_gap(a, b):
    """Gap between boxes ((x0,y0,z0),(x1,y1,z1)); negative is the smallest overlap depth."""
    gaps = [max(a[0][i] - b[1][i], b[0][i] - a[1][i]) for i in range(3)]
    pos = [g for g in gaps if g > 0]
    return math.sqrt(sum(g * g for g in pos)) if pos else max(gaps)


def grow(box, by):
    """Box grown on every side by a number or by three numbers."""
    by = (by, by, by) if isinstance(by, (int, float)) else by
    return tuple(c - g for c, g in zip(box[0], by)), tuple(c + g for c, g in zip(box[1], by))


def segment_box(p, q, width, height):
    """Box of a straight axis-aligned run. width is across in plan (and both ways on a riser)."""
    lo, hi = [min(a, b) for a, b in zip(p, q)], [max(a, b) for a, b in zip(p, q)]
    axis = max(range(3), key=lambda i: hi[i] - lo[i])
    half = [width / 2.0, width / 2.0, height / 2.0]
    for i in range(3):
        if i != axis:
            lo[i] -= half[i]
            hi[i] += half[i]
    return tuple(lo), tuple(hi)


def clashes(runs, obstacles, clearance=0.0, tol=1e-6):
    """Pairs closer than clearance. runs, obstacles: {name: box}. Checks run to obstacle and run to run."""
    out, names = [], list(runs)
    for i, n in enumerate(names):
        for o, b in obstacles.items():
            if box_gap(runs[n], b) < clearance - tol:
                out.append((n, o, box_gap(runs[n], b)))
        for m in names[i + 1:]:
            if n.split("#")[0] != m.split("#")[0] and box_gap(runs[n], runs[m]) < clearance - tol:
                out.append((n, m, box_gap(runs[n], runs[m])))
    return out


def route(start, end, obstacles, width, height, clearance, bounds, bend_cost=1.0, max_nodes=400000):
    """Shortest axis-aligned route between two points that keeps clear of every box.

    obstacles: list of boxes. bounds: box the centre line must stay in. bend_cost: length one bend is worth.
    Returns the corner points, or None. Uses only lines through obstacle faces, so it stays exact and quick.
    """
    eps = 1e-6 * max(1.0, max(abs(c) for c in tuple(bounds[0]) + tuple(bounds[1])))
    grown = [grow(b, (width / 2.0 + clearance, width / 2.0 + clearance, height / 2.0 + clearance)) for b in obstacles]
    axes = []
    for i in range(3):
        vals = {start[i], end[i]}
        for lo, hi in grown:
            vals.update((lo[i], hi[i]))
        axes.append(sorted(v for v in vals if bounds[0][i] - eps <= v <= bounds[1][i] + eps))

    def blocked(p, q):
        for lo, hi in grown:
            if all(max(p[i], q[i]) > lo[i] + eps and min(p[i], q[i]) < hi[i] - eps for i in range(3)):
                return True
        return False

    s, t = tuple(axes[i].index(start[i]) for i in range(3)), tuple(axes[i].index(end[i]) for i in range(3))
    pt = lambda n: tuple(axes[i][n[i]] for i in range(3))
    h = lambda n: sum(abs(axes[i][n[i]] - end[i]) for i in range(3))
    heap, seen, back, count = [(h(s), 0.0, s, -1)], {}, {}, 0
    seen[(s, -1)] = 0.0
    memo = {}
    while heap:
        _, g, n, d = heapq.heappop(heap)
        if g > seen.get((n, d), math.inf) + eps:
            continue
        if n == t:
            path, key = [pt(n)], (n, d)
            while key in back:
                key = back[key]
                path.append(pt(key[0]))
            path.reverse()
            out = path[:1]
            for a, b, c in zip(path, path[1:], path[2:]):
                if sum(1 for i in range(3) if abs(a[i] - c[i]) > eps) > 1:
                    out.append(b)
            return out + path[-1:] if len(path) > 1 else path
        count += 1
        if count > max_nodes:
            return None
        for i in range(3):
            for step in (-1, 1):
                k = n[i] + step
                if not 0 <= k < len(axes[i]):
                    continue
                m = n[:i] + (k,) + n[i + 1:]
                edge = (min(n, m), max(n, m))
                if edge not in memo:
                    memo[edge] = blocked(pt(n), pt(m))
                if memo[edge]:
                    continue
                ng = g + abs(axes[i][k] - axes[i][n[i]]) + (bend_cost if d not in (-1, i) else 0.0)
                if ng < seen.get((m, i), math.inf) - eps:
                    seen[(m, i)] = ng
                    back[(m, i)] = (n, d)
                    heapq.heappush(heap, (ng + h(m), ng, m, i))
    return None


def ifc_boxes(path, types=("IfcProduct",)):
    """{GlobalId: (type, name, box)} in metres from an IFC file. Needs ifcopenshell.

    A box round a turned or sloping element is larger than the element itself.
    """
    import ifcopenshell
    import ifcopenshell.geom
    model, s, out = ifcopenshell.open(path), ifcopenshell.geom.settings(), {}
    try:
        s.set(s.USE_WORLD_COORDS, True)
    except AttributeError:
        s.set("use-world-coords", True)
    for kind in types:
        for el in model.by_type(kind):
            if not getattr(el, "Representation", None) or el.is_a("IfcOpeningElement"):
                continue
            try:
                v = ifcopenshell.geom.create_shape(s, el).geometry.verts
            except RuntimeError:
                continue
            xs, ys, zs = v[0::3], v[1::3], v[2::3]
            if xs:
                out[el.GlobalId] = (el.is_a(), el.Name, ((min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs))))
    return out


# ------------------------------------------------------------- reading files
def _xml_text(data):
    data = re.sub(rb"</w:p>|</a:p>|<w:br/>|</w:tr>", b"\n", data)
    text = re.sub(rb"<[^>]+>", b"", data).decode("utf-8", "replace")
    for a, b in (("&lt;", "<"), ("&gt;", ">"), ("&quot;", '"'), ("&apos;", "'"), ("&amp;", "&")):
        text = text.replace(a, b)
    return text


def text_of(path, limit=200000):
    """Best-effort text of a file. Empty when it holds none that can be read here."""
    ext = os.path.splitext(path)[1].lower()
    try:
        if ext == ".docx":
            with zipfile.ZipFile(path) as z:
                parts = [n for n in z.namelist() if re.match(r"word/(document|header\d*|footer\d*|footnotes)\.xml", n)]
                return "\n".join(_xml_text(z.read(n)) for n in sorted(parts))[:limit]
        if ext == ".pptx":
            with zipfile.ZipFile(path) as z:
                return "\n".join(_xml_text(z.read(n)) for n in sorted(z.namelist())
                                 if re.match(r"ppt/slides/slide\d+\.xml", n))[:limit]
        if ext in (".xlsx", ".xlsm"):
            import openpyxl
            wb, rows = openpyxl.load_workbook(path, data_only=True, read_only=True), []
            for ws in wb.worksheets:
                rows.append("## sheet %s" % ws.title)
                for row in ws.iter_rows(values_only=True):
                    if any(c is not None for c in row):
                        rows.append("\t".join("" if c is None else str(c) for c in row))
                    if sum(len(r) for r in rows[-50:]) > limit:
                        break
            return "\n".join(rows)[:limit]
        if ext == ".pdf":
            try:
                import fitz
                with fitz.open(path) as doc:
                    return "\n".join("## page %d\n%s" % (i + 1, p.get_text()) for i, p in enumerate(doc))[:limit]
            except ImportError:
                import subprocess
                return subprocess.run(["pdftotext", "-layout", path, "-"], capture_output=True,
                                      timeout=120).stdout.decode("utf-8", "replace")[:limit]
        with open(path, "rb") as f:
            data = f.read(limit * 2)
        return "" if b"\0" in data[:8192] else data.decode("utf-8", "replace")[:limit]
    except Exception as exc:  # a broken file must not stop the map
        return "[could not read: %s: %s]" % (type(exc).__name__, exc)


SKIP = {".git", "node_modules", "__pycache__", ".venv", "site-packages", ".cache"}
OLD = re.compile(r"supersed|cancel|obsolete|void|withdrawn|old[_ -]?rev|archive|draft", re.I)
RULE = re.compile(r"read.?me|instruction|requirement|criteria|spec|basis|rule|limit|code|standard|addend|bulletin|"
                  r"rfi|memo|notes?\b|contract|rubric|brief|scope", re.I)
MUST = re.compile(r"\b(shall|must|required|minimum|maximum|at least|at most|no more than|not exceed|not less|"
                  r"prohibit|only if|within \d|clearance|hard (gate|limit)|reject)\b", re.I)


def files_under(roots):
    for root in roots:
        if os.path.isfile(root):
            yield root
            continue
        for d, dirs, names in os.walk(root):
            dirs[:] = sorted(x for x in dirs if x not in SKIP)
            for n in sorted(names):
                yield os.path.join(d, n)


def recon(roots, max_files=400, max_rules=60):
    """Map of the project: every file, which look out of date, where the rules are."""
    files = [p for p in files_under(roots) if os.path.isfile(p) and not os.path.islink(p)]
    out = ["FILES (%d)" % len(files)]
    for p in files[:max_files]:
        mark = "  [name suggests out of date]" if OLD.search(p) else ""
        out.append("%9d  %s%s" % (os.path.getsize(p), p, mark))
    if len(files) > max_files:
        out.append("... %d more" % (len(files) - max_files))
    rules, old = [], []
    for p in files[:max_files]:
        ext = os.path.splitext(p)[1].lower()
        if os.path.getsize(p) > 30_000_000 or ext in (".png", ".jpg", ".jpeg", ".ifc", ".dxf", ".dwg", ".zip", ".py"):
            continue
        text = text_of(p, 60000)
        hits = len(MUST.findall(text))
        if hits:
            rules.append((hits * (3 if RULE.search(os.path.basename(p)) else 1), hits, p))
        m = re.search(r".{0,60}\b(superseded|supersedes|cancelled|withdrawn|replaced by|void)\b.{0,80}", text, re.I)
        if m:
            old.append("%s: ...%s..." % (p, " ".join(m.group(0).split())))
    if rules:
        out.append("\nFILES WITH THE MOST REQUIREMENT WORDS (read these in full)")
        out += ["%4d  %s" % (h, p) for _, h, p in sorted(rules, reverse=True)[:25]]
    if old:
        out.append("\nMENTIONS OF REPLACED OR CANCELLED DOCUMENTS (check which version governs)")
        out += old[:25]
    have = []
    for mod in ("numpy", "scipy", "pandas", "openpyxl", "docx", "fitz", "pypdf", "ezdxf", "shapely", "ifcopenshell",
                "matplotlib", "reportlab", "PIL", "pulp", "ortools"):
        try:
            __import__(mod)
            have.append(mod)
        except Exception:
            pass
    out.append("\nPYTHON LIBRARIES HERE: " + (", ".join(have) or "standard library only"))
    return "\n".join(out)


PLACEHOLDER = re.compile(r"\[(?:TBD|TODO|XX+|insert[^\]]*|name|date|option [^\]]*)\]|\bTBD\b|\bTODO\b|lorem ipsum|"
                         r"<(?:insert|placeholder)[^>]*>", re.I)
XL_ERRORS = ("#REF!", "#DIV/0!", "#VALUE!", "#NAME?", "#N/A", "#NUM!", "#NULL!")


def audit(path):
    """(problems, notes) for one deliverable: can it be opened, is anything unfinished."""
    bad, notes, ext = [], [], os.path.splitext(path)[1].lower()
    if os.path.islink(path):
        return ["is a symbolic link, which is not graded"], notes
    if not os.path.exists(path):
        return ["does not exist"], notes
    if os.path.isdir(path):
        kids = [p for p in files_under([path])]
        if not kids:
            return ["is an empty folder"], notes
        for k in kids[:200]:
            b, n = audit(k)
            bad += ["%s %s" % (os.path.relpath(k, path), x) for x in b]
            notes += ["%s %s" % (os.path.relpath(k, path), x) for x in n]
        return bad, notes
    if os.path.getsize(path) == 0:
        return ["is empty"], notes
    try:
        if ext == ".json":
            with open(path, encoding="utf-8") as f:
                json.load(f, parse_constant=lambda c: bad.append("holds %s, which is not JSON" % c))
        elif ext == ".csv":
            with open(path, newline="", encoding="utf-8-sig") as f:
                rows = list(csv.reader(f))
            widths = {len(r) for r in rows if r}
            if len(widths) > 1:
                notes.append("has rows of different widths %s" % sorted(widths)[:6])
            if any(c.strip().lower() in ("nan", "inf", "-inf") for r in rows for c in r):
                bad.append("holds nan or inf")
        elif ext in (".zip",):
            with zipfile.ZipFile(path) as z:
                first = z.testzip()
                if first:
                    bad.append("has a damaged member %s" % first)
                if not z.namelist():
                    bad.append("is an empty archive")
                notes.append("holds: " + ", ".join(z.namelist()[:40]))
        elif ext in (".xlsx", ".xlsm"):
            import openpyxl
            shown, raw = openpyxl.load_workbook(path, data_only=True), openpyxl.load_workbook(path)
            uncached = 0
            for ws in raw.worksheets:
                for row in ws.iter_rows():
                    for c in row:
                        seen = shown[ws.title][c.coordinate].value if c.value is not None else None
                        if isinstance(seen, str) and seen in XL_ERRORS:
                            bad.append("%s!%s shows %s" % (ws.title, c.coordinate, seen))
                        if isinstance(c.value, str) and c.value.startswith("=") and seen is None:
                            uncached += 1
            if uncached:
                notes.append("has %d formulas with no saved value: a reader that does not recalculate sees blanks. "
                             "Recalculate with LibreOffice or write the values" % uncached)
        elif ext == ".docx":
            with zipfile.ZipFile(path) as z:
                z.read("word/document.xml")
        elif ext == ".py":
            with open(path, encoding="utf-8") as f:
                compile(f.read(), path, "exec")
        elif ext == ".pdf":
            with open(path, "rb") as f:
                if f.read(5) != b"%PDF-":
                    bad.append("is not a PDF")
        elif ext == ".ifc":
            with open(path, "rb") as f:
                if not f.read(200).lstrip().startswith(b"ISO-10303-21"):
                    bad.append("is not an IFC file")
            try:
                import ifcopenshell
                notes.append("opens with %d products" % len(ifcopenshell.open(path).by_type("IfcProduct")))
            except ImportError:
                pass
        elif ext == ".dxf":
            try:
                import ezdxf
                a = ezdxf.readfile(path).audit()
                if a.errors:
                    bad.append("has %d DXF errors" % len(a.errors))
            except ImportError:
                pass
        if ext in (".docx", ".md", ".txt", ".html", ".xlsx", ".csv"):
            found = sorted({m.group(0) for m in PLACEHOLDER.finditer(text_of(path))})
            if found:
                notes.append("still holds placeholder text: " + ", ".join(found[:8]))
    except Exception as exc:
        bad.append("cannot be opened: %s: %s" % (type(exc).__name__, str(exc)[:200]))
    return bad[:30], notes[:30]


def render(path, page, out, dpi=130, crop=None):
    """One page of a PDF (from 1), or an image, as a PNG no wider than 1800 px. crop: shares x0,y0,x1,y1."""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".pdf":
        import fitz
        with fitz.open(path) as doc:
            p = doc[page - 1]
            r = p.rect
            clip = None
            if crop:
                clip = fitz.Rect(r.x0 + crop[0] * r.width, r.y0 + crop[1] * r.height,
                                 r.x0 + crop[2] * r.width, r.y0 + crop[3] * r.height)
            w = (clip or r).width
            zoom = min(1800.0 / w, 6.0) if crop else min(dpi / 72.0, 1800.0 / w)
            p.get_pixmap(matrix=fitz.Matrix(zoom, zoom), clip=clip).save(out)
            return "page %d of %d" % (page, doc.page_count)
    from PIL import Image
    im = Image.open(path).convert("RGB")
    if crop:
        im = im.crop((int(crop[0] * im.width), int(crop[1] * im.height),
                      int(crop[2] * im.width), int(crop[3] * im.height)))
    if im.width > 1800:
        im = im.resize((1800, max(1, int(im.height * 1800 / im.width))))
    im.save(out)
    return "%d by %d pixels" % im.size


def main(argv):
    cmd, args = argv[0], argv[1:]
    if cmd == "recon":
        print(recon(args))
    elif cmd == "audit":
        report = {}
        for p in args:
            bad, notes = audit(p)
            report[p] = {"problems": bad, "notes": notes}
        print(json.dumps(report))
    elif cmd == "page":
        crop = [float(x) for x in args[3].split(",")] if len(args) > 3 and args[3] else None
        print(render(args[0], int(args[1]), args[2], crop=crop))
    else:
        raise SystemExit("unknown command " + cmd)


if __name__ == "__main__":
    main(sys.argv[1:])
