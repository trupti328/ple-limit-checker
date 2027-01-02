"""limitkit: small engineering helpers that run inside the task container.

Standard library only; ifcopenshell, openpyxl, docx, ezdxf and fitz are used when
the container has them. Every function takes plain numbers in the units its
docstring names. Project documents always win over the tables in this file.

    import sys; sys.path.insert(0, "/tmp/limitbook")
    import limitkit as lk

Command line:
    python3 limitkit.py intake STORE DIR...   read every file, save the text, print an overview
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
    ("cu", 60): [15, 20, 30, 40, 55, 70, 85, 95, 110, 125, 145, 165, 195, 215, 240, 260, 280, 320, 350, 400],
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


SMALL_WIRE = {("14", "cu"): 15, ("12", "cu"): 20, ("10", "cu"): 30, ("12", "al"): 15, ("10", "al"): 25}


def small_wire_limit(size, metal="cu"):
    """Largest breaker or fuse on a small wire (NEC 240.4(D)), or None when the rule does not apply."""
    return SMALL_WIRE.get((str(size), metal))


def terminal_ampacity(size, circuit_amps, metal="cu", listed_75=False):
    """The most a wire may carry at its terminals, NEC 110.14(C).

    Circuits of 100 A or less use the 60 C column unless every terminal is listed for 75 C; larger ones use 75 C.
    A 90 C wire may only start its derating from the 90 C column: the result must still not pass this number.
    """
    if circuit_amps <= 100 and not listed_75:
        if metal != "cu":
            raise ValueError("read the 60 C column for aluminum in the project's own table")
        return ampacity(size, metal, 60)
    return ampacity(size, metal, 75)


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


# NEC Chapter 9 Table 9, copper in steel conduit: (AC ohms, reactance) per 1000 ft, 75 C. For other conduits, metals
# and sizes read the project's own table. R_CU above is the DC value and runs low on large sizes.
RX_CU_STEEL = {"12": (2.0, 0.068), "10": (1.2, 0.063), "4": (0.31, 0.060), "2": (0.20, 0.057), "1/0": (0.12, 0.055),
               "250": (0.054, 0.052), "500": (0.029, 0.048)}


def voltage_drop(current, length_ft, r_per_kft, x_per_kft, pf, volts, phases=3, sets=1):
    """(volts dropped line to line, percent). One-way length. AC resistance and reactance, ohms per 1000 ft per conductor.

    Reactance and power factor have no default on purpose: leaving them out hides drop on large conductors.
    """
    k = math.sqrt(3) if phases == 3 else 2.0
    sin = math.sqrt(max(0.0, 1 - pf * pf))
    vd = k * current * (length_ft / 1000.0) * (r_per_kft * pf + x_per_kft * sin) / sets
    return vd, 100.0 * vd / volts


def transformer_fault(kva, volts_ll, z_pct):
    """Secondary bolted three-phase fault, infinite bus, amperes."""
    return amps(kva, volts_ll) * 100.0 / z_pct


CMIL = dict(zip(SIZES, [4110, 6530, 10380, 16510, 26240, 41740, 52620, 66360, 83690, 105600, 133100, 167800, 211600,
                        250000, 300000, 350000, 400000, 500000, 600000, 750000]))
OCPD = [15, 20, 25, 30, 35, 40, 45, 50, 60, 70, 80, 90, 100, 110, 125, 150, 175, 200, 225, 250, 300, 350, 400, 450, 500,
        600, 700, 800, 1000, 1200, 1600, 2000, 2500, 3000, 4000, 5000, 6000]


def next_ocpd(amperes):
    """Smallest standard breaker or fuse at or above amperes (NEC 240.6(A))."""
    return next(s for s in OCPD if s >= amperes - 1e-9)


def source_z_pct(kva, fault_kva):
    """Source impedance in percent on the transformer's own kVA."""
    return 100.0 * kva / fault_kva


def fault_at_end(isc, length_ft, c_value, volts_ll, sets=1):
    """Three-phase fault at the far end of a cable, point-to-point method. c_value: the published C of the cable."""
    f = math.sqrt(3) * length_ft * isc / (sets * c_value * volts_ll)
    return isc / (1 + f)


def generator_dip(xd_pu, gen_kva, start_kva):
    """Voltage dip, share of rated, when a load of start_kva is thrown on. xd_pu: transient reactance."""
    return xd_pu / (xd_pu + gen_kva / float(start_kva))


def pull_weight_factor(d, big_d, n=3, cradled=None):
    """w for cables of diameter d in a conduit of inside diameter big_d. Cradled when big_d / d >= 2.5."""
    if n == 1:
        return 1.0
    x = d / (big_d - d)
    if n > 3:
        return 1.4
    if n == 3 and (big_d / d >= 2.5 if cradled is None else cradled):
        return 1 + 4 / 3.0 * x * x
    return 1 / math.sqrt(1 - x * x)


def pull(path, weight, mu, w=1.0, t0=0.0):
    """Cable pulling tension after each part of path, in the order it is pulled.

    path: ("straight", length) or ("slope", length, degrees up) or ("bend", degrees). weight: all cables, per unit length.
    Never lets a downhill part go below zero.
    """
    out, t = [], t0
    for part in path:
        if part[0] == "straight":
            t += w * mu * weight * part[1]
        elif part[0] == "slope":
            a = math.radians(part[2])
            t = max(0.0, t + weight * part[1] * (math.sin(a) + w * mu * math.cos(a)))
        elif part[0] == "bend":
            t *= math.exp(w * mu * math.radians(part[1]))
        else:
            raise ValueError("unknown part %r" % (part[0],))
        out.append(t)
    return out


def pull_both(path, weight, mu, w=1.0, t0=0.0):
    """(forward tensions, reverse tensions). The end with the lower maximum is the better one to pull from."""
    back = [(p[0], p[1], -p[2]) if p[0] == "slope" else p for p in reversed(path)]
    return pull(path, weight, mu, w, t0), pull(back, weight, mu, w, t0)


def sidewall(tension, radius, w=1.0, n=1, cradled=False):
    """Sidewall pressure on the worst cable of a bend, force per unit of radius."""
    if n == 1:
        return tension / radius
    return (3 * w - 2) * tension / (3 * radius) if n == 3 and cradled else w * tension / (2 * radius)


def conduit_fill(diameters, inside):
    """Percent of the conduit area filled. Usual limits: 53 for one cable, 31 for two, 40 for more."""
    return 100.0 * sum(d * d for d in diameters) / inside ** 2


def jam_ratio(d, inside):
    """Inside diameter over cable diameter. Three cables can jam from about 2.8 to 3.2."""
    return inside / d


def buried_rise(target, sources, rho):
    """Temperature rise (K) that buried heat sources cause at a point, by the image method.

    target: (x, depth) in metres. sources: [(x, depth, W per m)]. rho: soil resistivity, K m/W. Leave the target's own
    heat out and add it with its own diameter: W rho / (2 pi) ln(4 depth / diameter).
    """
    x, y = target
    total = 0.0
    for sx, sy, heat in sources:
        near = math.hypot(x - sx, y - sy)
        if near == 0:
            raise ValueError("a source sits on the target")
        total += heat * rho / (2 * math.pi) * math.log(math.hypot(x - sx, y + sy) / near)
    return total


def light_level(number, lumens, cu, llf, area):
    """Average maintained level: lux with m2, footcandles with ft2."""
    return number * lumens * cu * llf / area


def lights_needed(level, area, lumens, cu, llf):
    return math.ceil(level * area / (lumens * cu * llf) - 1e-9)


def room_cavity_ratio(length, width, cavity_height):
    return 5.0 * cavity_height * (length + width) / (length * width)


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


def gpm_velocity(gpm, inside_in):
    """Speed in ft/s."""
    return 0.40853 * gpm / inside_in ** 2


def gpm_for(ft_s, inside_in):
    return ft_s * inside_in ** 2 / 0.40853


def left_after_rinse(volumes):
    """Share of a dissolved chemical left after rinsing a well mixed loop with this many of its volumes."""
    return math.exp(-volumes)


def sat_pressure(temp_c):
    """Water vapour pressure over water at saturation, Pa, 0 to 200 C (Hyland and Wexler)."""
    k = temp_c + 273.15
    return math.exp(-5800.2206 / k + 1.3914993 - 0.048640239 * k + 4.1764768e-5 * k ** 2 - 1.4452093e-8 * k ** 3
                    + 6.5459673 * math.log(k))


def humidity_ratio(temp_c, rh=None, wet_bulb_c=None, pressure=101325.0):
    """kg water per kg dry air, from relative humidity (0 to 1) or wet bulb."""
    if wet_bulb_c is None:
        pw = rh * sat_pressure(temp_c)
        return 0.621945 * pw / (pressure - pw)
    ws = humidity_ratio(wet_bulb_c, 1.0, None, pressure)
    return ((2501 - 2.326 * wet_bulb_c) * ws - 1.006 * (temp_c - wet_bulb_c)) / (2501 + 1.86 * temp_c - 4.186 * wet_bulb_c)


def air_enthalpy(temp_c, w):
    """kJ per kg dry air."""
    return 1.006 * temp_c + w * (2501 + 1.86 * temp_c)


def saturation_ph(tds, temp_c, calcium, alkalinity):
    """Langelier pHs. tds mg/L; calcium and alkalinity mg/L as CaCO3, of the water as it circulates."""
    a = (math.log10(tds) - 1) / 10
    b = -13.12 * math.log10(temp_c + 273) + 34.55
    return (9.3 + a + b) - (math.log10(calcium) - 0.4 + math.log10(alkalinity))


def lsi(ph, phs):
    """Langelier index: above 0 scales, below 0 corrodes."""
    return ph - phs


def ryznar(ph, phs):
    """Ryznar index: about 6.2 to 6.8 is neutral, lower scales, higher corrodes."""
    return 2 * phs - ph


def upv(rate, years, escalation=0.0):
    """Factor that turns a yearly cost at today's prices into present value, end-of-year (UPV, or UPV* with escalation)."""
    return sum(((1 + escalation) / (1 + rate)) ** t for t in range(1, years + 1))


def fire_diameter(q_kw, temp_k=293.0, rho=1.204, cp=1.005, g=9.81):
    """Characteristic fire diameter D*, m."""
    return (q_kw / (rho * cp * temp_k * math.sqrt(g))) ** 0.4


def puffing_hz(diameter_m):
    return 1.5 / math.sqrt(diameter_m)


# --------------------------------------------------------------- structural
def lrfd(d=0, l=0, lr=0, s=0, r=0, w=0, e=0, f1=1.0, edition="7-16"):
    """ASCE 7 basic strength combinations as a dict.

    f1 is the live load factor beside wind, earthquake or roof load. It may be cut to 0.5 only where the live load is
    100 psf or less and the space is not a garage or for public assembly, so pass 0.5 only when that is confirmed.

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


def pier_stiffness(height, length, thickness, e, g=None, fixed_top=False):
    """Force per unit of sway of a solid wall pier. One unit system. g defaults to 0.4 e."""
    i, a = thickness * length ** 3 / 12.0, thickness * length
    return 1 / (height ** 3 / ((12.0 if fixed_top else 3.0) * e * i) + 1.2 * height / (a * (g or 0.4 * e)))


def diaphragm_sag(w, span, depth, g_prime, ei=None):
    """Mid-span sag of a simple-span deck diaphragm: shear part, plus the chord part when ei is given."""
    return w * span ** 2 / (8 * depth * g_prime) + (5 * w * span ** 4 / (384 * ei) if ei else 0.0)


def floor_force(forces, weights, level, sds, ie=1.0):
    """Seismic diaphragm force Fpx (ASCE 7 12.10.1). Lists run from the lowest level up; level is an index."""
    wpx = weights[level]
    raw = sum(forces[level:]) / sum(weights[level:]) * wpx
    return min(max(raw, 0.2 * sds * ie * wpx), 0.4 * sds * ie * wpx)


def wall_anchor_force(wall_weight, sds, diaphragm_span_ft=0.0, ie=1.0, flexible=True):
    """Seismic force to tie a wall to its diaphragm (ASCE 7 12.11.2.1), in the unit of wall_weight (force or force per area).

    0.4 SDS ka Ie Wp, never under 0.2 ka Ie Wp. ka = 1 + span/100 up to 2, and 1 for a rigid diaphragm. Before the 1.4
    for steel parts. The project's criteria may set a larger floor.
    """
    ka = min(2.0, 1.0 + diaphragm_span_ft / 100.0) if flexible else 1.0
    return max(0.4 * sds, 0.2) * ka * ie * wall_weight


def drift_at_step(pg, upper_ft, lower_ft, clear_ft, importance=1.0):
    """Design drift at a roof step, ASCE 7-10 and 7-16: dict with height, surcharge psf, width and the side that governs.

    Takes the larger of the leeward drift (upper roof length) and three quarters of the windward one (lower roof
    length). clear_ft is the step height less the balanced snow. A taller drift is cut to it and spreads wider.
    """
    lee, _, _, density = snow_drift(pg, upper_ft, "7-16", importance=importance)
    wind = 0.75 * snow_drift(pg, lower_ft, "7-16", importance=importance)[0]
    hd = max(lee, wind)
    width = 4 * hd
    if hd > clear_ft:
        width, hd = min(4 * hd ** 2 / clear_ft, 8 * clear_ft), clear_ft
    return {"height": hd, "surcharge": hd * density, "width": width, "governs": "leeward" if lee >= wind else "windward"}


def snow_drift(pg, fetch, edition="7-16", winter_wind=None, importance=1.0):
    """Leeward drift at a step: (height ft, peak surcharge psf, width ft, density pcf). pg in psf, fetch in ft.

    Uncapped, and for the leeward side only (drift_at_step does both sides and the cap): compare the height with the clear step above the balanced snow. 7-22 needs the winter wind parameter.
    """
    density = min(0.13 * pg + 14, 30.0)
    if edition == "7-22":
        hd = 1.5 * math.sqrt(pg ** 0.74 * fetch ** 0.70 * winter_wind ** 1.7 / density)
    else:
        hd = math.sqrt(importance) * (0.43 * fetch ** (1 / 3.0) * (pg + 10) ** 0.25 - 1.5)
    hd = max(hd, 0.0)
    return hd, hd * density, 4 * hd, density


def punching_stress(fc, d, perimeter, beta=1.0, alpha_s=40, lam=1.0, size_effect=False):
    """Two-way shear stress the concrete carries, psi (ACI 318), before phi. d in inches.

    Compare phi times this with punching_demand, which includes the column moment. size_effect is the 318-19 factor.
    """
    k = min(4.0, 2 + 4.0 / beta, 2 + alpha_s * d / perimeter)
    return k * lam * math.sqrt(fc) * (min(1.0, math.sqrt(2 / (1 + d / 10.0))) if size_effect else 1.0)


def punching_demand(vu, mu, c1, c2, d):
    """Largest shear stress around an interior column, with the moment the slab passes to it (ACI 318 8.4.4.2).

    vu and mu in one unit system (lb and lb-in give psi). c1 is the column side along the moment. An edge or corner
    column needs its own critical section, so this does not cover it.
    """
    b1, b2 = c1 + d, c2 + d
    area = 2 * d * (b1 + b2)
    jc = d * b1 ** 3 / 6.0 + b1 * d ** 3 / 6.0 + d * b2 * b1 ** 2 / 2.0
    share = 1 - 1 / (1 + 2 / 3.0 * math.sqrt(b1 / b2))
    return vu / area + share * abs(mu) * (b1 / 2) / jc


def interaction(parts):
    """Sum of demand / capacity for (demand, capacity) pairs, or (demand, capacity, power)."""
    return sum((p[0] / p[1]) ** (p[2] if len(p) > 2 else 1) for p in parts)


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


def footing_pressure(load, b, l, e=0.0):
    """(max, min) pressure under a footing with the load off centre by e along b. Min is 0 once the heel lifts."""
    if e < 0 or e >= b / 2:
        raise ValueError("the load is off the footing")
    if e <= b / 6:
        return load / (b * l) * (1 + 6 * e / b), load / (b * l) * (1 - 6 * e / b)
    return 4 * load / (3 * l * (b - 2 * e)), 0.0


def bearing_capacity(c, q, gamma, b, l, phi_deg, e_b=0.0, e_l=0.0):
    """Ultimate bearing stress on the effective area b' l': Vesic factors and shape factors, no depth or slope terms."""
    b1, l1 = sorted((b - 2 * e_b, l - 2 * e_l))
    nc, nq, ng = bearing_factors(phi_deg)
    r, tan = b1 / l1, math.tan(math.radians(phi_deg))
    return c * nc * (1 + r * nq / nc) + q * nq * (1 + r * tan) + 0.5 * gamma * b1 * ng * (1 - 0.4 * r)


def earth_coefficients(phi_deg):
    """Rankine (Ka, Kp), level ground."""
    ka = math.tan(math.pi / 4 - math.radians(phi_deg) / 2) ** 2
    return ka, 1 / ka


def pier_stress(q, area_ratio, stiffness_ratio):
    """Aggregate pier under a rigid footing: (stress on the pier, stress on the soil)."""
    soil = q / (area_ratio * stiffness_ratio + 1 - area_ratio)
    return soil * stiffness_ratio, soil


def dry_density(wet, moisture):
    """moisture as a share, such as 0.12."""
    return wet / (1 + moisture)


def oversize_density(fine_max, coarse_share, coarse_gs=2.67, water=62.4):
    """Laboratory maximum corrected for stones: share by dry mass, density in water's units."""
    return 1 / ((1 - coarse_share) / fine_max + coarse_share / (coarse_gs * water))


def schedule(tasks):
    """Critical path. tasks: {id: (duration, [predecessor or (predecessor, kind, lag)])}, kinds FS SS FF SF.

    Returns {id: {"start", "finish", "float", "critical"}} with start at 0. Raises on a loop or an unknown predecessor.
    """
    links = {k: [(p, "FS", 0) if not isinstance(p, (tuple, list)) else (p[0], p[1], p[2] if len(p) > 2 else 0)
                 for p in v[1]] for k, v in tasks.items()}
    order, todo = [], dict(links)
    while todo:
        ready = [k for k, ps in todo.items() if all(p[0] not in todo for p in ps)]
        for k in ready:
            for p in links[k]:
                if p[0] not in tasks:
                    raise ValueError("%s follows %s, which is not a task" % (k, p[0]))
        if not ready:
            raise ValueError("the links loop: %s" % sorted(todo))
        order += ready
        for k in ready:
            del todo[k]
    early = {}
    for k in order:
        dur, start = tasks[k][0], 0
        for p, kind, lag in links[k]:
            base = early[p] + (tasks[p][0] if kind[0] == "F" else 0) + lag
            start = max(start, base - (dur if kind[1] == "F" else 0))
        early[k] = start
    end = max(early[k] + tasks[k][0] for k in order)
    late = {k: end - tasks[k][0] for k in order}
    for k in reversed(order):
        for p, kind, lag in links[k]:
            top = late[k] + (tasks[k][0] if kind[1] == "F" else 0) - lag
            late[p] = min(late[p], top - (tasks[p][0] if kind[0] == "F" else 0))
    return {k: {"start": early[k], "finish": early[k] + tasks[k][0], "float": late[k] - early[k],
                "critical": late[k] - early[k] <= 1e-9} for k in order}


def double_booked(plan, uses):
    """Tasks that need the same single resource at once. plan: schedule() output. uses: {task: resource}."""
    out, names = [], sorted(uses, key=lambda k: plan[k]["start"])
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            if uses[a] == uses[b] and plan[b]["start"] < plan[a]["finish"] - 1e-9 and plan[a]["start"] < plan[b]["finish"] - 1e-9:
                out.append((uses[a], a, b))
    return out


# --------------------------------------------------- sound, a sum on a log scale
def sum_db(levels):
    return 10 * math.log10(sum(10 ** (x / 10.0) for x in levels))


def sound_at(power_db, distance_m, ground=False):
    """Sound pressure level from a point source: 11 dB constant in open air, 8 over hard ground."""
    return power_db - 20 * math.log10(distance_m) - (8 if ground else 11)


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


def route_length(points):
    return sum(sum(abs(a - b) for a, b in zip(p, q)) for p, q in zip(points, points[1:]))


def route_many(nets, obstacles, bounds, apart=None, bend_cost=1.0, tries=12, max_nodes=400000):
    """Routes several runs so that none clashes, and keeps the shortest set found.

    nets: {name: {"start", "end", "width", "height", "clearance", "kind"}}. obstacles: list of boxes.
    apart: {(kind, kind): gap} between runs of those kinds, in either order; otherwise the larger clearance of the two.
    One run at a time; a run that finds no way goes first in the next try. Returns (routes, total length, names not routed).
    """
    apart = apart or {}

    def gap(a, b):
        ka, kb = nets[a].get("kind"), nets[b].get("kind")
        return apart.get((ka, kb), apart.get((kb, ka), max(nets[a]["clearance"], nets[b]["clearance"])))

    def reach(n):
        return sum(abs(a - b) for a, b in zip(nets[n]["start"], nets[n]["end"]))

    order = sorted(nets, key=lambda n: (-nets[n]["width"] * nets[n]["height"], -reach(n)))
    best, seen = None, set()
    for _ in range(tries):
        if tuple(order) in seen:
            break
        seen.add(tuple(order))
        done, lost = {}, []
        for n in order:
            net, walls = nets[n], list(obstacles)
            for m, pts in done.items():
                extra = gap(n, m) - net["clearance"]
                walls += [grow(segment_box(p, q, nets[m]["width"], nets[m]["height"]), extra) for p, q in zip(pts, pts[1:])]
            path = route(net["start"], net["end"], walls, net["width"], net["height"], net["clearance"], bounds, bend_cost, max_nodes)
            if path:
                done[n] = path
            else:
                lost.append(n)
        total = sum(route_length(p) for p in done.values())
        if best is None or (len(lost), total) < (len(best[2]), best[1]):
            best = (done, total, lost)
        if lost:
            order = lost + [n for n in order if n not in lost]
        else:
            # the run that strays furthest from its straight length goes first next time
            worst = max(order, key=lambda n: route_length(done[n]) - reach(n))
            if route_length(done[worst]) - reach(worst) <= 1e-9:
                break
            order = [worst] + [n for n in order if n != worst]
    return best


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


def pdf_pages(path):
    """Text of each page, with whichever PDF reader the container has."""
    try:
        import fitz
        with fitz.open(path) as doc:
            return [p.get_text(sort=True) for p in doc]
    except ImportError:
        pass
    try:
        import subprocess
        out = subprocess.run(["pdftotext", "-layout", path, "-"], capture_output=True, timeout=300)
        if out.returncode == 0:
            return out.stdout.decode("utf-8", "replace").split("\f")[:-1]
    except FileNotFoundError:
        pass
    try:
        import pdfplumber
        with pdfplumber.open(path) as doc:
            return [p.extract_text() or "" for p in doc.pages]
    except ImportError:
        from pypdf import PdfReader
        return [p.extract_text() or "" for p in PdfReader(path).pages]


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
            return "\n".join("## page %d\n%s" % (i + 1, p) for i, p in enumerate(pdf_pages(path)))[:limit]
        with open(path, "rb") as f:
            data = f.read(limit * 2)
        return "" if b"\0" in data[:8192] else data.decode("utf-8", "replace")[:limit]
    except Exception as exc:  # a broken file must not stop the map
        return "[could not read: %s: %s]" % (type(exc).__name__, exc)


SKIP = {".git", "node_modules", "__pycache__", ".venv", "site-packages", ".cache"}
PICTURES = (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp")
NO_TEXT = PICTURES + (".ifc", ".dwg", ".zip", ".gz", ".db", ".sqlite", ".pyc", ".so", ".woff", ".woff2", ".ttf", ".mp4")
OLD_NAME = re.compile(r"supersed|cancel|obsolete|void|withdrawn|old[_ -]?rev|archive|draft|not[_ -]?issued", re.I)
# a document that says so of itself, near its top
OLD_SELF = re.compile(r"\b(superseded|supersedes?d? by|cancelled|canceled|withdrawn|void|draft|not for construction|"
                      r"for information only|preliminary|not issued|not adopted|replaced by)\b", re.I)
RULE = re.compile(r"read.?me|task|instruction|requirement|criteria|spec|basis|rule|limit|code|standard|addend|bulletin|"
                  r"rfi|memo|notes?\b|contract|rubric|brief|scope|transmittal", re.I)
MUST = re.compile(r"\b(shall|must|required|requires?|minimum|maximum|at least|at most|no more than|no less than|not exceed|"
                  r"exceeds?|not less|prohibit\w*|only if|within \d|clearance|limit(?:ed)?|reject\w*|not permitted|"
                  r"may not|governs?|takes? precedence|supersedes?)\b", re.I)
DOC_NO = re.compile(r"\b(?:doc(?:ument)?|drawing|dwg|spec(?:ification)?|sheet|report|memo(?:randum)?)\s*(?:no|number|#)?\.?\s*[:#]?\s*"
                    r"([A-Z0-9][A-Z0-9./-]*\d[A-Z0-9./-]*)", re.I)
REVISION = re.compile(r"\brev(?:ision)?\.?\s*[:#]?\s*([0-9]{1,2}|[A-Z][0-9]?)\b", re.I)
DATE = re.compile(r"\b(\d{4}-\d{2}-\d{2}|\d{1,2}[/.]\d{1,2}[/.]\d{2,4}|\d{1,2} (?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\w* \d{4}|"
                  r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\w* \d{1,2},? \d{4})\b", re.I)


def files_under(roots):
    for root in roots:
        if os.path.isfile(root):
            yield root
            continue
        for d, dirs, names in os.walk(root):
            dirs[:] = sorted(x for x in dirs if x not in SKIP)
            for n in sorted(names):
                yield os.path.join(d, n)


def _parts(path):
    """[(label, text)] of a document: pages of a PDF, sheets of a workbook, otherwise one part."""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".pdf":
        return [("p%d" % (i + 1), x) for i, x in enumerate(pdf_pages(path))]
    text = text_of(path, 3_000_000)
    if ext in (".xlsx", ".xlsm"):
        out = [x.split("\n", 1) for x in text.split("## sheet ")[1:]]
        return [("sheet " + x[0], x[1] if len(x) > 1 else "") for x in out]
    return [("", text)]


def _sentences(text):
    """Sentences and list lines, with wrapped lines joined."""
    text = re.sub(r"-\n(?=[a-z])", "", text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"(?<![.:;|])\n(?=[a-z0-9(])", " ", text)
    for line in text.split("\n"):
        for s in re.split(r"(?<=[.;])\s+(?=[A-Z(])", line.strip()):
            if s:
                yield s


NOT_A_TITLE = re.compile(r"^(page|date|rev|revision|no|document|doc|project|to|from|cc|attn|ref|sheet|tel|www|http|confidential|"
                         r"draft|superseded|copyright)\b|@|^[\W\d]*$", re.I)
COMMON = set("""about above after also answer based been before being below between both complete could deliver deliverable
document documents does done each every file files final following folder found from given have here include including into
make more must need needed only other output over please project provide provided report required requirement requirements
result results same save saved shall should show some such task than that their them then there these they this those through
under used using want what when where which while will with within work would write written your""".split())


def about(parts, kind):
    """What a document is about, in its own words: the subject, the first heading or title line, or the sheet names."""
    if kind in ("xlsx", "xlsm"):
        return "sheets " + ", ".join(a[6:] for a, _ in parts[:8])
    top = [" ".join(x.split()) for x in parts[0][1][:3000].split("\n")]
    for rx in (r"^subject\s*:\s*(.{6,})", r"^(?:re|title)\s*:\s*(.{6,})", r"^#{1,2}\s+(.{6,})"):
        for x in top:
            m = re.match(rx, x, re.I)
            if m:
                return m.group(1).strip("* ")[:90]
    for x in top[:25]:
        if 8 <= len(x) <= 110 and len(re.findall(r"[A-Za-z]{3,}", x)) >= 2 and not NOT_A_TITLE.search(x):
            return x.strip("#* ")[:90]
    return ""


def words_of(text):
    """Words and tags that can tell documents apart: no short or common words, one form for singular and plural."""
    out = []
    for w in re.findall(r"[A-Za-z0-9]+(?:[-.][A-Za-z0-9]+)*", text.lower()):
        tag = any(c.isdigit() for c in w)
        if (tag and len(w) > 2 and re.search(r"[a-z]", w)) or (not tag and len(w) > 3 and w not in COMMON):
            out.append(w[:-1] if not tag and w.endswith("s") and not w.endswith("ss") and len(w) > 4 else w)
    return out


def nearness(docs, question):
    """({word: weight}, [(score, doc index, its best words)]). A word counts for more when fewer documents have it."""
    asked = set(words_of(re.sub(r"(?:/[\w.-]+){2,}", " ", question)))  # paths are not about the subject
    if not asked or not docs:
        return {}, []
    held = []
    for d in docs:
        text = os.path.basename(d["path"]).replace("_", " ") + " " + d.get("about", "")
        head = set(words_of(text))
        if d.get("text"):
            with open(d["text"], encoding="utf-8") as f:
                f.readline()  # the path, which is our own line
                text += " " + f.read(600000)
        held.append((set(words_of(text)) & asked, head & asked))
    df = {w: sum(w in h for h, _ in held) for w in asked}
    # a word that most documents hold says nothing
    weight = {w: math.log(len(docs) / n) for w, n in df.items() if n and (n <= 0.6 * len(docs) or len(docs) < 4)}
    rows = []
    for i, (h, head) in enumerate(held):
        best = sorted((w for w in h if weight.get(w, 0) > 0), key=lambda w: (-weight[w], w))
        score = sum(weight[w] for w in best) + 2 * sum(weight.get(w, 0) for w in head)
        if best:
            rows.append((score, i, best))
    return weight, sorted(rows, key=lambda r: (-r[0], r[1]))


def versions(docs):
    """Documents that share a number, or a title, in more than one version: [(name, [doc index])]."""
    groups = {}
    for i, d in enumerate(docs):
        key = (d.get("number") or "").upper() or (d.get("about", "").lower() if len(d.get("about", "")) > 14 and d.get("revision") else "")
        if key:
            groups.setdefault(key, []).append(i)
    return [(k, v) for k, v in groups.items()
            if 1 < len(v) < 9 and len({(docs[i].get("revision"), docs[i].get("date")) for i in v}) > 1]


def intake(roots, store, max_files=1500):
    """Reads every file once. Saves the text in store/text, and returns one record for each document."""
    os.makedirs(os.path.join(store, "text"), exist_ok=True)
    docs, rules = [], []
    for p in files_under(roots):
        if len(docs) >= max_files:
            break
        if os.path.islink(p) or not os.path.isfile(p):
            continue
        ext, size = os.path.splitext(p)[1].lower(), os.path.getsize(p)
        doc = {"path": p, "bytes": size, "kind": ext.lstrip("."), "parts": 1, "words": 0, "look": [], "flags": []}
        docs.append(doc)
        if OLD_NAME.search(p):
            doc["flags"].append("name or folder suggests it is out of date")
        if ext in PICTURES:
            doc["look"] = ["whole"]
            continue
        if ext in NO_TEXT or size > 80_000_000:
            continue
        try:
            parts = _parts(p)
        except Exception as exc:
            doc["flags"].append("could not be read: %s" % type(exc).__name__)
            continue
        parts = [(a, b if isinstance(b, str) else "") for a, b in parts]
        doc["parts"], doc["words"] = len(parts), sum(len(b.split()) for _, b in parts)
        if ext == ".pdf":
            doc["look"] = [a for a, b in parts if len(b.split()) < 25]
        if not doc["words"]:
            continue
        name = "%03d_%s.txt" % (len(docs), re.sub(r"[^A-Za-z0-9.-]+", "_", os.path.basename(p))[:60])
        doc["text"] = os.path.join(store, "text", name)
        with open(doc["text"], "w", encoding="utf-8") as f:
            f.write("# %s\n" % p)
            for a, b in parts:
                f.write(("\n=== %s ===\n" % a if a else "") + b + "\n")
        prose = ext in (".pdf", ".docx", ".md", ".txt", ".html", ".eml", ".rtf", ".htm")
        if prose or ext in (".xlsx", ".xlsm"):
            doc["about"] = about(parts, ext[1:])
        if prose:
            top = parts[0][1][:2500]
            for key, rx in (("number", DOC_NO), ("revision", REVISION), ("date", DATE)):
                m = rx.search(top)
                if m:
                    doc[key] = m.group(1)
            m = OLD_SELF.search(top[:1200])
            if m:
                doc["flags"].append("its first page says: ..." + " ".join(top[max(0, m.start() - 50):m.end() + 70].split()) + "...")
        if prose or RULE.search(os.path.basename(p)):
            for a, b in parts:
                for s in _sentences(b):
                    hits = len(MUST.findall(s))
                    if hits and 20 <= len(s):
                        worth = hits + (2 if re.search(r"\d", s) else 0) + (1 if RULE.search(os.path.basename(p)) else 0)
                        worth -= 4 if doc["flags"] else 0
                        rules.append((len(docs) - 1, a, s, worth))
    with open(os.path.join(store, "docs.json"), "w") as f:
        json.dump(docs, f, indent=1)
    with open(os.path.join(store, "rules.txt"), "w", encoding="utf-8") as f:
        last = None
        for d, a, s, _ in rules:
            if d != last:
                f.write("\n# %s%s\n" % (docs[d]["path"], "  [" + "; ".join(docs[d]["flags"]) + "]" if docs[d]["flags"] else ""))
                last = d
            f.write("[%s] %s\n" % (a or "-", s))
    return docs, rules


LIBRARIES = ("numpy", "scipy", "pandas", "openpyxl", "docx", "fitz", "pdfplumber", "pypdf", "ezdxf", "shapely", "ifcopenshell",
             "matplotlib", "reportlab", "PIL", "pulp", "ortools", "networkx", "cv2", "pytesseract")


def overview(docs, rules, store, room=24000, question=""):
    """What the engineer is shown before the first move: the files, what needs eyes, and the rule sentences.

    With the question, the documents and the rules nearest to it come first."""
    weight, near = nearness(docs, question)
    base = os.path.commonpath([os.path.dirname(d["path"]) for d in docs]) if docs else "."
    name_of = lambda i: os.path.relpath(docs[i]["path"], base)
    first = []
    if near:
        first.append("NEAREST TO THE REQUEST, by the words they share with it. A program matched words, not meaning: a document that "
                     "decides the matter can use other words, so read the list of files too.")
        first += ["- %s%s: %s" % (name_of(i), "  !! may be out of date" if docs[i]["flags"] else "", ", ".join(w[:6]))
                  for _, i, w in near[:12]]
    same = versions(docs)
    if same:
        first += ["", "SEVERAL VERSIONS. Settle which one governs before you use a value:"]
        first += ["- %s: %s" % (k, "; ".join("%s (revision %s, date %s%s)" % (
            name_of(i), docs[i].get("revision", "?"), docs[i].get("date", "?"), ", may be out of date" if docs[i]["flags"] else "")
            for i in v)) for k, v in same[:8]]
    first = "\n".join(first)[:int(room * 0.25)]
    tell = {i for _, i, _ in near[:40]} if len(docs) > 60 else set(range(len(docs)))
    out = ["FILES (%d), under %s" % (len(docs), base)]
    small = {}
    for i, d in enumerate(docs):
        rel = os.path.relpath(d["path"], base)
        if not d["words"] and not d["look"] and len(docs) > 120:
            small[os.path.dirname(rel)] = small.get(os.path.dirname(rel), 0) + 1
            continue
        bits = ["%d %s" % (d["parts"], "pages" if d["kind"] == "pdf" else "sheets")] if d["parts"] > 1 else []
        bits += ["%d words" % d["words"]] if d["words"] else ["%d KB" % (d["bytes"] // 1024)]
        bits += ["%s %s" % (k, d[k]) for k in ("number", "revision", "date") if d.get(k)]
        if d["look"]:
            bits.append("LOOK AT " + (", ".join(d["look"][:12]) + (" and more" if len(d["look"]) > 12 else "")))
        # the title only where it says more than the file name
        title = d.get("about", "") if i in tell else ""
        if title and set(words_of(title)) <= set(words_of(rel.replace("_", " ").replace("/", " "))):
            title = ""
        out.append("- %s (%s)%s%s" % (rel, ", ".join(bits), " " + title if title else "",
                                      "  !! " + "; ".join(d["flags"]) if d["flags"] else ""))
    out += ["- %s: %d other files" % (k or ".", v) for k, v in sorted(small.items())]
    text, space = "\n".join(out), int(room * 0.6) - len(first)
    if len(text) > space:
        text = text[:space] + "\n... the whole list is in %s/docs.json" % store
    text = first + ("\n\n" if first else "") + text
    have = []
    for mod in LIBRARIES:
        try:
            __import__(mod)
            have.append(mod)
        except Exception:
            pass
    text += "\n\nPYTHON LIBRARIES HERE: " + (", ".join(have) or "standard library only")
    text += ("\n\nEvery readable page is saved as text: grep -n 'words' %s/text/*.txt. LOOK AT marks pages with almost no text "
             "(drawings or scans): see them with view_page." % store)
    left = room - len(text) - 300
    if rules and left > 1500:
        shown, used = set(), 0
        fits = [sum(weight.get(w, 0) for w in set(words_of(r[2]))) for r in rules] if weight else [0] * len(rules)
        top = max(fits) or 1
        for n in sorted(range(len(rules)), key=lambda n: (-rules[n][3] - 5 * fits[n] / top, n)):
            size = min(len(rules[n][2]), 320) + 12
            if used + size > left:
                continue
            shown.add(n)
            used += size
            if left - used < 60:
                break
        lines, last = [], None
        for n in sorted(shown):
            d, a, s, _ = rules[n]
            if d != last:
                lines.append("# " + os.path.relpath(docs[d]["path"], base) + ("  !! may be out of date" if docs[d]["flags"] else ""))
                last = d
            lines.append("[%s] %s" % (a or "-", s[:320] + ("..." if len(s) > 320 else "")))
        text += ("\n\nRULE SENTENCES found by a program (%d of %d shown; all are in %s/rules.txt). It misses tables, drawings and "
                 "scans, and it cannot tell which document governs:\n" % (len(shown), len(rules), store)) + "\n".join(lines)
    return text


def _plain(s):
    s = s.replace("\u2212", "-").replace("\u2013", "-").replace("\u2014", "-").replace("\u2019", "'").replace("\u00ad", "")
    return re.sub(r"[^a-z0-9.%/+-]+", " ", s.lower()).strip()


def source_check(store, document, quote, value=""):
    """Is the quoted rule in the document it is said to come from? Returns (state, words): ok, missing, picture or unknown."""
    try:
        with open(os.path.join(store, "docs.json")) as f:
            docs = json.load(f)
    except (OSError, ValueError):
        return "unknown", "no document list"
    want = _plain(os.path.basename(str(document)))
    near = [d for d in docs if want and want in _plain(os.path.basename(d["path"]))]
    near = near or [d for d in docs if d.get("number") and _plain(d["number"]) and _plain(d["number"]) in _plain(str(document))]
    near = near or [d for d in docs if want and os.path.splitext(_plain(os.path.basename(d["path"])))[0] in want]
    if not near:
        return "missing", "no file matches the document %r" % document
    flags = [x for d in near for x in d["flags"]]
    note = "; warning: %s" % flags[0] if flags and all(d["flags"] for d in near) else ""
    if not quote:
        return ("unknown", "no quote given" + note)
    words = _plain(quote)
    for d in near:
        if d.get("text"):
            with open(d["text"], encoding="utf-8") as f:
                body = _plain(f.read())
            if words in body or words.replace(" ", "") in body.replace(" ", ""):
                number = re.findall(r"\d+(?:\.\d+)?", str(value or ""))
                if number and not any(re.search(r"(?<![\d.])%s(?![\d])" % re.escape(n), body) for n in number):
                    return "missing", "the quote is there, but the number %s is nowhere in the document%s" % (number[0], note)
                return "ok", "found in %s%s" % (os.path.basename(d["path"]), note)
    if any(d["look"] for d in near):
        return "picture", "not in the text, but the document has pages that are pictures: look at them" + note
    return "missing", "these words are not in %s%s" % (os.path.basename(near[0]["path"]), note)


def limits(store="/tmp/limitbook"):
    """The recorded limits as a list of dicts, for writing a compliance matrix or constraint register from them.

    Keys: id, must, document, clause, value, unit, applies_to, hard, quote, ok.
    """
    with open(os.path.join(store, "limits.json"), encoding="utf-8") as f:
        return json.load(f)


def unpack(path):
    """Opens a zip into a fresh folder and returns {name inside: path of the extracted file}. Use it in check programs."""
    import tempfile
    folder, out = tempfile.mkdtemp(prefix="unpack-"), {}
    with zipfile.ZipFile(path) as z:
        for n in z.namelist():
            if not n.endswith("/") and not n.startswith("/") and ".." not in n.split("/"):
                out[n] = z.extract(n, folder)
    return out


def mentions(store, patterns):
    """Which of these patterns do the task and its documents use? Returns {name: [the words found, the file]}, first hit only."""
    texts = [os.path.join(store, "work", "question.txt")]
    texts += [os.path.join(store, "text", n) for n in sorted(os.listdir(os.path.join(store, "text")))]
    hits = {}
    for path in texts:
        if len(hits) == len(patterns) or not os.path.isfile(path):
            continue
        with open(path, encoding="utf-8", errors="replace") as f:
            body = " ".join(f.read().split())  # a term may be broken over two lines
        for name, rx in patterns.items():
            m = None if name in hits else re.search(rx, body, re.I)
            if m:
                hits[name] = [m.group(0), os.path.basename(path)]
    return hits


def shown(path, quote):
    """Does a deliverable really contain these words? Returns (state, words): ok, missing or picture."""
    if not os.path.exists(path):
        return "missing", "no such file: %s" % path
    if os.path.isdir(path):
        files = [os.path.join(r, n) for r, _, names in os.walk(path) for n in names]
    else:
        files = list(unpack(path).values()) if path.lower().endswith(".zip") else [path]
    want, read = _plain(str(quote)).replace(" ", ""), 0
    for f in files:
        body = _plain(text_of(f, 2000000)).replace(" ", "")
        read += bool(body)
        if want and want in body:
            return "ok", "found in %s" % os.path.basename(f)
    if not read:
        return "picture", "no text can be read in %s" % os.path.basename(path)
    return "missing", "these words are not in %s" % os.path.basename(path)


def ghost(program, hidden):
    """Runs a check program as if the files in hidden did not exist. A check that still passes proves nothing."""
    import ast
    hidden = [os.path.abspath(h) for h in hidden]

    def is_hidden(p):
        try:
            p = os.path.abspath(os.fsdecode(p))
        except (TypeError, ValueError):
            return False
        return any(p == h or p.startswith(h + os.sep) for h in hidden)

    def watch(event, args):
        if event in ("open", "sqlite3.connect") and args and is_hidden(args[0]):
            raise FileNotFoundError("hidden for this test: %s" % args[0])
        if event in ("subprocess.Popen", "os.system") and any(h in str(args) for h in hidden):
            raise FileNotFoundError("hidden for this test")

    class Rename(ast.NodeTransformer):
        """Libraries written in C open files unseen, so the names in the program are changed too."""

        def visit_Constant(self, node):
            if isinstance(node.value, str):
                for h in hidden:
                    node.value = node.value.replace(h, h + ".hidden")
            return node

    with open(program, encoding="utf-8") as f:
        code = compile(Rename().visit(ast.parse(f.read())), program, "exec")
    sys.argv = [program]
    sys.addaudithook(watch)
    exec(code, {"__name__": "__main__", "__file__": program})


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
                names = [n for n in z.namelist() if not n.endswith("/")]
                if not first and len(names) <= 300 and sum(i.file_size for i in z.infolist()) < 300_000_000:
                    import tempfile
                    with tempfile.TemporaryDirectory() as tmp:
                        for n in names:
                            if n.startswith("/") or ".." in n.split("/"):
                                bad.append("holds an unsafe path %s" % n)
                                continue
                            b, more = audit(z.extract(n, tmp))
                            bad += ["%s: %s" % (n, x) for x in b]
                            notes += ["%s: %s" % (n, x) for x in more]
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


def _render_plain(path, page, out, crop):
    """One PDF page without PyMuPDF: pypdfium2, or poppler's pdftoppm."""
    import subprocess
    import tempfile
    dpi = 300 if crop else 150
    with tempfile.TemporaryDirectory() as tmp:
        big = os.path.join(tmp, "p.png")
        try:
            import pypdfium2
            pypdfium2.PdfDocument(path)[page - 1].render(scale=dpi / 72.0).to_pil().save(big)
        except ImportError:
            subprocess.run(["pdftoppm", "-png", "-r", str(dpi), "-f", str(page), "-l", str(page), "-singlefile", path, big[:-4]],
                           check=True, timeout=300)
        render(big, 1, out, crop=crop)
    return "page %d" % page


def render(path, page, out, dpi=130, crop=None):
    """One page of a PDF (from 1), or an image, as a PNG no wider than 1800 px. crop: shares x0,y0,x1,y1."""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".pdf":
        try:
            import fitz
        except ImportError:
            return _render_plain(path, page, out, crop)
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
    if cmd == "intake":
        docs, rules = intake(args[1:], args[0])
        asked = os.path.join(args[0], "work", "question.txt")
        question = ""
        if os.path.isfile(asked):
            with open(asked, encoding="utf-8") as f:
                question = f.read()
        view = overview(docs, rules, args[0], question=question)
        print(view)
        have = view.partition("PYTHON LIBRARIES HERE: ")[2].split("\n")[0].split(", ")
        pdf, seen = next((d for d in docs if d["kind"] == "pdf"), None), -1
        if pdf:
            try:
                render(pdf["path"], 1, os.path.join(args[0], "work", "try.png"))
                seen = 1
            except Exception:
                seen = 0
        print("COUNTS " + json.dumps({
            "can_see_pdf": seen, "overview_chars": len(view), "pdfs": sum(1 for d in docs if d["kind"] == "pdf"),
            "words": sum(d["words"] for d in docs), **{"lib_" + m.lower(): int(m in have) for m in LIBRARIES},
            "docs": len(docs), "docs_read": sum(1 for d in docs if d["words"]),
                                      "pages_to_look": sum(len(d["look"]) for d in docs), "rule_sentences": len(rules),
                                      "docs_flagged": sum(1 for d in docs if d["flags"]),
                                      "docs_broken": sum(1 for d in docs if any("could not" in x for x in d["flags"]))}))
    elif cmd == "sources":
        with open(args[1], encoding="utf-8") as f:
            print(json.dumps([source_check(args[0], *row) for row in json.load(f)]))
    elif cmd == "shown":
        with open(args[0], encoding="utf-8") as f:
            print(json.dumps([shown(*row) for row in json.load(f)]))
    elif cmd == "mentions":
        print(json.dumps(mentions(args[0], json.loads(args[1]))))
    elif cmd == "ghost":
        ghost(args[0], args[1:])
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
