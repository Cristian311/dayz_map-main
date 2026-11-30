# -*- coding: utf-8 -*-
"""Headless Blender worker: converts & exports a shard of drawables and collision composites to stream/."""
import argparse
import json
import sys
from pathlib import Path

import bpy

SCRIPT = Path(__file__).resolve()
ROOT = SCRIPT.parent.parent


def _ensure_flags(comp, default_f1, default_f2):
    for child in comp.children_recursive:
        if not hasattr(child, "composite_flags1"):
            continue
        names = list(type(child.composite_flags1).__annotations__.keys())
        if not any(getattr(child.composite_flags1, f) for f in names):
            for f in default_f1:
                if f in names:
                    setattr(child.composite_flags1, f, True)
            for f in default_f2:
                if f in names:
                    setattr(child.composite_flags2, f, True)


def main():
    argv = sys.argv
    argv = argv[argv.index("--") + 1 :] if "--" in argv else []
    ap = argparse.ArgumentParser()
    ap.add_argument("--stream", required=True)
    ap.add_argument("--names", required=True)
    args = ap.parse_args(argv)

    for p in (ROOT / "tools", ROOT):
        if str(p) not in sys.path:
            sys.path.insert(0, str(p))

    from _sollumz_setup import setup_sollumz
    setup_sollumz(save_prefs=False)
    from dayzgen.blender_build import DEFAULT_FLAGS1, DEFAULT_FLAGS2, SollumzAPI

    sz = SollumzAPI(lambda *_: None)
    wanted = set(json.loads(Path(args.names).read_text(encoding="utf-8")))
    scene = bpy.context.scene

    # Optimizare critica: elimina din scena toate obiectele care NU apartin acestui shard inainte de conversie!
    # Scade memoria de ~6x si accelereaza drastic depsgraph-ul Blender la convert_obj_to_drawable / convert_obj_to_bvh.
    targets = [o for o in list(scene.objects) if o.parent is None and o.name in wanted]
    keep = set()
    for t in targets:
        keep.add(t)
        for ch in t.children_recursive:
            keep.add(ch)
    for o in list(scene.objects):
        if o not in keep:
            bpy.data.objects.remove(o, do_unlink=True)
    bpy.context.view_layer.update()

    # Converteste si exporta in loturi mici (20 buc) ca progresul sa avanseze fluid si memoria sa ramana mica
    def _export_batch(batch_roots):
        if not batch_roots:
            return
        for o in scene.objects:
            o.select_set(False)
        for r in batch_roots:
            r.select_set(True)
            for ch in r.children_recursive:
                ch.select_set(True)
        bpy.context.view_layer.objects.active = batch_roots[0]
        bpy.ops.sollumz.export_assets(
            directory=str(Path(args.stream)),
            direct_export=True,
            use_custom_settings=True,
            target_formats={"NATIVE"},
            target_versions={"GEN8"},
            limit_to_selected=True,
            apply_transforms=False,
        )

    batch = []
    for obj in targets:
        kind = str(obj.get("__exp_kind") or "")
        if kind == "drawable":
            orig_name = obj.name
            drawable = sz.dh.convert_obj_to_drawable(obj)
            drawable.name = orig_name
            dp = drawable.drawable_properties
            dp.lod_dist_high = dp.lod_dist_med = dp.lod_dist_low = dp.lod_dist_vlow = 9998.0
            batch.append(drawable)
        elif kind == "composite":
            obj.sollum_type = sz.SollumType.BOUND_COMPOSITE
            children = list(obj.children)
            print(f"  [shard] coliziune {obj.name} ({len(children)} buc)...", flush=True)
            for poly in children:
                poly.parent = None
                bvh = sz.bh.convert_obj_to_bvh(poly, scene.sz_default_flag_preset_name)
                bvh.parent = obj
                bvh.location = (0.0, 0.0, 0.0)
            _ensure_flags(obj, DEFAULT_FLAGS1, DEFAULT_FLAGS2)
            # Exporta coliziunile imediat (cate 1) ca bara de progres sa se miste in timp real
            _export_batch([obj])
            continue
        else:
            batch.append(obj)
        if len(batch) >= 20:
            _export_batch(batch)
            batch = []
    if batch:
        _export_batch(batch)


if __name__ == "__main__":
    main()
