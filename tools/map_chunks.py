# -*- coding: utf-8 -*-
"""
Imparte o harta mare (.blend) pe chunk-uri editabile rapid + creeaza un MASTER.blend (cu Linked Collections)
si un mod de reunire (_merged.blend) gata de export in FiveM.

Utilizare din linia de comanda:
    blender -b harta.blend -P tools/map_chunks.py -- --split --size 450
    blender -b -P tools/map_chunks.py -- --merge output/orase/harta_chunks --out output/orase/harta_merged.blend
"""
import json
import math
import os
import sys
from pathlib import Path

import bpy
from mathutils import Vector


def _root_parent(obj):
    cur = obj
    seen = set()
    while cur.parent is not None and cur.parent.name not in seen:
        seen.add(cur.name)
        cur = cur.parent
    return cur


def _obj_xy_center(obj):
    if obj.type == "MESH" and obj.bound_box:
        pts = [obj.matrix_world @ Vector(c) for c in obj.bound_box]
        return (sum(p.x for p in pts) / len(pts), sum(p.y for p in pts) / len(pts))
    t = obj.matrix_world.translation
    return (t.x, t.y)


def _category_of(obj):
    """Sub-colectia semantica (Teren, Strazi, Cladiri, Apa, Natura, Mobilier, Altele) ca sa mearga uneltele Harta."""
    for c in obj.users_collection:
        low = c.name.lower()
        if low in ("teren", "strazi", "cladiri", "apa", "natura", "mobilier", "mobilier stradal",
                   "vegetatie", "vegetatie si mobilier", "obiecte din joc", "fundatii"):
            return c.name
    tip = str(obj.get("harta_tip") or "").lower()
    if tip == "teren":
        return "Teren"
    if tip == "strada":
        return "Strazi"
    if tip == "cladire":
        return "Cladiri"
    if tip == "fundatie":
        return "Fundatii"
    if tip == "apa":
        return "Apa"
    return "Obiecte"


def _safe_slug(raw, fallback="chunk"):
    s = "".join(c if c.isalnum() or c == "_" else "_" for c in str(raw or "").strip().lower()).strip("_")
    while "__" in s:
        s = s.replace("__", "_")
    return s or fallback


def read_preview_boxes_from_scene():
    """Citeste cutiile editabile din colectia _Chunk_Preview (daca exista in scena Blender)."""
    col = bpy.data.collections.get("_Chunk_Preview")
    if col is None:
        return []
    zones = []
    for obj in col.objects:
        if obj.type != "MESH" or not obj.bound_box:
            continue
        pts = [obj.matrix_world @ Vector(c) for c in obj.bound_box]
        x0, x1 = min(p.x for p in pts), max(p.x for p in pts)
        y0, y1 = min(p.y for p in pts), max(p.y for p in pts)
        if x1 - x0 < 5.0 or y1 - y0 < 5.0:
            continue
        raw_name = obj.get("chunk_nume") or obj.name.replace("ChunkBox_", "")
        cid = obj.get("chunk_id") or _safe_slug(raw_name, f"z{len(zones)+1}")
        zones.append({
            "id": _safe_slug(cid, f"z{len(zones)+1}"),
            "nume": str(raw_name),
            "x0": round(x0, 1), "y0": round(y0, 1),
            "x1": round(x1, 1), "y1": round(y1, 1),
        })
    return zones


def split_current_scene(out_dir, chunk_size=450.0, base_name=None, zones=None):
    """Imparte scena activa pe chunk-uri (zone custom [x0,y0,x1,y1] sau grila chunk_size) + metadata."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    if not base_name:
        fp = Path(bpy.data.filepath) if bpy.data.filepath else Path("harta")
        base_name = fp.stem

    bpy.context.view_layer.update()
    scene = bpy.context.scene

    # Daca nu s-au dat zone explicit, verificam daca exista cutii _Chunk_Preview in scena Blender
    if not zones:
        zones = read_preview_boxes_from_scene()

    all_objs = [
        o for o in scene.objects
        if o.type not in ("CAMERA", "LIGHT", "SPEAKER")
        and o.get("harta_tip") != "previzualizare"
        and not any(c.name == "_Chunk_Preview" for c in o.users_collection)
    ]
    if not all_objs:
        raise RuntimeError("Scena nu contine obiecte de impartit.")

    # Grupam copiii impreuna cu parintele radacina ca sa nu rupem ierarhiile
    root_groups = {}
    for o in all_objs:
        r = _root_parent(o)
        root_groups.setdefault(r.name, []).append(o)

    centers = {rname: _obj_xy_center(bpy.data.objects[rname]) for rname in root_groups}
    min_x = min(c[0] for c in centers.values())
    min_y = min(c[1] for c in centers.values())
    max_x = max(c[0] for c in centers.values())
    max_y = max(c[1] for c in centers.values())

    # cells: key -> (cname, fname, objs, ix, iy, label)
    buckets = {}
    if zones:
        # Normalizam zonele custom
        norm_zones = []
        used_ids = set()
        for idx, z in enumerate(zones):
            x0, x1 = sorted((float(z["x0"]), float(z["x1"])))
            y0, y1 = sorted((float(z["y0"]), float(z["y1"])))
            slug = _safe_slug(z.get("id") or z.get("nume"), f"zona_{idx+1}")
            if slug.startswith("chunk_"):
                slug = slug[6:]
            base_slug = slug
            k = 2
            while slug in used_ids:
                slug = f"{base_slug}_{k}"
                k += 1
            used_ids.add(slug)
            norm_zones.append({
                "slug": slug,
                "nume": str(z.get("nume") or slug),
                "x0": x0, "y0": y0, "x1": x1, "y1": y1,
            })

        for rname, objs in root_groups.items():
            cx, cy = centers[rname]
            picked = None
            for nz in norm_zones:
                if nz["x0"] <= cx <= nz["x1"] and nz["y0"] <= cy <= nz["y1"]:
                    picked = nz
                    break
            if picked is not None:
                key = picked["slug"]
                entry = buckets.setdefault(key, {
                    "cname": f"Chunk_{key}", "file": f"chunk_{key}.blend",
                    "objs": [], "ix": 0, "iy": 0, "label": picked["nume"],
                    "zone": [picked["x0"], picked["y0"], picked["x1"], picked["y1"]],
                })
            else:
                # Obiecte in afara cutiilor custom -> chunk_exterior (nu se pierde nimic!)
                key = "exterior"
                entry = buckets.setdefault(key, {
                    "cname": "Chunk_exterior", "file": "chunk_exterior.blend",
                    "objs": [], "ix": 0, "iy": 0, "label": "Exterior (restul hartii)",
                    "zone": None,
                })
            entry["objs"].extend(objs)
    else:
        for rname, objs in root_groups.items():
            cx, cy = centers[rname]
            ix = int(math.floor((cx - min_x) / max(chunk_size, 50.0)))
            iy = int(math.floor((cy - min_y) / max(chunk_size, 50.0)))
            key = f"{ix}_{iy}"
            entry = buckets.setdefault(key, {
                "cname": f"Chunk_{ix}_{iy}", "file": f"chunk_{ix}_{iy}.blend",
                "objs": [], "ix": ix, "iy": iy, "label": f"Chunk {ix}_{iy}",
                "zone": [
                    round(min_x + ix * chunk_size, 1), round(min_y + iy * chunk_size, 1),
                    round(min_x + (ix + 1) * chunk_size, 1), round(min_y + (iy + 1) * chunk_size, 1),
                ],
            })
            entry["objs"].extend(objs)

    # Curatam chunk-uri vechi din acelasi folder (nu stergem alte fisiere)
    for old_f in out_dir.glob("chunk_*.blend"):
        try:
            old_f.unlink()
        except OSError:
            pass

    written_chunks = []
    temp_colls = []

    try:
        for key, entry in sorted(buckets.items()):
            objs = entry["objs"]
            if not objs:
                continue
            cname = entry["cname"]
            chunk_path = out_dir / entry["file"]

            c_root = bpy.data.collections.new(cname)
            temp_colls.append(c_root)

            # Pastram sub-colectii (Teren, Strazi, Cladiri...) inauntrul chunk-ului
            sub_map = {}
            for o in objs:
                cat = _category_of(o)
                sub = sub_map.get(cat)
                if sub is None:
                    sub = bpy.data.collections.new(f"{cat}")
                    c_root.children.link(sub)
                    sub_map[cat] = sub
                    temp_colls.append(sub)
                if o.name not in sub.objects:
                    sub.objects.link(o)

            # Scriem doar colectia chunk-ului (fara Scene temporar - stabil 100% in Blender 5.2)
            bpy.data.libraries.write(
                str(chunk_path),
                {c_root},
                path_remap="RELATIVE_ALL",
                compress=True,
            )

            xs = [_obj_xy_center(o)[0] for o in objs]
            ys = [_obj_xy_center(o)[1] for o in objs]
            written_chunks.append({
                "name": cname,
                "label": entry["label"],
                "file": chunk_path.name,
                "ix": entry["ix"],
                "iy": entry["iy"],
                "objects": len(objs),
                "zone": entry["zone"],
                "bounds": [round(min(xs), 1), round(min(ys), 1), round(max(xs), 1), round(max(ys), 1)],
            })
    finally:
        for tc in temp_colls:
            try:
                bpy.data.collections.remove(tc)
            except Exception:
                pass

    # Scriem metadata + harta text usor de citit
    meta = {
        "base_name": base_name,
        "chunk_size": float(chunk_size),
        "custom_zones": bool(zones),
        "origin": [round(min_x, 1), round(min_y, 1)],
        "bounds": [round(min_x, 1), round(min_y, 1), round(max_x, 1), round(max_y, 1)],
        "chunks": written_chunks,
    }
    (out_dir / "chunks_info.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")

    lines = [
        f"HARTA CHUNK-URI: {base_name}  ({len(written_chunks)} bucati)",
        "Deschide orice chunk_*.blend ca sa editezi rapid doar zona aia (Ctrl+S).",
        f"Deschide {base_name}_MASTER.blend ca sa vezi TOATA harta actualizata automat.",
        "",
    ]
    for c in written_chunks:
        b = c["bounds"]
        lines.append(f"  - {c['file']:26s} | {c['label']:22s} | {c['objects']:4d} ob | X[{b[0]}..{b[2]}] Y[{b[1]}..{b[3]}]")
    (out_dir / "HARTA_CHUNKS.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")

    master_path = out_dir / f"{base_name}_MASTER.blend"
    return {
        "ok": True,
        "out_dir": str(out_dir),
        "master_path": str(master_path),
        "count": len(written_chunks),
        "chunks": written_chunks,
    }


def _clear_scene():
    """Goleste scena fara read_factory_settings (evita crash la dezactivarea addon-urilor gen Blendkit)."""
    bpy.context.view_layer.update()
    scene = bpy.context.scene
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj, do_unlink=True)
    for col in list(bpy.data.collections):
        bpy.data.collections.remove(col)
    return scene


def build_master_blend(chunks_dir, master_path=None):
    """Transforma fiecare chunk_*.blend intr-o scena deschizabila direct + creeaza <base>_MASTER.blend cu LINK."""
    chunks_dir = Path(chunks_dir)
    info_file = chunks_dir / "chunks_info.json"
    base_name = chunks_dir.name.replace("_chunks", "")
    if info_file.is_file():
        try:
            base_name = json.loads(info_file.read_text(encoding="utf-8")).get("base_name") or base_name
        except ValueError:
            pass
    master_path = Path(master_path) if master_path else (chunks_dir / f"{base_name}_MASTER.blend")

    chunk_files = sorted(chunks_dir.glob("chunk_*.blend"))
    # 1. Fiecare chunk_*.blend devine un .blend complet cu Scene (ca sa il poti deschide direct cu dublu-click)
    for cf in chunk_files:
        expected = "Chunk_" + cf.stem[len("chunk_"):]
        scene = _clear_scene()
        scene.name = expected
        with bpy.data.libraries.load(str(cf), link=False) as (src, dst):
            if expected in src.collections:
                dst.collections = [expected]
            elif src.collections:
                dst.collections = [src.collections[0]]
        for col in dst.collections:
            if col is not None and col.name not in scene.collection.children:
                scene.collection.children.link(col)
        tmp_cf = cf.with_name(cf.stem + "_tmp.blend")
        bpy.ops.wm.save_as_mainfile(filepath=str(tmp_cf), compress=True)
        _clear_scene()
        os.replace(tmp_cf, cf)

    # 2. MASTER.blend leaga (Link!) toate chunk-urile — orice modificare salvata intr-un chunk apare automat in MASTER
    scene = _clear_scene()
    scene.name = f"{base_name}_MASTER"
    linked_count = 0
    for cf in chunk_files:
        expected = "Chunk_" + cf.stem[len("chunk_"):]
        with bpy.data.libraries.load(str(cf), link=True, relative=True) as (src, dst):
            if expected in src.collections:
                dst.collections = [expected]
            elif src.collections:
                dst.collections = [src.collections[0]]
        for col in dst.collections:
            if col is not None and col.name not in scene.collection.children:
                scene.collection.children.link(col)
                linked_count += 1

    bpy.ops.wm.save_as_mainfile(filepath=str(master_path), compress=True)
    print(f"CHUNKS_MASTER {master_path} ({linked_count} chunk-uri legate)")
    return str(master_path), linked_count


def merge_chunks_to_blend(chunks_dir, out_blend=None):
    """Reuneste (Append) toate chunk_*.blend intr-un singur .blend local, gata de export in FiveM."""
    chunks_dir = Path(chunks_dir)
    info_file = chunks_dir / "chunks_info.json"
    base_name = chunks_dir.name.replace("_chunks", "")
    if info_file.is_file():
        try:
            base_name = json.loads(info_file.read_text(encoding="utf-8")).get("base_name") or base_name
        except ValueError:
            pass
    if not out_blend:
        out_blend = chunks_dir.parent / f"{base_name}_merged.blend"
    out_blend = Path(out_blend)

    scene = _clear_scene()
    scene.name = base_name

    chunk_files = sorted(chunks_dir.glob("chunk_*.blend"))
    total_objs = 0
    for cf in chunk_files:
        expected = "Chunk_" + cf.stem[len("chunk_"):]
        with bpy.data.libraries.load(str(cf), link=False) as (src, dst):
            if expected in src.collections:
                dst.collections = [expected]
            elif src.collections:
                dst.collections = [src.collections[0]]
        for col in dst.collections:
            if col is not None and col.name not in scene.collection.children:
                scene.collection.children.link(col)
                total_objs += len(col.all_objects)

    bpy.ops.wm.save_as_mainfile(filepath=str(out_blend), compress=True)
    print(f"CHUNKS_MERGED {out_blend} ({len(chunk_files)} chunk-uri, {total_objs} obiecte)")
    return str(out_blend), len(chunk_files), total_objs


def _cli():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    if not argv:
        return
    if "--split" in argv:
        size = 450.0
        if "--size" in argv:
            size = float(argv[argv.index("--size") + 1])
        zones = None
        if "--zones" in argv:
            zf = Path(argv[argv.index("--zones") + 1])
            if zf.is_file():
                raw = json.loads(zf.read_text(encoding="utf-8"))
                zones = raw if isinstance(raw, list) else (raw.get("chunks") or None)
        out = None
        if "--out" in argv:
            out = Path(argv[argv.index("--out") + 1])
        else:
            fp = Path(bpy.data.filepath)
            out = fp.parent / f"{fp.stem}_chunks"
        res = split_current_scene(out, chunk_size=size, zones=zones)
        build_master_blend(out, res["master_path"])
        print(f"CHUNKS_OK {res['count']} {res['master_path']}")
    elif "--master" in argv:
        cdir = Path(argv[argv.index("--master") + 1])
        out = Path(argv[argv.index("--out") + 1]) if "--out" in argv else None
        build_master_blend(cdir, out)
    elif "--merge" in argv:
        cdir = Path(argv[argv.index("--merge") + 1])
        out = Path(argv[argv.index("--out") + 1]) if "--out" in argv else None
        merge_chunks_to_blend(cdir, out)


if __name__ == "__main__":
    _cli()
