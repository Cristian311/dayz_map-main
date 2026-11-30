# -*- coding: utf-8 -*-
"""
Cartier in grila, stil Liberty City: bulevarde pe Y, strazi pe X, intersectii la fiecare colt. Cvartalele sunt
de mai multe feluri: inchise (randuri de blocuri pe toate laturile, curte la mijloc), cu doua randuri si o alee
pe mijloc, turn intr-o piateta, parcare, parc. In randuri apar alei intre cladiri (se intra in curti), iar
cladirile sunt mai inalte spre centru. Cu --relief terenul are dealuri line: strazile il urmeaza, cladirile
stau la nivelul strazii din fata lor, cu fundatie de piatra spre vale.

    GENEREAZA_CARTIER.bat  sau  GENERATOR.bat (fereastra cu toate setarile)
    _blender.bat -b -P gen_cartier.py -- --x 3 --y 2 --cvartal 80x50 --relief 8

Bratele intersectiilor de pe margine raman deschise: acolo lipesti piese din kitul de strada de acelasi tip.
Iese in output\\cartiere\\cartier_<seed>.glb + .blend.
"""
import argparse
import json
import math
import random
import runpy
import sys
import time
from pathlib import Path

import bmesh
import bpy
import numpy as np
from mathutils import Vector

TOOLS = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLS / "oras"))
import park_plan as PP  # noqa: E402  aleile parcului: le socoteste la fel si editorul de pe web
st = runpy.run_path(str(TOOLS / "gen_strada.py"), run_name="gen_cartier")
cli, gen = st["cli"], st["gen"]
props = runpy.run_path(str(TOOLS / "gta_props.py"), run_name="gta_props")
TYPES, ZS = st["TYPES"], st["ZS"]
WALLS = ["perete_caramida", "perete_caramida", "perete_vila", "perete_beton"]
# parcuri: props GTA din biblioteca (copac, raza coroanei in m), alese dupa ce au fost randate
PARK_CELL = 0.25
# (model, raza coroanei); fara stejar (17 m), cedru (31 m) si mesteacanul mare (16 m): umpleau cerul de sub ei
PARK_TREES = [("prop_tree_maple_02", 5.0), ("prop_tree_maple_03", 3.0), ("prop_tree_lficus_03", 4.0),
              ("prop_tree_birch_03", 2.5), ("prop_tree_birch_03b", 3.0), ("prop_tree_cedar_s_01", 2.6)]
PARK_TREE_WEIGHTS = [3, 4, 3, 3, 3, 1]
PARK_BUSHES = ["prop_bush_lrg_01", "prop_bush_lrg_02", "prop_bush_med_01", "prop_bush_med_03"]
PARK_NEAT_BUSHES = ["prop_bush_neat_01", "prop_bush_neat_02"]
PARK_FERNS = ["prop_plant_fern_02a", "prop_plant_fern_02b"]
PARK_LAMPS = ["prop_streetlight_02", "prop_streetlight_01"]
PARK_BENCHES = ["prop_bench_01a", "prop_bench_01b", "prop_bench_01c"]
PARK_BINS = ["prop_bin_01a", "prop_bin_05a"]
PARK_PICNIC = ["prop_picnictable_01", "prop_table_03"]
PARK_FOUNTAIN = "prop_fountain2"


def add_piece(coll, materials, name, draw, x, y, angle=0.0, kind="strada"):
    m = gen["Mesh"](materials)
    draw(m)
    obj = m.to_object(name)
    obj["harta_tip"] = kind
    coll.objects.link(obj)
    obj.location = (x, y, 0.0)
    obj.rotation_euler.z = angle
    return obj


def straight(kind, length):
    return lambda m: st["sweep"](m, st["line"](-length / 2, length / 2, -length / 2), st["Road"](m, kind).profile())


_rounded_rect, _curve = PP.rounded_rect, PP.curve


def park_layout(x0, y0, x1, y1, rng, poly=None, auto=True, extra=()):
    """Planul parcului pe o grila de PARK_CELL m: 0 = iarba, 1 = pavaj (margine, alei, piateta), 2 = in afara
    parcului (poly = poligonul cvartalului, sens trigonometric; fara el parcul e dreptunghiul x0..x1, y0..y1).
    Aleile vin din park_plan.park_paths: ale generatorului daca auto (alee pe contur, alei curbe spre o piateta
    rotunda), plus cararile tale din extra. Se tin si ca polilinii, pentru banci."""
    w, d = x1 - x0, y1 - y0
    nx, ny = max(1, int(w / PARK_CELL)), max(1, int(d / PARK_CELL))
    X, Y = np.meshgrid(x0 + (np.arange(nx) + 0.5) * PARK_CELL, y0 + (np.arange(ny) + 0.5) * PARK_CELL)
    mask = np.zeros((ny, nx), np.uint8)
    if poly is None:
        mask[(X < x0 + 1.5) | (X > x1 - 1.5) | (Y < y0 + 1.5) | (Y > y1 - 1.5)] = 1
    else:
        inside = np.zeros(X.shape, bool)
        near_edge = np.full(X.shape, 1e9)
        for (ax, ay), (bx, by) in zip(poly, poly[1:] + poly[:1]):
            inside ^= ((ay > Y) != (by > Y)) & (X < ax + (Y - ay) * (bx - ax) / (by - ay + 1e-12))
            dx, dy = bx - ax, by - ay
            t = np.clip(((X - ax) * dx + (Y - ay) * dy) / max(dx * dx + dy * dy, 1e-9), 0.0, 1.0)
            near_edge = np.minimum(near_edge, (X - ax - t * dx) ** 2 + (Y - ay - t * dy) ** 2)
        mask[~inside] = 2
        mask[inside & (near_edge < 1.5 ** 2)] = 1
    paths, (cx, cy), plaza = PP.park_paths(x0, y0, x1, y1, rng, poly, auto, extra)
    # Varietate intre parcuri: 60% piateta cu fantana, 40% foisor/pavilion octogonal de parc (daca are piateta mare)
    poi = "pavilion" if (plaza >= 4.4 and rng.random() < 0.40) else "fountain"
    for pts, width in paths:
        hw = width / 2
        for (ax, ay), (bx, by) in zip(pts, pts[1:]):
            i0, i1 = max(0, int((min(ax, bx) - hw - x0) / PARK_CELL)), min(nx, int((max(ax, bx) + hw - x0) / PARK_CELL) + 1)
            j0, j1 = max(0, int((min(ay, by) - hw - y0) / PARK_CELL)), min(ny, int((max(ay, by) + hw - y0) / PARK_CELL) + 1)
            if i0 >= i1 or j0 >= j1:
                continue
            px, py = X[j0:j1, i0:i1], Y[j0:j1, i0:i1]
            dx, dy = bx - ax, by - ay
            t = np.clip(((px - ax) * dx + (py - ay) * dy) / max(dx * dx + dy * dy, 1e-9), 0.0, 1.0)
            near = (px - ax - t * dx) ** 2 + (py - ay - t * dy) ** 2 < hw * hw
            sub = mask[j0:j1, i0:i1]
            sub[near & (sub != 2)] = 1
    if plaza > 0:
        mask[((X - cx) ** 2 + (Y - cy) ** 2 < plaza * plaza) & (mask != 2)] = 1
    return {"x0": x0, "y0": y0, "x1": x1, "y1": y1, "mask": mask, "paths": paths, "center": (cx, cy),
            "plaza": plaza, "poly": poly, "loop": auto, "poi": poi}


PARK_MESH = 1.0     # latura grilei de triunghiuri a parcului (aleile au 2.2-2.4 m)


def _seg_dist(X, Y, ax, ay, bx, by):
    dx, dy = bx - ax, by - ay
    t = np.clip(((X - ax) * dx + (Y - ay) * dy) / max(dx * dx + dy * dy, 1e-12), 0.0, 1.0)
    return np.sqrt((X - ax - t * dx) ** 2 + (Y - ay - t * dy) ** 2)


def _seg_min(X, Y, S, off=None, ring=False):
    """Pe toate segmentele S (k x 4: ax, ay, bx, by) odata: distanta minima de la fiecare punct (minus off[k], daca e
    dat) si, cu ring=True, daca punctul e in inelul lor (par-impar). Aceleasi formule ca _seg_dist, deci aceleasi
    valori; un segment odata (bucla Python) facea 4 milioane de apeluri numpy pe un oras si lua 2 minute."""
    shape = np.shape(X)
    x = np.asarray(X, float).reshape(-1, 1)
    y = np.asarray(Y, float).reshape(-1, 1)
    n = x.shape[0]
    dist, inside = np.full(n, 1e9), np.zeros(n, bool)
    if len(S) and n:
        ax, ay, bx, by = S[:, 0], S[:, 1], S[:, 2], S[:, 3]
        dx, dy = bx - ax, by - ay
        l2 = np.maximum(dx * dx + dy * dy, 1e-12)
        step = max(1, 1_000_000 // len(S))         # bucati de puncte: cel mult ~8 MB pe matrice
        for i in range(0, n, step):
            xs, ys = x[i:i + step], y[i:i + step]
            t = np.clip(((xs - ax) * dx + (ys - ay) * dy) / l2, 0.0, 1.0)
            d = np.sqrt((xs - ax - t * dx) ** 2 + (ys - ay - t * dy) ** 2)
            if off is not None:
                d = d - off
            dist[i:i + step] = d.min(axis=1)
            if ring:
                cross = ((ay > ys) != (by > ys)) & (xs < ax + (ys - ay) * (bx - ax) / (by - ay + 1e-12))
                inside[i:i + step] = (cross.sum(axis=1) % 2) == 1
    return dist.reshape(shape), inside.reshape(shape)


def _field_segs(L):
    """Segmentele parcului ca matrice numpy (conturul, gaurile, strazile taiate, aleile), facute o data pe parc."""
    poly, holes, cut, paths = L.get("poly"), L.get("holes", ()), L.get("cut", ()), L["paths"]
    sig = (len(poly or ()), len(holes), len(cut), len(paths))
    cached = L.get("_segs")
    if cached and cached[0] == sig:
        return cached[1]

    def ring(pts):
        pts = list(pts)
        return np.array([(a[0], a[1], b[0], b[1]) for a, b in zip(pts, pts[1:] + pts[:1])], float).reshape(-1, 4)

    def chains(lines, off):
        segs = [(a[0], a[1], b[0], b[1]) for pts, _w in lines for a, b in zip(pts, pts[1:])]
        offs = [off(w) for pts, w in lines for _ in range(max(0, len(pts) - 1))]
        return np.array(segs, float).reshape(-1, 4), np.array(offs, float)

    data = {"poly": ring(poly) if poly else None, "holes": [ring(h) for h in holes],
            "cut": chains(cut, float), "paths": chains(paths, lambda w: w / 2)}
    L["_segs"] = (sig, data)
    return data


def _cut_dist(L, X, Y):
    """Distanta pana la marginea strazilor taiate din parc (negativa pe strada)."""
    S, off = _field_segs(L)["cut"]
    return _seg_min(X, Y, S, off)[0]


def park_cut(L, lines):
    """Strazile care intra in parc fara sa-l imparta (fundaturi, bucle din cvartal): parcul le ocoleste, cu o
    margine de pavaj langa ele. lines = [(puncte xy, jumatatea latimii strazii cu trotuar)]."""
    L["cut"] = [([tuple(p[:2]) for p in pts], float(half)) for pts, half in lines if len(pts) >= 2]
    if not L["cut"]:
        return
    mask = L["mask"]
    ny, nx = mask.shape
    X, Y = np.meshgrid(L["x0"] + (np.arange(nx) + 0.5) * PARK_CELL, L["y0"] + (np.arange(ny) + 0.5) * PARK_CELL)
    d = _cut_dist(L, X, Y)
    mask[(d < 0) & (mask != 2)] = 2              # strada: nici copaci, nici banci
    mask[(d >= 0) & (d < 1.5) & (mask == 0)] = 1


def park_holes(L, holes):
    """Suprafetele desenate in parc (parcare, piateta, teren de sport) au prioritate: parcul le ocoleste (iarba se
    opreste la o margine de pavaj de 1.5 m), iar copacii si bancile nu se pun pe ele."""
    L["holes"] = [[tuple(p[:2]) for p in h] for h in holes if len(h) >= 3]
    if not L["holes"]:
        return
    mask = L["mask"]
    ny, nx = mask.shape
    X, Y = np.meshgrid(L["x0"] + (np.arange(nx) + 0.5) * PARK_CELL, L["y0"] + (np.arange(ny) + 0.5) * PARK_CELL)
    for hole in L["holes"]:
        edge = np.full(X.shape, 1e9)
        inside = np.zeros(X.shape, bool)
        for (ax, ay), (bx, by) in zip(hole, hole[1:] + hole[:1]):
            edge = np.minimum(edge, _seg_dist(X, Y, ax, ay, bx, by))
            inside ^= ((ay > Y) != (by > Y)) & (X < ax + (Y - ay) * (bx - ax) / (by - ay + 1e-12))
        mask[inside] = 2
        mask[~inside & (edge < 1.5) & (mask == 0)] = 1


def park_fields(L, X, Y):
    """(in, pav) in punctele X, Y: in > 0 inauntrul parcului, pav < 0 pe pavaj (margine, alei, piateta).
    Distante in metri, deci marginile iarba/alee se taie exact pe curba, nu in trepte."""
    x0, y0, x1, y1, poly = L["x0"], L["y0"], L["x1"], L["y1"], L.get("poly")
    S = _field_segs(L)
    if poly:
        edge, inside = _seg_min(X, Y, S["poly"], ring=True)
        fin = np.where(inside, edge, -edge)
    else:
        fin = np.minimum(np.minimum(X - x0, x1 - X), np.minimum(Y - y0, y1 - Y))
    for H in S["holes"]:
        edge, inside = _seg_min(X, Y, H, ring=True)
        fin = np.minimum(fin, np.where(inside, -edge, edge))
    if len(S["cut"][0]):
        fin = np.minimum(fin, _seg_min(X, Y, *S["cut"])[0])
    pav = fin - 1.5
    if len(S["paths"][0]):
        pav = np.minimum(pav, _seg_min(X, Y, *S["paths"])[0])
    cx, cy = L["center"]
    if L["plaza"] > 0:      # fara piateta cand parcul are doar cararile tale
        pav = np.minimum(pav, np.sqrt((X - cx) ** 2 + (Y - cy) ** 2) - L["plaza"])
    return fin, pav


def _clip(poly, vals, keep_pos, cut, field):
    """Partea poligonului (varfuri + valori ale campului) cu valoarea > 0 (keep_pos) sau <= 0. Punctul de pe o
    latura se calculeaza cu capetele in ordine fixa, deci doua triunghiuri vecine il obtin identic."""
    out = []
    n = len(poly)
    for k in range(n):
        p, q, a, b = poly[k], poly[(k + 1) % n], vals[k], vals[(k + 1) % n]
        if (a > 0) == keep_pos:
            out.append(p)
        if (a > 0) != (b > 0):
            key = (p, q) if p <= q else (q, p)
            if key not in cut:
                (u, fu), (w, fw) = (p, a), (q, b)
                if p > q:
                    (u, fu), (w, fw) = (w, fw), (u, fu)
                t = fu / (fu - fw)
                cut[key] = (u[0] + (w[0] - u[0]) * t, u[1] + (w[1] - u[1]) * t)
            out.append(cut[key])
    return out


def plate_layout(poly, holes=(), lines=()):
    """Plan pentru park_draw(L, role): placa unui cvartal fara gauri (suprafetele desenate in el) si fara
    coridoarele strazilor din el (fundaturi, alei), taiate exact. Cu triunghiurile vechi, placa acoperea aleea la
    aceeasi inaltime cu trotuarul ei si in joc cele doua clipeau (triunghiuri rupte)."""
    xs, ys = [p[0] for p in poly], [p[1] for p in poly]
    return {"x0": min(xs), "y0": min(ys), "x1": max(xs), "y1": max(ys), "poly": [tuple(p[:2]) for p in poly],
            "holes": [[tuple(p[:2]) for p in h] for h in holes], "paths": [], "center": (1e9, 1e9), "plaza": 0.0,
            "step": 2.0,        # fara alei de urmarit: 2 m ajung (la 1 m un cvartal mare avea 65 000 de fete)
            "cut": [([tuple(p[:2]) for p in pts], float(half)) for pts, half in lines if len(pts) >= 2]}


def park_draw(L, role=None, z=ZS):
    """role = un singur material (placa din plate_layout), fara alei; altfel parcul cu iarba si pavaj."""
    return _park_draw(L, role, z)


def _park_draw(L, role, z):
    """Parcul ca o singura placa: o grila de triunghiuri de PARK_MESH m, taiata dupa campurile lui park_fields
    in iarba si pavaj. Varfurile de pe laturi sunt comune, deci pe deal suprafata ramane neteda (fara trepte si
    fara crapaturi in care se loveau rotile)."""
    def draw(m):
        x0, y0, x1, y1 = L["x0"], L["y0"], L["x1"], L["y1"]
        step = L.get("step", PARK_MESH)
        nx, ny = max(1, math.ceil((x1 - x0) / step)), max(1, math.ceil((y1 - y0) / step))
        gx, gy = np.linspace(x0, x1, nx + 1), np.linspace(y0, y1, ny + 1)
        X, Y = np.meshgrid(gx, gy)
        fin, pav = park_fields(L, X, Y)
        cut_in, cut_pav, cut_kerb, memo = {}, {}, {}, {}

        def field(pts):
            miss = [p for p in pts if p not in memo]
            if miss:
                a, b = park_fields(L, np.array([p[0] for p in miss]), np.array([p[1] for p in miss]))
                for p, fa, fb in zip(miss, a, b):
                    memo[p] = (float(fa), float(fb))
            return [memo[p] for p in pts]

        for j in range(ny):
            for i in range(nx):
                c = [(i, j), (i + 1, j), (i + 1, j + 1), (i, j + 1)]
                if all(fin[b, a] <= 0 for a, b in c):
                    continue
                for tri_ in ((c[0], c[1], c[2]), (c[0], c[2], c[3])) if (i + j) % 2 == 0 else \
                        ((c[0], c[1], c[3]), (c[1], c[2], c[3])):
                    pts = [(float(gx[a]), float(gy[b])) for a, b in tri_]
                    for p, (a, b) in zip(pts, tri_):
                        memo[p] = (float(fin[b, a]), float(pav[b, a]))
                    part = _clip(pts, [v[0] for v in field(pts)], True, cut_in, 0)
                    if len(part) < 3:
                        continue
                    fv = [v[1] for v in field(part)]
                    if role:
                        m.face([Vector((px, py, z)) for px, py in part], role)
                        continue
                    # Pavaj (pav <= 0), bordura de piatra de 28 cm (0 < pav <= 0.28), iarba (pav > 0.28)
                    pav_piece = _clip(part, fv, False, cut_pav, 1)
                    if len(pav_piece) >= 3:
                        m.face([Vector((px, py, z)) for px, py in pav_piece], "trotuar")
                    out_piece = _clip(part, fv, True, cut_pav, 1)
                    if len(out_piece) >= 3:
                        fk = [v[1] - 0.28 for v in field(out_piece)]
                        kerb_piece = _clip(out_piece, fk, False, cut_kerb, 2)
                        if len(kerb_piece) >= 3:
                            m.face([Vector((px, py, z)) for px, py in kerb_piece], "bordura")
                        grass_piece = _clip(out_piece, fk, True, cut_kerb, 2)
                        if len(grass_piece) >= 3:
                            m.face([Vector((px, py, z)) for px, py in grass_piece], "iarba")

        # Gard scund perimetral de parc (stil Middle Park / Central Park) intrerupt curat la intrarile aleilor
        if role is None and "mask" in L:
            def wall_seg(ax, ay, bx, by, h_wall=0.58, half_t=0.17):
                dx, dy = bx - ax, by - ay
                Lseg = math.hypot(dx, dy)
                if Lseg < 0.25:
                    return
                ux, uy = dx / Lseg, dy / Lseg
                nx_, ny_ = -uy, ux
                # Corpul zidului + coronament lat de piatra ('bordura')
                for t_off, z0, z1, mat_role in ((half_t, z - 0.25, z + h_wall - 0.10, "soclu"),
                                                (half_t + 0.05, z + h_wall - 0.10, z + h_wall, "bordura")):
                    p0 = (ax + nx_ * t_off, ay + ny_ * t_off)
                    p1 = (bx + nx_ * t_off, by + ny_ * t_off)
                    p2 = (bx - nx_ * t_off, by - ny_ * t_off)
                    p3 = (ax - nx_ * t_off, ay - ny_ * t_off)
                    m.face([Vector((p[0], p[1], z1)) for p in (p0, p1, p2, p3)], mat_role)
                    for u, v in ((p0, p1), (p1, p2), (p2, p3), (p3, p0)):
                        m.quad(Vector((u[0], u[1], z0)), Vector((v[0], v[1], z0)),
                               Vector((v[0], v[1], z1)), Vector((u[0], u[1], z1)), mat_role)

            def wall_pier(px, py):
                m.box(px - 0.28, py - 0.28, z - 0.25, px + 0.28, py + 0.28, z + 0.84, "soclu")
                m.box(px - 0.34, py - 0.34, z + 0.84, px + 0.34, py + 0.34, z + 0.96, "bordura")

            if L.get("poly"):
                cx_p = sum(p[0] for p in L["poly"]) / len(L["poly"])
                cy_p = sum(p[1] for p in L["poly"]) / len(L["poly"])
                ring = []
                for px, py in L["poly"]:
                    dl = math.hypot(px - cx_p, py - cy_p) or 1.0
                    ring.append((px + (cx_p - px) * (1.75 / dl), py + (cy_p - py) * (1.75 / dl)))
            else:
                ring = [(x0 + 1.65, y0 + 1.65), (x1 - 1.65, y0 + 1.65), (x1 - 1.65, y1 - 1.65), (x0 + 1.65, y1 - 1.65)]

            for a, b in zip(ring, ring[1:] + ring[:1]):
                elen = math.hypot(b[0] - a[0], b[1] - a[1])
                steps_w = max(1, int(elen / 2.6))
                prev_on = False
                for k in range(steps_w):
                    t0, t1 = k / steps_w, (k + 1) / steps_w
                    ax, ay = a[0] + (b[0] - a[0]) * t0, a[1] + (b[1] - a[1]) * t0
                    bx, by = a[0] + (b[0] - a[0]) * t1, a[1] + (b[1] - a[1]) * t1
                    mx, my = (ax + bx) * 0.5, (ay + by) * 0.5
                    # Zidul apare doar pe marginile cu iarba; se deschide automat unde intra o alee
                    is_open = not _grass(L, mx, my, 0.55)
                    if not is_open:
                        if not prev_on:
                            wall_pier(ax, ay)
                        wall_seg(ax, ay, bx, by)
                        prev_on = True
                    else:
                        if prev_on:
                            wall_pier(ax, ay)
                        prev_on = False
                if prev_on:
                    wall_pier(b[0], b[1])

            # Foisor octogonal de parc (cand parcul are POI = 'pavilion' in piateta centrala)
            if L.get("poi") == "pavilion" and L.get("plaza", 0) >= 4.2:
                pcx, pcy = L["center"]
                R_base, R_roof = 2.65, 3.15
                sides = 8
                pts_b = [(pcx + R_base * math.cos(2 * math.pi * i / sides),
                          pcy + R_base * math.sin(2 * math.pi * i / sides)) for i in range(sides)]
                pts_r = [(pcx + R_roof * math.cos(2 * math.pi * i / sides),
                          pcy + R_roof * math.sin(2 * math.pi * i / sides)) for i in range(sides)]
                # Treapta + platforma octogonala de piatra
                m.face([Vector((p[0], p[1], z + 0.24)) for p in pts_b], "trotuar")
                for u, v in zip(pts_b, pts_b[1:] + pts_b[:1]):
                    m.quad(Vector((u[0], u[1], z - 0.15)), Vector((v[0], v[1], z - 0.15)),
                           Vector((v[0], v[1], z + 0.24)), Vector((u[0], u[1], z + 0.24)), "bordura")
                # 8 stalpi perimetrali + balustrada scunda (cu 2 intrari deschise)
                for i, (px, py) in enumerate(pts_b):
                    m.box(px - 0.11, py - 0.11, z + 0.24, px + 0.11, py + 0.11, z + 3.15, "soclu")
                    if i not in (0, 4):
                        nx_p, ny_p = pts_b[(i + 1) % sides]
                        wall_seg(px, py, nx_p, ny_p, h_wall=1.02, half_t=0.07)
                # Acoperis piramidal octogonal cu streasina
                apex = Vector((pcx, pcy, z + 4.55))
                for u, v in zip(pts_r, pts_r[1:] + pts_r[:1]):
                    m.face([Vector((u[0], u[1], z + 3.12)), Vector((v[0], v[1], z + 3.12)), apex], "acoperis_ardezie")
                    m.quad(Vector((u[0], u[1], z + 3.00)), Vector((v[0], v[1], z + 3.00)),
                           Vector((v[0], v[1], z + 3.12)), Vector((u[0], u[1], z + 3.12)), "bordura")

        if L.get("poly"):
            poly = L["poly"]
            for a, b in zip(poly, poly[1:] + poly[:1]):
                st["vwall"](m, a, b, -0.4, z, role or "trotuar", (b[1] - a[1], a[0] - b[0]))
        else:
            for side in ("-x", "+x", "-y", "+y"):
                a, b, n = st["edge"](x0, y0, x1, y1, side)
                st["vwall"](m, a, b, 0.0, z, role or "trotuar", n)
    return draw


def _grass(L, x, y, clear):
    """Iarba in (x, y) si nicio alee mai aproape de `clear` m."""
    mask = L["mask"]
    i, j = int((x - L["x0"]) / PARK_CELL), int((y - L["y0"]) / PARK_CELL)
    r = int(math.ceil(clear / PARK_CELL))
    if i - r < 0 or j - r < 0 or i + r >= mask.shape[1] or j + r >= mask.shape[0]:
        return False
    return not mask[j - r:j + r + 1, i - r:i + r + 1].any()


def _walk(pts, rng, first, gap):
    """Puncte (x, y, directie) de-a lungul poliliniei, la distante aleatoare intre gap[0] si gap[1]."""
    at, acc = first, 0.0
    for (ax, ay), (bx, by) in zip(pts, pts[1:]):
        seg = math.hypot(bx - ax, by - ay)
        if seg < 1e-6:
            continue
        while at <= acc + seg:
            t = (at - acc) / seg
            yield ax + (bx - ax) * t, ay + (by - ay) * t, (bx - ax) / seg, (by - ay) / seg
            at += rng.uniform(*gap)
        acc += seg


def park_props(coll, L, rng, ground):
    """Mobilier & vegetatie stratificata de parc: fantana (sau foisor in mesh), felinare de parc, banci + cosuri,
    tufisuri tunse la piateta, copaci cu ferigi/tufe joase la baza, mese picnic pe peluze."""
    avail = set(props["load"]([n for n, _r in PARK_TREES] + PARK_BUSHES + PARK_NEAT_BUSHES + PARK_FERNS
                              + PARK_LAMPS + PARK_BENCHES + PARK_BINS + PARK_PICNIC + [PARK_FOUNTAIN]))
    trees = [(t, w) for t, w in zip(PARK_TREES, PARK_TREE_WEIGHTS) if t[0] in avail]
    bushes = [b for b in PARK_BUSHES if b in avail]
    neat_bushes = [b for b in PARK_NEAT_BUSHES if b in avail]
    ferns = [f for f in PARK_FERNS if f in avail]
    lamps = [lm for lm in PARK_LAMPS if lm in avail]
    benches = [b for b in PARK_BENCHES if b in avail]
    bins = [b for b in PARK_BINS if b in avail]
    picnic = [p for p in PARK_PICNIC if p in avail]
    placed = []

    def free(x, y, r):
        return all((x - a) ** 2 + (y - b) ** 2 >= (r + c) ** 2 for a, b, c in placed)

    def put(name, x, y, rot, r):
        props["place"](coll, name, x, y, ground(x, y), rot)
        placed.append((x, y, r))

    def put_understory(tx, ty):
        """Stratificare vegetatie la baza copacului (ferigi / tufe joase) ca sa ascunda taitura trunchi-iarba."""
        foliage = ferns or neat_bushes
        if not foliage:
            return
        for _ in range(rng.randint(1, 2)):
            ang = rng.uniform(0, 2 * math.pi)
            dist = rng.uniform(0.85, 1.55)
            fx, fy = tx + math.cos(ang) * dist, ty + math.sin(ang) * dist
            if _grass(L, fx, fy, 0.75) and free(fx, fy, 0.55):
                put(rng.choice(foliage), fx, fy, rng.uniform(0, 2 * math.pi), 0.55)

    def pick():
        return rng.choices([t for t, _w in trees], [w for _t, w in trees])[0]

    x0, y0, x1, y1 = L["x0"], L["y0"], L["x1"], L["y1"]
    cx, cy = L["center"]
    plaza = L["plaza"] > 0      # fara piateta cand parcul are doar cararile tale
    is_pavilion = L.get("poi") == "pavilion" and L["plaza"] >= 4.2
    if PARK_FOUNTAIN in avail and plaza and not is_pavilion:
        put(PARK_FOUNTAIN, cx, cy, rng.uniform(0, 2 * math.pi), 1.4)

    # Felinare ornamentale de parc: 4 simetrice in jurul piatetei + alternat de-a lungul aleilor
    lamp = lamps[0] if lamps else None
    if lamp:
        if plaza:
            for k in range(4):
                a = math.pi / 4 + k * math.pi / 2
                lx, ly = cx + (L["plaza"] + 1.5) * math.cos(a), cy + (L["plaza"] + 1.5) * math.sin(a)
                if _grass(L, lx, ly, 0.45) and free(lx, ly, 0.8):
                    put(lamp, lx, ly, a + math.pi, 0.8)
        for p_idx, (pts, width) in enumerate(L["paths"]):
            side_i = 0
            for x, y, tx, ty in _walk(pts, rng, rng.uniform(5.0, 9.0), (14.0, 19.0)):
                side = 1 if (side_i + p_idx) % 2 == 0 else -1
                side_i += 1
                nx_, ny_ = -ty * side, tx * side
                lx, ly = x + nx_ * (width / 2 + 0.9), y + ny_ * (width / 2 + 0.9)
                if _grass(L, lx, ly, 0.45) and free(lx, ly, 1.0):
                    put(lamp, lx, ly, math.atan2(-ny_, -nx_), 1.0)

    # Tufisuri tunse ornamentale la cele 4 colturi ale piatetei (strict pe iarba)
    if neat_bushes and plaza:
        for k in range(4):
            a = math.pi / 4 + k * math.pi / 2
            sx, sy = cx + (L["plaza"] + 2.6) * math.cos(a), cy + (L["plaza"] + 2.6) * math.sin(a)
            if _grass(L, sx, sy, 0.85) and free(sx, sy, 1.0):
                put(neat_bushes[k % len(neat_bushes)], sx, sy, rng.uniform(0, 2 * math.pi), 1.0)

    bench = rng.choice(benches) if benches else None   # acelasi model de banca in tot parcul
    if bench:
        face = props["facing"](bench)
        a0 = rng.uniform(0, 2 * math.pi)
        for k in range(4 if plaza else 0):
            a = a0 + k * math.pi / 2
            x, y = cx + (L["plaza"] + 0.95) * math.cos(a), cy + (L["plaza"] + 0.95) * math.sin(a)
            if _grass(L, x, y, 0.35) and free(x, y, 1.2):
                put(bench, x, y, a + math.pi - face, 1.2)
        for pts, width in L["paths"]:
            for x, y, tx, ty in _walk(pts, rng, rng.uniform(4.0, 9.0), (11.0, 17.0)):
                side = rng.choice((-1, 1))
                nx_, ny_ = -ty * side, tx * side
                bx, by = x + nx_ * (width / 2 + 0.85), y + ny_ * (width / 2 + 0.85)
                if not (_grass(L, bx, by, 0.45) and free(bx, by, 1.5)):
                    continue
                put(bench, bx, by, math.atan2(-ny_, -nx_) - face, 1.5)
                if bins and rng.random() < 0.45:
                    ex, ey = bx + tx * 1.9, by + ty * 1.9
                    if _grass(L, ex, ey, 0.25) and free(ex, ey, 0.55):
                        put(rng.choice(bins), ex, ey, rng.uniform(0, 2 * math.pi), 0.55)

    area = (x1 - x0) * (y1 - y0)
    # Zona de picnic pe peluze deschise in parcuri medii/mari
    if picnic and area >= 1400:
        for _ in range(min(4, max(1, int(area / 1200)))):
            for _try in range(20):
                px, py = rng.uniform(x0 + 6.0, x1 - 6.0), rng.uniform(y0 + 6.0, y1 - 6.0)
                if _grass(L, px, py, 2.8) and free(px, py, 2.6):
                    put(rng.choice(picnic), px, py, rng.uniform(0, 2 * math.pi), 2.6)
                    break

    if trees:
        loop, width = L["paths"][0] if L.get("loop", True) and L["paths"] else ([], 0.0)
        small = [t for t, _w in trees if t[1] <= 3.5]
        avenue = rng.choice(small)[0] if small else pick()[0]
        for x, y, tx, ty in _walk(loop, rng, rng.uniform(3.0, 8.0), (11.0, 15.0)):
            for side in (-1, 1):
                ax, ay = x - ty * side * (width / 2 + 2.8), y + tx * side * (width / 2 + 2.8)
                if _grass(L, ax, ay, 1.8) and free(ax, ay, 3.0):
                    put(avenue, ax, ay, rng.uniform(0, 2 * math.pi), 3.0)
                    put_understory(ax, ay)
        for _ in range(max(3, int(area / 650))):
            spot = next(((gx, gy) for gx, gy in ((rng.uniform(x0, x1), rng.uniform(y0, y1)) for _ in range(30))
                         if _grass(L, gx, gy, 4.0)), None)
            if spot is None:
                continue
            name, r = pick()
            for _ in range(rng.randint(3, 6)):
                if rng.random() < 0.25:
                    name, r = pick()
                x, y = spot[0] + rng.gauss(0, 4.5), spot[1] + rng.gauss(0, 4.5)
                if _grass(L, x, y, 2.5) and free(x, y, r * 0.6) and x0 + r < x < x1 - r and y0 + r < y < y1 - r:
                    put(name, x, y, rng.uniform(0, 2 * math.pi), r * 0.6)
                    put_understory(x, y)
        for _ in range(int(area / 450)):
            name, r = pick()
            x, y = rng.uniform(x0 + r, x1 - r), rng.uniform(y0 + r, y1 - r)
            if _grass(L, x, y, 3.0) and free(x, y, r * 0.7):
                put(name, x, y, rng.uniform(0, 2 * math.pi), r * 0.7)
                put_understory(x, y)
    bush_pool = neat_bushes + bushes
    for _ in range(int(2 * ((x1 - x0) + (y1 - y0)) / 7) if bush_pool else 0):
        x, y = rng.uniform(x0, x1), rng.uniform(y0, y1)
        if _grass(L, x, y, 1.0) and not _grass(L, x, y, 2.6) and free(x, y, 1.4):
            put(rng.choice(bush_pool), x, y, rng.uniform(0, 2 * math.pi), 1.4)


def lot_ground(x0, y0, x1, y1, kind, rng):
    """Placa cvartalului la nivelul trotuarului (parcare = asfalt cu locuri); parcul e o singura placa cu iarba si
    alei. Intoarce (desen, planul parcului sau None)."""
    if kind == "parc":
        layout = park_layout(x0, y0, x1, y1, rng)
        return park_draw(layout), layout

    def draw(m):
        m.box(x0, y0, 0.0, x1, y1, ZS, "asfalt" if kind == "parcare" else "trotuar")
        z = ZS + 0.012

        def q(a0, b0, a1, b1, role):
            m.quad(Vector((a0, b0, z)), Vector((a1, b0, z)), Vector((a1, b1, z)), Vector((a0, b1, z)), role)

        if kind == "parcare":
            cy = (y0 + y1) / 2
            rows = [(y0 + 0.8, y0 + 5.8), (y1 - 5.8, y1 - 0.8)]
            if y1 - y0 >= 34.0:
                rows += [(cy - 5.2, cy - 0.2), (cy + 0.2, cy + 5.2)]
            for b0, b1 in rows:
                x = x0 + 1.5
                while x <= x1 - 1.5:
                    q(x - 0.06, b0, x + 0.06, b1, "marcaj_alb")
                    x += 2.6
    return draw, None


def heightfield(seed, amp, wavelength):
    """Dealuri line: cateva unde lungi cu directii si faze dupa seed; intre -amp si +amp (m)."""
    if amp <= 0:
        return None
    r = random.Random(seed * 31 + 7)
    waves = []
    for k in range(4):
        ang = r.uniform(0.0, math.pi)
        lam = wavelength * r.uniform(0.75, 1.35) / (1.0 + 0.6 * k)
        waves.append((math.cos(ang) * 2 * math.pi / lam, math.sin(ang) * 2 * math.pi / lam,
                      r.uniform(0.0, 2 * math.pi), 1.0 / (1.0 + k)))
    total = sum(w[3] for w in waves)
    return lambda x, y: amp * sum(w * math.sin(kx * x + ky * y + ph) for kx, ky, ph, w in waves) / total


def drape(obj, h, max_edge=2.5):
    """Imparte fetele mari si ridica fiecare varf la inaltimea terenului din punctul lui. Varfurile care se
    suprapun se unesc intai, altfel fetele vecine se impart diferit si pe deal apar crapaturi si trepte."""
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-4)
    for _ in range(10):
        long = [e for e in bm.edges if e.calc_length() > max_edge]
        if not long:
            break
        bmesh.ops.subdivide_edges(bm, edges=long, cuts=1, use_grid_fill=True)
    mw = obj.matrix_world
    for v in bm.verts:
        w = mw @ v.co
        v.co.z += h(w.x, w.y)
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()


def settle(obj, h, coll, materials):
    """Cladirea la nivelul strazii din fata ei; dedesubt fundatie pana sub punctul cel mai jos al terenului."""
    p = json.loads(obj["harta_gen"])
    hw, hd = p["latime"] / 2, p["adancime"] / 2
    mw = obj.matrix_world.copy()
    front = mw @ Vector((0.0, -hd, 0.0))
    zf = h(front.x, front.y)
    zmin = min(h(*(mw @ Vector((sx * hw, sy * hd, 0.0))).xy) for sx in (-1, 1) for sy in (-1, 1))
    obj.location.z += zf
    m = gen["Mesh"](materials)
    m.box(-hw, -hd, -(zf - zmin + 0.6), hw, hd, 0.0, "soclu")
    base = m.to_object(obj.name + "_fundatie")
    base["harta_tip"] = "fundatie"
    coll.objects.link(base)
    base.parent = obj


def main():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    ap = argparse.ArgumentParser()
    ap.add_argument("--x", type=int, default=3, help="cvartale pe X")
    ap.add_argument("--y", type=int, default=2, help="cvartale pe Y")
    ap.add_argument("--cvartal", default="80x50", help="marimea unui cvartal fara strazi, in m (X x Y)")
    ap.add_argument("--bulevard", default="artera", choices=list(TYPES), help="drumurile pe Y")
    ap.add_argument("--strada", default="strada", choices=list(TYPES), help="drumurile pe X")
    ap.add_argument("--etaje-min", type=int, default=3)
    ap.add_argument("--etaje-max", type=int, default=9)
    ap.add_argument("--alei", type=float, default=0.3, help="sansa unei alei intre doua cladiri")
    ap.add_argument("--doua-randuri", type=float, default=0.2, help="sansa: cvartal cu doua randuri si alee")
    ap.add_argument("--turnuri", type=float, default=0.06, help="sansa: turn intr-o piateta")
    ap.add_argument("--parcari", type=float, default=0.06, help="sansa: parcare")
    ap.add_argument("--parcuri", type=float, default=0.12, help="sansa: parc")
    ap.add_argument("--relief", type=float, default=0.0, help="cat urca si coboara terenul (m); 0 = plat")
    ap.add_argument("--netezime", type=float, default=250.0, help="lungimea dealurilor (m); mai mare = mai lin")
    ap.add_argument("--texturi", default="gta", choices=["gta", "simple"])
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--out", default=str(TOOLS.parent / "output" / "cartiere"))
    a = ap.parse_args(argv)
    seed = a.seed or random.randint(1, 99999)
    rng = random.Random(seed)
    t0 = time.time()

    bx, by = (float(v) for v in a.cvartal.lower().split("x"))
    rv, sv = TYPES[a.bulevard][:2]
    rh, sh = TYPES[a.strada][:2]
    wv, wh = rv + 2 * sv, rh + 2 * sh
    px, py = bx + wv, by + wh
    xs = [i * px - a.x * px / 2 for i in range(a.x + 1)]
    ys = [j * py - a.y * py / 2 for j in range(a.y + 1)]

    cli["clear_scene"]()
    name = f"cartier_{seed}"
    top = bpy.data.collections.new(name)
    bpy.context.scene.collection.children.link(top)
    roads, lots, houses = (bpy.data.collections.new(n) for n in ("Strazi", "Curti si parcuri", "Cladiri"))
    for c in (roads, lots, houses):
        top.children.link(c)
    materials = gen["Materials"](a.texturi, random.Random(seed))

    cross = lambda m: st["intersection"](m, rv, sv, rh, sh)
    for i, x in enumerate(xs):
        for j, y in enumerate(ys):
            add_piece(roads, materials, f"intersectie_{i}_{j}", cross, x, y)
            if j < a.y:
                add_piece(roads, materials, f"bulevard_{i}_{j}", straight(a.bulevard, by), x, (y + ys[j + 1]) / 2)
            if i < a.x:
                add_piece(roads, materials, f"strada_{i}_{j}", straight(a.strada, bx), (x + xs[i + 1]) / 2, y,
                          math.pi / 2)

    radius = math.hypot(xs[-1], ys[-1]) or 1.0
    count, kinds, parks = 0, {}, []
    for i in range(a.x):
        for j in range(a.y):
            x0, x1 = xs[i] + wv / 2, xs[i + 1] - wv / 2
            y0, y1 = ys[j] + wh / 2, ys[j + 1] - wh / 2
            lw, ld = x1 - x0, y1 - y0
            r = rng.random()
            kind = "inchis"
            for k, w in (("parc", a.parcuri), ("parcare", a.parcari), ("turn", a.turnuri), ("doua", a.doua_randuri)):
                if r < w:
                    kind = k
                    break
                r -= w
            if kind == "turn" and min(lw, ld) - 16.0 < 14.0:
                kind = "inchis"
            kinds[kind] = kinds.get(kind, 0) + 1
            draw, layout = lot_ground(x0, y0, x1, y1, kind, rng)
            add_piece(lots, materials, f"{kind}_{i}_{j}", draw, 0.0, 0.0, kind="curte")
            if layout is not None:
                parks.append(layout)
            if kind in ("parc", "parcare"):
                continue
            # mai inalt spre centru
            t = 1.0 - math.hypot((x0 + x1) / 2, (y0 + y1) / 2) / radius
            emax = a.etaje_min + round((a.etaje_max - a.etaje_min) * (0.35 + 0.65 * t))
            emin = max(a.etaje_min, emax - 3)
            if kind == "turn":
                s = min(min(lw, ld) - 16.0, 32.0)
                p = {"tip": "bloc", "latime": round(s * rng.uniform(0.8, 1.0), 1), "adancime": round(s, 1),
                     "etaje": emax + rng.randint(3, 8), "inaltime": 3.2, "acoperis": "plat", "interior": False,
                     "comercial": True, "texturi": a.texturi, "seed": rng.randrange(1, 99999),
                     "perete": rng.choice(WALLS), "rezervor": 0.3}
                obj, _inside = gen["build"](p)
                houses.objects.link(obj)
                obj.location = ((x0 + x1) / 2, (y0 + y1) / 2, ZS)
                count += 1
                continue
            d = rng.uniform(14.0, 18.0)
            if kind == "doua":
                d, sides = min(d, (ld - 6.0) / 2), False
            else:
                sides = ld >= 2 * d + 8 and lw >= 2 * d
                if not sides:
                    d = min(d, ld / 2)
            # (lungime, x, y, rotire, capete lipite): sud, nord, apoi est si vest intre ele
            rows = [(lw, (x0 + x1) / 2, y0, 0.0, (False, False)), (lw, (x0 + x1) / 2, y1, math.pi, (False, False))]
            if sides:
                rows += [(ld - 2 * d, x1, (y0 + y1) / 2, math.pi / 2, (True, True)),
                         (ld - 2 * d, x0, (y0 + y1) / 2, -math.pi / 2, (True, True))]
            for k, (length, rx, ry, angle, ends) in enumerate(rows):
                root = cli["row"](houses, length, d, emin, emax, a.texturi, False, rng.randrange(1, 99999), ends,
                                  jitter=(0.0, 0.0, -1.0, -2.0), name=f"cvartal_{i}_{j}_{k}", gaps=a.alei)
                root.location = (rx, ry, ZS)
                root.rotation_euler.z = angle
                count += len(root.children)
            print(f"CARTIER cvartal {i},{j} ({kind}): etaje {emin}-{emax} ({time.time() - t0:.0f} s)")

    h = heightfield(seed, a.relief, a.netezime)
    if h is not None:
        bpy.context.view_layer.update()
        for obj in list(roads.objects) + list(lots.objects):
            drape(obj, h)
        for obj in [o for o in houses.objects if o.get("harta_tip") == "cladire"]:
            settle(obj, h, houses, materials)
        # teren sub si in jurul cartierului, ca sa nu stea in aer
        mx0, mx1 = xs[0] - wv / 2 - 40.0, xs[-1] + wv / 2 + 40.0
        my0, my1 = ys[0] - wh / 2 - 40.0, ys[-1] + wh / 2 + 40.0
        ground = add_piece(lots, materials, "teren", lambda m: m.quad(
            Vector((mx0, my0, -0.03)), Vector((mx1, my0, -0.03)), Vector((mx1, my1, -0.03)),
            Vector((mx0, my1, -0.03)), "iarba"), 0.0, 0.0, kind="teren")
        drape(ground, h, max_edge=5.0)
        print(f"CARTIER relief +-{a.relief:g} m ({time.time() - t0:.0f} s)")

    if parks:
        greenery = bpy.data.collections.new("Vegetatie si mobilier")
        top.children.link(greenery)
        ground = (lambda x, y: h(x, y) + ZS) if h is not None else (lambda x, y: ZS)
        prng = random.Random(seed + 991)
        for L in parks:
            park_props(greenery, L, prng, ground)
        print(f"CARTIER parcuri: {len(greenery.objects)} props ({time.time() - t0:.0f} s)")

    size = (xs[-1] - xs[0] + wv, ys[-1] - ys[0] + wh)
    print(f"CARTIER {name}: {a.x} x {a.y} cvartale, {size[0]:.0f} x {size[1]:.0f} m, {count} cladiri, "
          f"{', '.join(f'{v} {k}' for k, v in sorted(kinds.items()))}, {time.time() - t0:.0f} s")
    print(f"CARTIER_FISIER {cli['save'](name, a.out)}")


if __name__ == "__main__":
    main()
