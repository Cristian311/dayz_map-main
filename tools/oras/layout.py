"""Asezarea cladirilor pe cvartale, aceeasi pentru generator (tools/gen_oras.py, in Blender) si pentru editorul de
pe web (server.py o arata inainte de generare): Python pur, aceeasi zona + acelasi seed = aceleasi cladiri."""
import json
import math
import random
from pathlib import Path

import plan_geom as G

_GTA_POOL_CACHE = None
_GTA_SKIP = ("plinth", "burnt", "fireescape", "fire_esc", "stair", "shaft", "elev", "lift",
             "swall", "dcstwal", "airbridge", "sechurhut", "tug", "radaar", "globe", "slod",
             "proxy", "decal", "wall", "fence", "sechut", "thing", "sidebit", "metcan", "canopy",
             "awning", "overhang", "billboard", "crane", "bridge", "pier", "tunnel", "gate", "sign",
             "rail", "pipe", "roof", "shell", "glass", "frame", "scaffold", "truss", "gantry",
             "catwalk", "walkway", "balc", "porch", "patio", "deck", "vent", "duct", "pillar",
             "beam", "strut", "trim", "detail", "_det", "_int", "int_", "emissive", "wreck", "ruin")


def _load_gta_pool():
    """Incarca cladirile reale solide din GTA V (dayzgen/data/catalog.json) grupate pe categorii."""
    global _GTA_POOL_CACHE
    if _GTA_POOL_CACHE is not None:
        return _GTA_POOL_CACHE
    pool = {}
    here = Path(__file__).resolve()
    candidates = [
        here.parents[2] / "dayzgen" / "data" / "catalog.json",
        Path(r"C:\Users\40727\Desktop\3d\dayz_map-main\dayzgen\data\catalog.json"),
    ]
    cat_file = next((p for p in candidates if p.is_file()), None)
    if cat_file:
        try:
            archs = json.loads(cat_file.read_text(encoding="utf-8")).get("archetypes", [])
            for a in archs:
                if "solid" not in (a.get("tags") or []):
                    continue
                name = str(a.get("name", ""))
                low = name.lower()
                if not name or any(s in low for s in _GTA_SKIP):
                    continue
                mn, mx = a.get("min", [0, 0, 0]), a.get("max", [0, 0, 0])
                w, d, h = round(mx[0] - mn[0], 1), round(mx[1] - mn[1], 1), round(mx[2] - mn[2], 1)
                if not (7.5 <= w <= 52.0 and 7.5 <= d <= 52.0 and 4.5 <= h <= 160.0):
                    continue
                # elimina turnuri-lamela / case de scari / fatade subtiri (raport extrem latime/adancime sau inaltime)
                smin, smax = min(w, d), max(w, d)
                if smax / smin > 2.8 or h / smin > 4.2:
                    continue
                pool.setdefault(a.get("cat", "midrise"), []).append({"m": name, "w": w, "d": d, "h": h})
        except (OSError, ValueError):
            pass
    _GTA_POOL_CACHE = pool
    return pool


# stilul fiecarei zone: cladirile variaza natural in latime, etaje, spatiere si magazine
ZONES = {
    # Zone cu cladiri REALE din GTA V (exportate nativ in .ymap: zero cutii procedurale, texturi & lumini Rockstar!)
    "gta_centru": {"mod": "gta", "cats": ["tower", "midrise", "shop"], "retragere": 2.5, "spatiu": (2.0, 6.0),
                   "sol": "trotuar", "copaci": 0.6},
    "gta_urban": {"mod": "gta", "cats": ["midrise", "lowrise", "shop"], "retragere": 2.5, "spatiu": (2.5, 6.5),
                  "sol": "trotuar", "copaci": 0.8},
    "gta_suburbie": {"mod": "gta", "cats": ["house", "lowrise", "garage"], "retragere": 4.5, "spatiu": (4.0, 9.5),
                     "sol": "iarba", "copaci": 1.6},
    "gta_comercial": {"mod": "gta", "cats": ["shop", "lowrise", "midrise"], "retragere": 2.0, "spatiu": (2.0, 5.5),
                      "sol": "trotuar", "copaci": 0.6},
    "gta_industrial": {"mod": "gta", "cats": ["warehouse", "garage"], "retragere": 4.0, "spatiu": (4.0, 9.5),
                       "sol": "asfalt", "copaci": 0.2},
    "mixt_urban": {"mod": "case", "tipuri": ["bloc", "bloc", "magazin", "casa", "vila"], "etaje": (2, 8),
                   "adancime": (11.0, 17.0), "latime": (11.0, 22.0), "retragere": 4.5, "spatiu": (7.0, 15.0),
                   "pereti": ["perete_vila", "perete_caramida", "perete_beton"], "magazine": 0.65,
                   "rezervor": 0.2, "scara": 0.35, "inaltime": (3.1, 3.4), "sol": "iarba", "copaci": 1.8},
    "resort": {"mod": "case", "tipuri": ["turn", "bloc", "magazin", "vila"], "stiluri": ["hotel", "sticla"],
               "etaje": (2, 13), "adancime": (13.0, 22.0), "latime": (14.0, 26.0), "retragere": 6.5,
               "spatiu": (10.0, 20.0), "pereti": ["perete_vila", "perete_beton"], "magazine": 0.85,
               "rezervor": 0.05, "scara": 0.0, "inaltime": (3.3, 3.6), "sol": "iarba", "copaci": 2.2},
    "vile_lux": {"mod": "case", "tipuri": ["vila", "vila", "casa"], "etaje": (1, 2), "adancime": (11.0, 15.0),
                 "latime": (15.0, 22.0), "retragere": 8.0, "spatiu": (12.0, 22.0), "sol": "iarba",
                 "pereti": ["perete_vila"], "copaci": 2.5},
    "lc_caramida": {"mod": "rand", "tipuri": ["bloc"], "etaje": (3, 7), "adancime": (13.0, 17.0),
                    "latime": (9.0, 16.0), "alei": 0.32, "pereti": ["perete_caramida"], "magazine": 0.7,
                    "rezervor": 0.25, "scara": 0.75, "inaltime": (3.0, 3.2), "sol": "trotuar"},
    # turnurile din centru: aerisite, cu variatie mare de inaltime si piete/spatii intre ele
    "centru": {"mod": "case", "tipuri": ["turn", "turn", "bloc", "magazin"], "stiluri": ["hotel", "birouri", "sticla"],
               "etaje": (6, 24), "adancime": (18.0, 26.0), "latime": (18.0, 28.0), "retragere": 5.5,
               "spatiu": (9.0, 18.0), "alei": 0.35, "pereti": ["perete_beton", "perete_vila"], "magazine": 0.85,
               "rezervor": 0.08, "scara": 0.0, "inaltime": (3.3, 3.6), "sol": "trotuar", "copaci": 1.0},
    # blocurile-turn de caramida din Bohan / Bronx ("projects"): izolate, pe gazon, cu copaci intre ele
    "proiecte": {"mod": "case", "tipuri": ["bloc"], "etaje": (10, 18), "adancime": (15.0, 20.0),
                 "latime": (24.0, 38.0), "retragere": 9.0, "spatiu": (15.0, 24.0), "sol": "iarba",
                 "pereti": ["perete_caramida"], "magazine": 0.0, "rezervor": 0.1, "scara": 0.0, "copaci": 1.6},
    "suburbie": {"mod": "case", "tipuri": ["casa", "casa", "vila"], "etaje": (1, 2), "adancime": (9.0, 13.0),
                 "latime": (10.0, 16.0), "retragere": 6.5, "spatiu": (7.0, 14.0), "sol": "iarba", "copaci": 1.8},
    "industrial": {"mod": "case", "tipuri": ["hala"], "etaje": (1, 1), "adancime": (24.0, 36.0),
                   "latime": (20.0, 34.0), "retragere": 8.0, "spatiu": (10.0, 18.0), "sol": "asfalt"},
    # placa de sub parc e tot iarba: iarba GTA (normal.sps cu HardAlphaBlend) are gauri dupa alfa texturii, iar
    # prin ele se vedea trotuarul de dedesubt ca bucati de alee rupte
    "parc": {"mod": "parc", "sol": "iarba"},
    "piateta": {"mod": "piateta", "sol": "trotuar"},
    "parcare": {"mod": "parcare", "sol": "asfalt"},
    "sport": {"mod": "sport", "sol": "asfalt"},
    "gazon": {"mod": "gazon", "sol": "iarba"},
    "gol": {"mod": "gol", "sol": "trotuar"},
    "apa": {"mod": "apa", "sol": "trotuar"},
}


# "Magazine la parter" si "Densitate" alese pe zona / cvartal in editorul web
MAGAZINE = {"niciunul": 0.0, "unele": 0.5, "toate": 1.0}
DENSITATE = {
    "rar": (2.1, 1.45, 0.28),       # (factor spatiu, factor retragere, sansa de loc liber / curte)
    "aerisit": (1.45, 1.2, 0.12),
    "normal": (1.0, 1.0, 0.0),
    "dens": (0.55, 0.75, 0.0),
}


def zone_for(block, Z=None):
    """Stilul zonei cvartalului, cu setarile alese pe marcaj (densitate, etaje min/max, magazine)."""
    if Z is None:
        Z = ZONES.get(block["zona"], ZONES["gol"]) if block.get("valid", True) else ZONES["gol"]
    m = block.get("marcaj") or {}
    out = dict(Z)
    pick = m.get("magazine") or ""
    if pick in MAGAZINE:
        out["magazine"] = MAGAZINE[pick]
    dens = m.get("densitate") or ""
    if dens in DENSITATE and out.get("mod") in ("rand", "case", "gta"):
        sp_k, ret_k, skip_p = DENSITATE[dens]
        out["skip_prob"] = skip_p
        if out["mod"] == "rand" and dens in ("rar", "aerisit"):
            # pe rar/aerisit chiar si blocurile in sir lasa spatii si curti reale intre ele
            out["mod"] = "case"
            out["retragere"] = round(3.5 * ret_k, 1)
            out["spatiu"] = (round(5.0 * sp_k, 1), round(11.0 * sp_k, 1))
        elif out["mod"] in ("case", "gta"):
            s0, s1 = out.get("spatiu", (6.0, 12.0))
            out["spatiu"] = (round(s0 * sp_k, 1), round(s1 * sp_k, 1))
            out["retragere"] = round(out.get("retragere", 5.0) * ret_k, 1)
        else:
            out["alei"] = min(0.85, out.get("alei", 0.2) * sp_k)
    emin = m.get("etaje_min")
    emax = m.get("etaje_max")
    if (emin is not None or emax is not None) and "etaje" in out:
        lo0, hi0 = out["etaje"]
        lo = max(1, int(emin)) if emin not in (None, "") else lo0
        hi = max(lo, int(emax)) if emax not in (None, "") else max(lo, hi0)
        out["etaje"] = (lo, hi)
    return out


def rect(c, t, n, w, d):
    return [G.add(G.add(c, G.mul(t, sx * w / 2)), G.mul(n, sy * d / 2)) for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1))]


def overlap(A, B, tol=0.05):
    """Dreptunghiurile (colturi) se suprapun (cele doar lipite nu)."""
    for poly in (A, B):
        for i in range(4):
            e = G.sub(poly[(i + 1) % 4], poly[i])
            ax = G.norm((-e[1], e[0]))
            pa = [G.dot(p, ax) for p in A]
            pb = [G.dot(p, ax) for p in B]
            if max(pa) <= min(pb) + tol or max(pb) <= min(pa) + tol:
                return False
    return True


def poly_overlap(R, P):
    """Un poligon (dreptunghiul unei cladiri) se suprapune cu altul oarecare."""
    if any(G.inside(p, P) for p in R) or any(G.inside(p, R) for p in P):
        return True
    return any(G.seg_hit(a, b, c, d) for a, b in zip(R, R[1:] + R[:1]) for c, d in zip(P, P[1:] + P[:1]))


def in_rect(pt, b):
    v = G.sub(pt, b["c"])
    return abs(G.dot(v, b["t"])) < b["w"] / 2 and abs(G.dot(v, b["n"])) < b["d"] / 2


def seg_dist(p, a, b):
    ab = G.sub(b, a)
    t = max(0.0, min(1.0, G.dot(G.sub(p, a), ab) / max(G.dot(ab, ab), 1e-12)))
    return G.length(G.sub(p, G.add(a, G.mul(ab, t))))


def fast_inside(poly):
    """G.inside cu muchiile pregatite o data (acelasi rezultat): cvartalele de langa strazi curbe au sute de colturi,
    iar testul se face pentru fiecare colt al fiecarei cladiri incercate. In afara dreptunghiului poligonului: nu."""
    n = len(poly)
    edges = [(poly[i][0], poly[i][1], poly[(i + 1) % n][0], poly[(i + 1) % n][1]) for i in range(n)]
    x0, x1 = min(p[0] for p in poly), max(p[0] for p in poly)
    y0, y1 = min(p[1] for p in poly), max(p[1] for p in poly)

    def test(pt):
        x, y = pt[0], pt[1]
        if x < x0 or x > x1 or y < y0 or y > y1:
            return False
        hit = False
        for ax, ay, bx, by in edges:
            if (ay > y) != (by > y) and x < ax + (y - ay) * (bx - ax) / (by - ay):
                hit = not hit
        return hit
    return test


def fill_block(poly, Z, rng, tex, avoid=None, edges_on=None, heights=None):
    """Cladirile de pe marginile poligonului: fata spre strada, laturile lungi intai; ce nu incape, se suprapune
    sau cade pe ce e de ocolit (avoid(R)) se micsoreaza sau se sare. edges_on = conturul cvartalului: doar
    laturile de pe el primesc cladiri (o zona desenata in interiorul unui cvartal). Intoarce [{c, t, n, w, d, p}]."""
    cx = sum(p[0] for p in poly) / len(poly)
    cy = sum(p[1] for p in poly) / len(poly)
    shrink = [(p[0] + (cx - p[0]) * 0.002, p[1] + (cy - p[1]) * 0.002) for p in poly]
    in_shrink = fast_inside(shrink)
    edges = sorted(((poly[i], poly[(i + 1) % len(poly)]) for i in range(len(poly))),
                   key=lambda e: -G.length(G.sub(e[1], e[0])))
    if edges_on:
        ring = list(zip(edges_on, edges_on[1:] + edges_on[:1]))
        edges = [(a, b) for a, b in edges
                 if min(seg_dist(G.mul(G.add(a, b), 0.5), p, q) for p, q in ring) < 1.5]
    if Z.get("mod") == "gta":
        # Umplere cu cladiri REALE extrase din GTA V (fara cutii procedurale!)
        pool_map = _load_gta_pool()
        cands = [item for cat in Z.get("cats", ["midrise"]) for item in pool_map.get(cat, [])]
        if not cands:
            return []
        setback = Z.get("retragere", 3.0)
        placed = []
        for a, b in edges:
            L = G.length(G.sub(b, a))
            if L < 8.0:
                continue
            t = G.norm(G.sub(b, a))
            n = G.left(t)
            u = rng.uniform(1.0, 3.0)
            while u < L - 6.0:
                rem = L - u
                # Incearca pana la 10 cladiri reale GTA care incap in spatiul ramas
                fit = None
                for _ in range(10):
                    cand = rng.choice(cands)
                    ww, dd = cand["w"], cand["d"]
                    if ww > rem:
                        continue
                    c = G.add(G.add(a, G.mul(t, u + ww / 2)), G.mul(n, setback + dd / 2))
                    R = rect(c, t, n, ww, dd)
                    R_chk = rect(c, t, n, ww + 1.4, dd + 1.4)
                    if (all(in_shrink(pt) for pt in R) and not any(overlap(R_chk, o["R"]) for o in placed)
                            and not (avoid and avoid(R))):
                        fit = (cand, c, R)
                        break
                if fit is None:
                    u += 3.0
                    continue
                cand, c, R = fit
                skip_p = float(Z.get("skip_prob", 0.0))
                if skip_p > 0.0 and rng.random() < skip_p:
                    u += cand["w"] * 0.6 + rng.uniform(*Z.get("spatiu", (3.0, 7.0)))
                    continue
                p = {"tip": "gta", "m": cand["m"], "w": cand["w"], "d": cand["d"], "h": cand["h"],
                     "etaje": max(1, int(round(cand["h"] / 3.5))), "comercial": True}
                placed.append({"c": c, "t": t, "n": n, "w": cand["w"], "d": cand["d"], "R": R, "p": p})
                u += cand["w"] + rng.uniform(*Z.get("spatiu", (2.5, 6.5)))
        return placed
    rand = Z["mod"] == "rand"
    setback = 0.3 if rand else Z["retragere"]
    base = rng.randint(*Z["etaje"])
    palette = rng.sample(Z.get("pereti", [None]), min(2, len(Z.get("pereti", [None]))))
    placed = []
    for a, b in edges:
        L = G.length(G.sub(b, a))
        if L < 7.0:
            continue
        t = G.norm(G.sub(b, a))
        n = G.left(t)
        u = 0.0 if rand else rng.uniform(1.0, 3.0)
        while u < L - 6.0:
            w = rng.uniform(*Z["latime"])
            if rand and L - u - w < 7.0:
                w = L - u
            w = min(w, L - u)
            d = rng.uniform(*Z["adancime"])
            fit = None
            for ww in (w, w * 0.75, w * 0.55):
                if ww < 6.0:
                    break
                for dd in (d, d * 0.75, d * 0.55):
                    if dd < 7.0:
                        break
                    c = G.add(G.add(a, G.mul(t, u + ww / 2)), G.mul(n, setback + dd / 2))
                    R = rect(c, t, n, ww, dd)
                    # Pentru cladiri izolate (case, vile, etc.): rezervam spatiu si pentru prispa/veranda din fata
                    # si margini laterale ca sa nu se infiga veranda in casa vecina
                    R_chk = R if rand else rect(G.sub(c, G.mul(n, 0.9)), t, n, ww + 2.2, dd + 2.2)
                    if (all(in_shrink(pt) for pt in R) and not any(overlap(R_chk, o["R"]) for o in placed)
                            and not (avoid and avoid(R))):
                        fit = (ww, dd, c, R)
                        break
                if fit:
                    break
            if fit is None:
                u += 0.5
                continue
            ww, dd, c, R = fit
            skip_p = float(Z.get("skip_prob", 0.0))
            if skip_p > 0.0 and rng.random() < skip_p:
                u += ww * 0.6 + rng.uniform(*Z.get("spatiu", (6.0, 12.0)))
                continue
            tip = rng.choice(Z["tipuri"])
            lo_f, hi_f = Z["etaje"]
            if tip in ("magazin", "hala"):
                floors = 1
            elif tip in ("casa", "vila"):
                floors = rng.randint(max(1, min(lo_f, 2)), max(1, min(hi_f, 2)))
            elif hi_f > lo_f:
                # variatie reala de inaltime in acelasi cvartal (nu toate cladirile taiate la linie)
                floors = int(round(rng.triangular(lo_f, hi_f, lo_f + (hi_f - lo_f) * 0.42)))
                floors = min(max(floors, lo_f), hi_f)
            else:
                floors = lo_f
            p = {"tip": tip, "latime": round(ww, 2), "adancime": round(dd, 2), "etaje": floors,
                 "inaltime": round(rng.uniform(*Z.get("inaltime", (3.0, 3.0))), 2) if rand else (heights or {}).get(tip, 3.0),
                 "acoperis": "plat" if rand else "auto", "interior": False,
                 "comercial": rng.random() < Z.get("magazine", 0.0), "texturi": tex, "seed": rng.randrange(1, 99999),
                 "perete": rng.choice(palette), "rezervor": Z.get("rezervor", 0.55),
                 "scara_incendiu": Z.get("scara", 0.75)}
            if tip == "turn":
                p["stil"] = rng.choice(Z.get("stiluri", ["hotel"]))
            placed.append({"c": c, "t": t, "n": n, "w": ww, "d": dd, "R": R, "p": p})
            u += ww + (rng.uniform(3.0, 5.0) if rand and rng.random() < Z.get("alei", 0.0)
                       else 0.0 if rand else rng.uniform(*Z["spatiu"]))
    if rand:
        for b in placed:
            b["p"]["lipit"] = [side for side, sgn in (("stanga", -1), ("dreapta", 1))
                               if any(in_rect(G.add(G.add(b["c"], G.mul(b["t"], sgn * (b["w"] / 2 + 0.3))),
                                                    G.mul(b["n"], k * b["d"])), o)
                                      for o in placed if o is not b for k in (-0.3, 0.0, 0.3))]
    return placed


# latime, adancime implicite (ca DEFAULTS din tools/blender_gen_buildings.py) pentru cladirile puse de mana
DEFAULT_SIZE = {"vila": (20.0, 13.0), "casa": (12.0, 9.0), "bloc": (16.0, 20.0), "magazin": (14.0, 12.0),
                "hala": (30.0, 40.0), "turn": (26.0, 24.0)}


def custom_rects(plan):
    """Cladirile puse de mana (plan["cladiri"]): dreptunghiul fiecareia, ocolit de cele generate."""
    out = []
    for k in plan.get("cladiri", []):
        ang = math.radians(float(k.get("r", -90.0)))
        nn = (-math.cos(ang), -math.sin(ang))
        tt = G.right(nn)
        if k.get("tip") in ("gta", "custom_mesh"):
            w, d = float(k.get("w", 14.0)), float(k.get("d", 14.0))
        else:
            q = k.get("p", {})
            tip = q.get("tip") if q.get("tip") in DEFAULT_SIZE else "bloc"
            w, d = float(q.get("latime", DEFAULT_SIZE[tip][0])), float(q.get("adancime", DEFAULT_SIZE[tip][1]))
        c = (float(k["x"]), float(k["y"]))
        out.append({"k": k, "c": c, "t": tt, "n": nn, "w": w, "d": d, "R": rect(c, tt, nn, w, d)})
    return out


def inner_roads(A, poly):
    """Strazile de la sol care intra in cvartal fara sa-l imparta: (puncte, jumatate de latime cu trotuar)."""
    out = []
    inside = fast_inside(poly)
    x0, x1 = min(p[0] for p in poly), max(p[0] for p in poly)
    y0, y1 = min(p[1] for p in poly), max(p[1] for p in poly)
    for r in A["roads"].values():
        if r["nivel"] != "sol" or not r["samples"]:
            continue
        pts = [(s[0], s[1]) for s in r["samples"]]
        if (max(p[0] for p in pts) < x0 or min(p[0] for p in pts) > x1
                or max(p[1] for p in pts) < y0 or min(p[1] for p in pts) > y1):
            continue
        if any(inside(p) for p in pts):
            out.append((pts, r["W"]))
    for J in A["junctions"].values():
        if J.get("nivel") != "sol":
            continue
        jx, jy = J["x"], J["y"]
        if jx < x0 - 20.0 or jx > x1 + 20.0 or jy < y0 - 20.0 or jy > y1 + 20.0:
            continue
        jpts = list(J["asfalt"]) + [p for w in J["trotuare"] for p in w["poligon"]]
        if not inside((jx, jy)) and not any(inside(p) for p in jpts):
            continue
        jr = max((math.hypot(p[0] - jx, p[1] - jy) for p in jpts), default=10.0) + 0.5
        out.append(([(jx, jy), (jx + 0.01, jy)], jr))
    return out


_CACHE = {}     # asezarea fiecarui cvartal, dupa tot ce o schimba: la o strada mutata se refac doar cvartalele ei


def preview(plan, A):
    """Cladirile pe care le va pune generatorul, fara Blender: aceleasi cvartale, zone, seed-uri si ocoliri ca in
    gen_oras.py (fara coridoarele podurilor si tunelurilor). [{R, x, y, r, tip, w, d, etaje, comercial, sters}]"""
    seed = int(plan.get("seed", 1))
    removed = [tuple(p[:2]) for p in plan.get("cladiri_sterse", [])]
    waters = [s["poligon"] for s in A["suprafete"] if s["tip"] == "apa"]
    custom = custom_rects(plan)
    common = json.dumps([seed, waters, [cb["R"] for cb in custom]])

    def avoid_for(own, lines=()):
        # dreptunghiul fiecarei strazi din cvartal (cu marginea de ocolit): cele departe nu se mai masoara
        boxes = [(min(p[0] for p in road) - half - 1.0, min(p[1] for p in road) - half - 1.0,
                  max(p[0] for p in road) + half + 1.0, max(p[1] for p in road) + half + 1.0, road, half)
                 for road, half in lines]

        def avoid(R):
            cx, cy = sum(p[0] for p in R) / 4, sum(p[1] for p in R) / 4
            pts = R + [(cx, cy)] + [G.mul(G.add(p, q), 0.5) for p, q in zip(R, R[1:] + R[:1])]
            if any(G.inside(p, w) for w in waters for p in pts) or any(poly_overlap(R, o) for o in own):
                return True
            px0, px1 = min(p[0] for p in pts), max(p[0] for p in pts)
            py0, py1 = min(p[1] for p in pts), max(p[1] for p in pts)
            for bx0, by0, bx1, by1, road, half in boxes:
                if px1 < bx0 or px0 > bx1 or py1 < by0 or py0 > by1:
                    continue
                if any(seg_dist(p, a, b) < half + 1.0 for a, b in zip(road, road[1:]) for p in pts):
                    return True
            return any(poly_overlap(R, cb["R"]) for cb in custom)
        return avoid

    out = []

    def run(key, poly, Z, make_rng, make_avoid, edges_on=None):
        key = common + key
        if key not in _CACHE:
            if len(_CACHE) > 4000:
                _CACHE.clear()
            rows = []
            for b in fill_block(poly, Z, make_rng(), None, make_avoid(), edges_on):
                c, n, p = b["c"], b["n"], b["p"]
                rows.append({"R": [[round(x, 1), round(y, 1)] for x, y in b["R"]], "x": round(c[0], 1),
                             "y": round(c[1], 1), "r": round(math.degrees(math.atan2(-n[1], -n[0])), 1), "tip": p["tip"],
                             "m": p.get("m"), "h": p.get("h"),
                             "w": round(b["w"], 1), "d": round(b["d"], 1), "etaje": p["etaje"],
                             "comercial": bool(p.get("comercial"))})
            _CACHE[key] = rows
        for row in _CACHE[key]:
            out.append(dict(row, sters=any(G.inside(pt, row["R"]) for pt in removed)))

    for block in A["blocks"]:
        poly = [tuple(p) for p in block["poligon"]]
        if len(poly) < 3 or block["zona"] == "apa":
            continue
        Z = zone_for(block)
        areas = [A["suprafete"][i] for i in block.get("suprafete", [])]
        for sf in areas:
            Zs = ZONES.get(sf["tip"], ZONES["gol"])
            if Zs["mod"] in ("rand", "case", "gta"):
                sp = [tuple(p) for p in sf["poligon"]]
                run(json.dumps(["s", block["id"], sf["tip"], sp, poly]), sp, Zs,
                    lambda sf=sf, bid=block["id"]: random.Random(seed * 7919 + bid * 31 + len(sf["poligon"])),
                    lambda: avoid_for([]), poly)
        if not block["valid"] or Z["mod"] not in ("rand", "case", "gta"):
            continue
        inner = inner_roads(A, poly)
        holes = [a["poligon"] for a in areas]
        run(json.dumps(["b", block["id"], block["zona"], block.get("marcaj"), poly, holes, inner], sort_keys=True), poly, Z,
            lambda bid=block["id"]: random.Random(seed * 1000 + bid), lambda: avoid_for(holes, inner))
    return out
