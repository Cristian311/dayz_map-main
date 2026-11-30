# -*- coding: utf-8 -*-
"""
Tab-ul "Harta" din Blender: unelte ca sa construiesti harta fara sa stii Blender.

Pornit de BLENDER_EDITOR.bat (-P). La pornire aranjeaza ecranul: viewport cu texturile vizibile, Asset
Browser jos deschis pe biblioteca "GTA V (generator)", bara laterala deschisa. Taste noi: J = pune pe sol,
F = centreaza vederea pe selectie.

Unelte (in ordinea in care le folosesti):
  Harta noua ............ teren plat din placi de 100 m, punctul de spawn si limitele hartii
  Pune pe sol (J) ....... asaza obiectele selectate pe teren
  Roteste 90 ............ rotire in pasi de 90 de grade, fiecare obiect in jurul lui
  Lipeste de vecin ...... aliniaza si lipeste obiectul activ de cel mai apropiat obiect (siruri de cladiri)
  Deseneaza linie ....... click-uri pe teren, Enter = gata (garduri, stalpi, zone)
  Multiplica ............ copii ale obiectului activ de-a lungul liniei selectate, la pas fix
  Imprastie in zona ..... copii la intamplare ale obiectelor selectate, in interiorul unei linii inchise
  Masoara ............... rigla din Blender
"""
import importlib.util
import math
import random
import sys
from pathlib import Path

import bpy
import numpy as np
from bpy_extras import view3d_utils
from mathutils import Matrix, Vector

SCRIPT = Path(__file__).resolve() if "__file__" in globals() else Path(r"C:\Users\40727\Desktop\3d\dayz_map-main\tools\blender_map_tools.py")
ROOT = SCRIPT.parent.parent
LIBRARY_NAME = "GTA V (generator)"
GROUND = "Teren"
LINES = "Linii"
TILE = 100.0           # m; fiecare placa de teren e un model separat (se incarca pe bucati in joc)
GRID = 5.0             # m; rezolutia placilor (pentru pictat si denivelat mai tarziu)
UV_REPEAT = 8.0        # m; o repetare a texturii de iarba
GROUND_LOD = 1500.0    # m; terenul se vede de departe
TEX_DIR = ROOT / "output" / "harta_texturi"
MAX_COPIES = 2000


def _load_tool(name):
    spec = importlib.util.spec_from_file_location(f"harta_{name}", ROOT / "tools" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


FX = _load_tool("blender_fivem_export")      # classify / gta_info: ce e model GTA si ce e model nou


# ------------------------------------------------------------------------------------------ utilitare

def ensure_collection(context, name):
    coll = bpy.data.collections.get(name)
    if coll is None:
        coll = bpy.data.collections.new(name)
    if coll.name not in context.scene.collection.children:
        context.scene.collection.children.link(coll)
    return coll


def yaw_of(obj) -> float:
    return obj.matrix_world.to_quaternion().to_euler("XYZ").z


def local_box(obj):
    """Cutia modelului in coordonatele lui: din datele GTA daca e model din joc, altfel din geometrie."""
    info = FX.gta_info(obj)
    if info and info.get("bb_min") and info.get("bb_max"):
        return Vector(info["bb_min"]), Vector(info["bb_max"])
    corners = [Vector(c) for c in obj.bound_box]
    return (Vector(tuple(min(c[i] for c in corners) for i in range(3))),
            Vector(tuple(max(c[i] for c in corners) for i in range(3))))


def _is_terrain_only(obj) -> bool:
    """Doar placile de teren sculptabile (teren_* / colectia Teren), FARA strazi si cvartale."""
    if obj.type != "MESH" or not obj.visible_get():
        return False
    if obj.get("harta_tip") == "teren":
        return True
    if obj.name.lower().startswith("teren"):
        return True
    for c in obj.users_collection:
        if c.name.lower() == "teren":
            return True
    return False


def _is_road_or_block(obj) -> bool:
    """Strazi, trotuare, intersectii, marcaje si cvartale (care trebuie sa urmeze relieful sculptat)."""
    if obj.type != "MESH" or not obj.visible_get() or _is_terrain_only(obj):
        return False
    low = obj.name.lower()
    if any(k in low for k in ("pod", "pilon", "rampa", "balustrada", "tunel")):
        return False
    if obj.get("harta_tip") == "strada":
        return True
    if low.startswith(("cvartal_", "strada", "intersectie", "trotuar", "bordura", "marcaj", "pata_", "uzura_", "plaja_")):
        return True
    for c in obj.users_collection:
        if c.name.lower() == "strazi":
            return True
    return False


def _is_ground_obj(obj) -> bool:
    return _is_terrain_only(obj) or _is_road_or_block(obj)


def is_placeable(obj) -> bool:
    """Obiectele pe care le asezi (cladiri, props, modele proprii); nu terenul, liniile, apa sau strazile."""
    if obj.type not in FX.MESH_TYPES:
        return False
    if obj.get("harta_tip") in ("teren", "linie", "strada", "apa"):
        return False
    low = obj.name.lower()
    if low.startswith(("teren", "cvartal_", "strada", "intersectie", "trotuar", "bordura", "marcaj",
                       "apa_", "bazin_", "plaja_", "camp_", "padure_", "chei_", "pata_", "uzura_")):
        return False
    for c in obj.users_collection:
        if c.name.lower() in ("teren", "strazi", "apa", "linii"):
            return False
    return True


class Ground:
    """Terenul (si optional strazile/cvartalele) pentru aflarea cotei solului intr-un punct."""

    def __init__(self, context, terrain_only=False):
        self.depsgraph = context.evaluated_depsgraph_get()
        self.items = []
        pred = _is_terrain_only if terrain_only else _is_ground_obj
        for obj in context.scene.objects:
            if not pred(obj):
                continue
            corners = [obj.matrix_world @ Vector(c) for c in obj.bound_box]
            self.items.append((obj, obj.matrix_world.inverted(), min(c.x for c in corners),
                               max(c.x for c in corners), min(c.y for c in corners), max(c.y for c in corners)))

    def __bool__(self):
        return bool(self.items)

    def z(self, x: float, y: float):
        """Cota cea mai de sus a terenului in (x, y), sau None daca acolo nu e teren."""
        best = None
        for obj, inv, x0, x1, y0, y1 in self.items:
            if not (x0 - 0.5 <= x <= x1 + 0.5 and y0 - 0.5 <= y <= y1 + 0.5):
                continue
            origin = inv @ Vector((x, y, 100000.0))
            direction = (inv.to_3x3() @ Vector((0.0, 0.0, -1.0))).normalized()
            hit, loc, _normal, _index = obj.ray_cast(origin, direction, depsgraph=self.depsgraph)
            if hit:
                z = (obj.matrix_world @ loc).z
                best = z if best is None else max(best, z)
        return best


def drop_to_ground(objs, ground) -> int:
    """Asaza obiectele pe teren, cu baza cutiei pe punctul cel mai de jos al solului de sub ele (ca
    generatorul de oras). La 682 din 754 de cladiri GTA intregi originea e la mijlocul cutiei; doar cele
    cu originea langa baza (fundatie sub sol) stau cu originea pe punctul cel mai inalt al solului."""
    moved = 0
    for obj in objs:
        if not is_placeable(obj):
            continue
        lo, hi = local_box(obj)
        mw = obj.matrix_world
        samples = [mw @ Vector((x, y, lo.z)) for x in (lo.x, hi.x) for y in (lo.y, hi.y)] + [mw.translation]
        hits = [z for z in (ground.z(p.x, p.y) for p in samples) if z is not None]
        if not hits:
            continue
        height = max(hi.z - lo.z, 0.01)
        if FX.classify(obj) == "gta" and lo.z > -0.35 * height:
            dz = min(hits) - mw.translation.z - 0.12
        else:
            # model propriu, sau model GTA cu originea la mijloc: baza pe punctul cel mai de jos al solului
            bottom = min((mw @ Vector((x, y, lo.z))).z for x in (lo.x, hi.x) for y in (lo.y, hi.y))
            dz = min(hits) - bottom - 0.12
        new = mw.copy()
        new.translation.z += dz
        obj.matrix_world = new
        moved += 1
    return moved


def place_copy(src, pos, yaw, scale=None):
    """Copie care foloseste acelasi model (ca Alt+D), cu pozitia si rotatia date."""
    obj = src.copy()
    for coll in src.users_collection:
        coll.objects.link(obj)
    s = src.matrix_world.to_scale() if scale is None else scale
    obj.matrix_world = Matrix.Translation(pos) @ Matrix.Rotation(yaw, 4, "Z") @ Matrix.Diagonal((s[0], s[1], s[2], 1.0))
    return obj


def line_points(context, line):
    """Punctele liniei (in ordine, coordonate mondiale) si daca e inchisa."""
    cyclic = any(sp.use_cyclic_u for sp in line.data.splines) if line.type == "CURVE" else False
    evaluated = line.evaluated_get(context.evaluated_depsgraph_get())
    me = evaluated.to_mesh()
    try:
        pts = [line.matrix_world @ v.co for v in me.vertices]
    finally:
        evaluated.to_mesh_clear()
    return pts, cyclic


def sample_polyline(pts, cyclic, step):
    """(pozitie, directie) la fiecare `step` metri de-a lungul liniei."""
    if cyclic and len(pts) > 2:
        pts = pts + [pts[0]]
    out = []
    carry = 0.0
    for a, b in zip(pts, pts[1:]):
        seg = b - a
        length = seg.length
        if length < 1e-6:
            continue
        direction = seg / length
        d = carry
        while d <= length + 1e-6 and len(out) < MAX_COPIES:
            out.append((a + direction * d, direction))
            d += step
        carry = d - length
    return out


def point_in_polygon(x, y, poly) -> bool:
    inside = False
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            inside = not inside
    return inside


def select_only(context, objs):
    for obj in context.selected_objects:
        obj.select_set(False)
    for obj in objs:
        obj.select_set(True)
    if objs:
        context.view_layer.objects.active = objs[-1]


# ------------------------------------------------------------------------------------------ teren

def grid_mesh(name, cx, cy):
    """Placa de TILE x TILE m cu ochiuri de GRID m, UV-uri continue intre placi (texturi fara cusaturi)."""
    n = int(round(TILE / GRID))
    xs = np.linspace(-TILE / 2, TILE / 2, n + 1)
    vx, vy = np.meshgrid(xs, xs, indexing="xy")
    verts = np.stack([vx.ravel(), vy.ravel(), np.zeros(vx.size)], 1)
    faces = [(j * (n + 1) + i, j * (n + 1) + i + 1, (j + 1) * (n + 1) + i + 1, (j + 1) * (n + 1) + i)
             for j in range(n) for i in range(n)]
    me = bpy.data.meshes.new(name)
    me.from_pydata(verts.tolist(), [], faces)
    loop_v = np.empty(len(me.loops), np.int32)
    me.loops.foreach_get("vertex_index", loop_v)
    # UV-uri mici (fata de centrul placii), dar cu acelasi rest modulo repetare: texturi continue
    ox, oy = cx % UV_REPEAT, cy % UV_REPEAT
    uv = me.uv_layers.new(name="UVMap 0")
    uvs = np.stack([(verts[loop_v, 0] + ox) / UV_REPEAT, (verts[loop_v, 1] + oy) / UV_REPEAT], 1)
    uv.data.foreach_set("uv", uvs.astype(np.float32).ravel())
    col = me.color_attributes.new(name="Color 1", type="BYTE_COLOR", domain="CORNER")
    col.data.foreach_set("color_srgb", np.ones(len(me.loops) * 4, dtype=np.float32))
    me.update()
    return me


def ground_material():
    mat = bpy.data.materials.get("harta_iarba")
    if mat is not None:
        return mat
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    path = TEX_DIR / "harta_iarba.dds"
    if not path.is_file():
        from dayzgen.dds_writer import write_dds
        from dayzgen.textures import tex_grass
        TEX_DIR.mkdir(parents=True, exist_ok=True)
        rgb, _normal = tex_grass(512, 7)
        write_dds(str(path), rgb, "DXT1")
    from dayzgen.blender_build import SollumzAPI
    mat = SollumzAPI().sm.create_shader("default.sps")
    mat.name = "harta_iarba"
    img = bpy.data.images.load(str(path), check_existing=True)
    node = mat.node_tree.nodes.get("DiffuseSampler")
    if node is not None:
        node.image = img
    return mat


# ------------------------------------------------------------------------------------------ operatori

class HartaSettings(bpy.types.PropertyGroup):
    center: bpy.props.FloatVectorProperty(
        name="Centru", size=2, default=(7500.0, -5500.0), subtype="XYZ",
        description="Centrul hartii in coordonatele GTA (implicit: ocean liber, la nord de harta dzdemo)")
    size: bpy.props.FloatProperty(name="Latura", default=1000.0, min=100.0, max=4000.0, step=10000,
                                  subtype="DISTANCE", description="Latura terenului, in metri")
    z: bpy.props.FloatProperty(name="Cota", default=20.0, subtype="DISTANCE",
                               description="Inaltimea terenului deasupra marii")
    spacing: bpy.props.FloatProperty(name="Pas", default=0.0, min=0.0, subtype="DISTANCE",
                                     description="Distanta dintre copii; 0 = lungimea obiectului (garduri lipite)")
    offset: bpy.props.FloatProperty(name="Departare de linie", default=0.0, subtype="DISTANCE",
                                    description="Copiile stau la aceasta distanta in lateral fata de linie")
    both_sides: bpy.props.BoolProperty(name="Pe ambele parti", default=False)
    count: bpy.props.IntProperty(name="Copii (fara linie)", default=10, min=2, max=500,
                                 description="Fara linie selectata, copiile merg in linie dreapta, in fata obiectului")
    scatter_count: bpy.props.IntProperty(name="Cate", default=30, min=1, max=MAX_COPIES)
    min_dist: bpy.props.FloatProperty(name="Distanta minima", default=3.0, min=0.0, subtype="DISTANCE")
    random_yaw: bpy.props.BoolProperty(name="Rotire la intamplare", default=True)
    random_scale: bpy.props.FloatProperty(name="Marime variabila", default=0.1, min=0.0, max=0.5,
                                          subtype="FACTOR", description="Cat de mult variaza marimea copiilor")
    seed: bpy.props.IntProperty(name="Seed", default=1, min=0)
    tex_family: bpy.props.EnumProperty(name="Categorie", items=lambda self, ctx: _gta_tex_family_items())
    tex_search: bpy.props.StringProperty(name="Cauta", default="")
    tex_scale: bpy.props.FloatProperty(name="Scala UV", default=1.0, min=0.1, max=10.0, step=10,
                                       description="Multiplicator de repetare a texturii (1.0 = normal)")
    chunk_size: bpy.props.FloatProperty(name="Marime chunk", default=450.0, min=150.0, max=1200.0, step=5000,
                                        subtype="DISTANCE", description="Latimea unui chunk in metri (400-500 m recomandat)")


class HARTA_OT_new_map(bpy.types.Operator):
    bl_idname = "harta.new_map"
    bl_label = "Harta noua"
    bl_description = "Teren plat din placi de 100 m, punctul de spawn si limitele hartii"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        s = context.scene.harta
        if any(o.get("harta_tip") == "teren" for o in context.scene.objects):
            self.report({"WARNING"}, "Harta are deja teren (colectia Teren). Sterge-o ca sa faci alta.")
            return {"CANCELLED"}
        coll = ensure_collection(context, GROUND)
        mat = ground_material()
        n = max(1, round(s.size / TILE))
        half = n * TILE / 2
        cx0, cy0 = s.center
        for i in range(n):
            for j in range(n):
                cx = cx0 - half + (i + 0.5) * TILE
                cy = cy0 - half + (j + 0.5) * TILE
                me = grid_mesh(f"teren_{i:02d}_{j:02d}", cx, cy)
                me.materials.append(mat)
                obj = bpy.data.objects.new(me.name, me)
                obj.location = (cx, cy, s.z)
                obj["harta_tip"] = "teren"
                obj["fivem_lod"] = GROUND_LOD
                obj.hide_select = True          # sa nu-l prinzi din greseala cand selectezi cladiri
                coll.objects.link(obj)
        spawn = bpy.data.objects.new("Spawn", None)
        spawn.empty_display_type = "SINGLE_ARROW"
        spawn.empty_display_size = 4.0
        spawn.location = (cx0, cy0, s.z + 1.0)
        spawn["harta_tip"] = "spawn"
        limits = bpy.data.objects.new("Limite harta", None)
        limits.empty_display_type = "CUBE"
        limits.location = (cx0, cy0, s.z)
        limits.scale = (half, half, 60.0)
        limits.hide_select = True
        limits["harta_tip"] = "limite"
        coll.objects.link(spawn)
        coll.objects.link(limits)
        self._frame(context)
        self.report({"INFO"}, f"Teren {n * TILE:.0f} x {n * TILE:.0f} m, {n * n} placi, la cota {s.z:.0f} m")
        return {"FINISHED"}

    @staticmethod
    def _frame(context):
        for area in context.screen.areas if context.screen else ():
            if area.type != "VIEW_3D":
                continue
            region = next((r for r in area.regions if r.type == "WINDOW"), None)
            if region is not None:
                with context.temp_override(area=area, region=region):
                    bpy.ops.view3d.view_all()
                area.spaces.active.clip_end = 10000.0


class HARTA_OT_drop(bpy.types.Operator):
    bl_idname = "harta.drop"
    bl_label = "Pune pe sol"
    bl_description = "Asaza obiectele selectate pe teren (tasta J)"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return bool(context.selected_objects)

    def execute(self, context):
        ground = Ground(context)
        if not ground:
            self.report({"WARNING"}, "Nu exista teren: fa intai o Harta noua")
            return {"CANCELLED"}
        moved = drop_to_ground(context.selected_objects, ground)
        self.report({"INFO"}, f"{moved} obiecte asezate pe sol")
        return {"FINISHED"}


def _conform_roads_to_terrain(context, terrain) -> int:
    """Proiecteaza varfurile strazilor, trotuarelor si cvartalelor direct pe relieful sculptat (Teren)."""
    updated = 0
    for obj in context.scene.objects:
        if not _is_road_or_block(obj):
            continue
        me = obj.data
        if not me or not me.vertices:
            continue
        mw = obj.matrix_world
        inv = mw.inverted()
        low = obj.name.lower()
        if low.startswith("cvartal_"):
            fixed_off = 0.12
        elif any(k in low for k in ("marcaj", "pata_", "uzura_", "zebra")):
            fixed_off = 0.06
        elif low.startswith(("trotuar", "bordura")):
            fixed_off = 0.16
        else:
            fixed_off = None

        changed = False
        # pastram inaltimea relativa a fiecarui varf (ex. trotuar +0.15 m vs asfalt 0.0 m)
        orig_offs = obj.get("_harta_voff")
        if orig_offs is None or len(orig_offs) != len(me.vertices):
            if fixed_off is not None:
                offs = [fixed_off] * len(me.vertices)
            else:
                # pe terenul initial: asfalt ~0.0, bordura/trotuar ~0.15; limitam intre 0.02 si 0.35
                offs = []
                for v in me.vertices:
                    wz = (mw @ v.co).z
                    offs.append(max(0.03, min(0.35, wz)) if -0.15 <= wz <= 0.45 else 0.04)
            try:
                obj["_harta_voff"] = offs
            except Exception:
                pass
        else:
            offs = list(orig_offs)

        for i, v in enumerate(me.vertices):
            wp = mw @ v.co
            tz = terrain.z(wp.x, wp.y)
            if tz is None:
                continue
            target_z = tz + offs[i]
            if abs(target_z - wp.z) > 1e-4:
                wp.z = target_z
                v.co = inv @ wp
                changed = True
        if changed:
            me.update()
            updated += 1

    # Pasul 2: coboram varfurile din Teren care sunt sub strazi/intersectii/trotuare cu 0.35 m
    # ca sa nu mai iasa iarba prin mijlocul asfaltului pe dealuri curbate!
    context.view_layer.update()
    roads_only = Ground(context, terrain_only=False)
    # pastram in roads_only DOAR strazile/trotuarele/intersectiile (nu terenul si nu cvartalele)
    road_items = [it for it in roads_only.items if _is_road_or_block(it[0]) and not it[0].name.lower().startswith("cvartal_")]
    if road_items:
        roads_only.items = road_items
        for tobj in context.scene.objects:
            if not _is_terrain_only(tobj) or not tobj.data or not tobj.data.vertices:
                continue
            mw = tobj.matrix_world
            inv = mw.inverted()
            t_changed = False
            for v in tobj.data.vertices:
                wp = mw @ v.co
                rz = roads_only.z(wp.x, wp.y)
                if rz is not None and wp.z > rz - 0.35:
                    wp.z = rz - 0.35
                    v.co = inv @ wp
                    t_changed = True
            if t_changed:
                tobj.data.update()
    return updated


class HARTA_OT_drop_all(bpy.types.Operator):
    bl_idname = "harta.drop_all"
    bl_label = "Lipeste TOT orasul pe relief"
    bl_description = ("Muleaza strazile si cvartalele pe relieful sculptat din Teren, apoi ridica/coboara "
                      "toate cladirile si props-urile ca sa stea lipite de sol")
    bl_options = {"REGISTER", "UNDO"}
    only_buildings: bpy.props.BoolProperty(name="Doar cladiri", default=False)
    conform_roads: bpy.props.BoolProperty(name="Muleaza si strazile / cvartalele", default=True)

    def execute(self, context):
        if context.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        terrain = Ground(context, terrain_only=True)
        roads_n = 0
        if self.conform_roads and terrain:
            roads_n = _conform_roads_to_terrain(context, terrain)
            context.view_layer.update()

        ground = Ground(context, terrain_only=(not self.conform_roads and bool(terrain)))
        if not ground:
            self.report({"WARNING"}, "Nu am gasit niciun mesh de teren vizibil")
            return {"CANCELLED"}
        targets = []
        for obj in context.scene.objects:
            if not obj.visible_get() or not is_placeable(obj):
                continue
            if self.only_buildings:
                in_bld = any(c.name.lower() in ("cladiri", "buildings", "obiecte din joc") for c in obj.users_collection)
                if not in_bld:
                    continue
            targets.append(obj)
        moved = drop_to_ground(targets, ground) if targets else 0
        if self.conform_roads:
            self.report({"INFO"}, f"Gata! {roads_n} strazi/cvartale mulate + {moved} cladiri/obiecte asezate pe relief!")
        else:
            self.report({"INFO"}, f"{moved} cladiri/obiecte asezate pe relief!")
        return {"FINISHED"}


def _foundation_material():
    """Material de beton GTA V pentru fundatii (cu fallback la Principled BSDF gri beton)."""
    mat = bpy.data.materials.get("harta_fundatie_beton")
    if mat is not None:
        return mat
    try:
        _, dds_map = _load_gta_palette()
        for key in ("im_conc_wall_01", "im_concrete_01", "cs_rsn_sl_conc_01", "city_rh_ch02_conc_01"):
            if key in dds_map:
                m = _get_or_make_gta_mat(key, dds_map[key], 1.0)
                m.name = "harta_fundatie_beton"
                return m
        # orice textura de beton disponibila in paleta GTA
        for k, fp in sorted(dds_map.items()):
            if ("conc" in k or "beton" in k or "stone" in k) and not k.endswith(("_n", "_nm", "_nrm", "_s")):
                m = _get_or_make_gta_mat(k, fp, 1.0)
                m.name = "harta_fundatie_beton"
                return m
    except Exception:
        pass
    mat = bpy.data.materials.new("harta_fundatie_beton")
    mat.use_nodes = True
    bsdf = mat.node_tree.nodes.get("Principled BSDF")
    if bsdf:
        bsdf.inputs["Base Color"].default_value = (0.36, 0.35, 0.33, 1.0)
        bsdf.inputs["Roughness"].default_value = 0.88
    return mat


class HARTA_OT_foundation(bpy.types.Operator):
    bl_idname = "harta.foundation"
    bl_label = "Genereaza fundatie"
    bl_description = ("Creeaza automat o fundatie de beton sub cladirea/cladirile selectate, "
                      "care coboara pana in teren pe pante (fara colturi in aer)")
    bl_options = {"REGISTER", "UNDO"}
    depth_extra: bpy.props.FloatProperty(name="Adancime in teren", default=1.5, min=0.2, max=25.0, subtype="DISTANCE")
    inset: bpy.props.FloatProperty(name="Retragere margini", default=0.05, min=-1.0, max=2.0, subtype="DISTANCE")
    overlap_top: bpy.props.FloatProperty(name="Intrare in cladire", default=0.25, min=0.0, max=2.0, subtype="DISTANCE")

    @classmethod
    def poll(cls, context):
        return bool(context.selected_objects)

    def execute(self, context):
        if context.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        ground = Ground(context, terrain_only=False)
        mat = _foundation_material()
        created = 0
        new_objs = []
        for obj in list(context.selected_objects):
            if not is_placeable(obj) or obj.get("harta_tip") == "fundatie":
                continue
            lo, hi = local_box(obj)
            # pastram orientarea cladirii in plan XY
            mw = obj.matrix_world
            x0, x1 = lo.x + self.inset, hi.x - self.inset
            y0, y1 = lo.y + self.inset, hi.y - self.inset
            if x1 <= x0 + 0.2:
                x0, x1 = lo.x, hi.x
            if y1 <= y0 + 0.2:
                y0, y1 = lo.y, hi.y
            top_pts = [
                mw @ Vector((x0, y0, lo.z)),
                mw @ Vector((x1, y0, lo.z)),
                mw @ Vector((x1, y1, lo.z)),
                mw @ Vector((x0, y1, lo.z)),
            ]
            # masuram cota terenului la colturi, mijloacele laturilor si centru
            sample_pts = list(top_pts)
            for i in range(4):
                sample_pts.append((top_pts[i] + top_pts[(i + 1) % 4]) * 0.5)
            sample_pts.append(sum(top_pts, Vector()) * 0.25)
            hits = [z for z in (ground.z(p.x, p.y) for p in sample_pts) if z is not None] if ground else []
            z_top = min(p.z for p in top_pts) + self.overlap_top
            z_bot = (min(hits) - self.depth_extra) if hits else (z_top - max(3.0, self.depth_extra + 1.5))
            if z_bot > z_top - 0.4:
                z_bot = z_top - 0.8

            cx = sum(p.x for p in top_pts) * 0.25
            cy = sum(p.y for p in top_pts) * 0.25
            cz = z_bot
            # construim mesh-ul centrat in (cx, cy, cz)
            verts = [
                (p.x - cx, p.y - cy, z_bot - cz) for p in top_pts
            ] + [
                (p.x - cx, p.y - cy, z_top - cz) for p in top_pts
            ]
            # 4 fete laterale + capac sus + capac jos (orientate corect spre exterior)
            # verificam orientarea CCW a top_pts
            area2 = sum(top_pts[i].x * top_pts[(i + 1) % 4].y - top_pts[(i + 1) % 4].x * top_pts[i].y for i in range(4))
            if area2 < 0:
                verts = verts[:4][::-1] + verts[4:][::-1]
            faces = [
                (0, 1, 5, 4),
                (1, 2, 6, 5),
                (2, 3, 7, 6),
                (3, 0, 4, 7),
                (4, 5, 6, 7),
                (3, 2, 1, 0),
            ]

            fname = f"fundatie_{obj.name}"
            old = bpy.data.objects.get(fname)
            if old is not None:
                bpy.data.objects.remove(old, do_unlink=True)

            me = bpy.data.meshes.new(fname)
            me.from_pydata(verts, [], faces)
            me.materials.append(mat)

            # UV-uri curate pe metru (1 repetare la 4 m) ca textura de beton sa nu fie intinsa
            uv_layer = me.uv_layers.new(name="UVMap 0")
            scale_uv = 4.0
            for poly in me.polygons:
                vs = [Vector(verts[vi]) for vi in poly.vertices]
                if abs(poly.normal.z) > 0.7:
                    for li, vco in zip(poly.loop_indices, vs):
                        uv_layer.data[li].uv = (vco.x / scale_uv, vco.y / scale_uv)
                else:
                    edge_len = (vs[1] - vs[0]).length
                    h = z_top - z_bot
                    coords = [(0.0, 0.0), (edge_len / scale_uv, 0.0),
                              (edge_len / scale_uv, h / scale_uv), (0.0, h / scale_uv)]
                    for li, uv_co in zip(poly.loop_indices, coords):
                        uv_layer.data[li].uv = uv_co

            col_attr = me.color_attributes.new(name="Color 1", type="BYTE_COLOR", domain="CORNER")
            col_attr.data.foreach_set("color_srgb", np.ones(len(me.loops) * 4, dtype=np.float32))
            me.update()

            fobj = bpy.data.objects.new(fname, me)
            fobj.location = (cx, cy, cz)
            fobj["harta_tip"] = "fundatie"
            target_col = obj.users_collection[0] if obj.users_collection else ensure_collection(context, "Fundatii")
            target_col.objects.link(fobj)
            new_objs.append(fobj)
            created += 1

        if not created:
            self.report({"WARNING"}, "Selecteaza una sau mai multe cladiri (nu terenul sau o fundatie)")
            return {"CANCELLED"}
        self.report({"INFO"}, f"Generat {created} fundatie/fundatii de beton!")
        return {"FINISHED"}


class HARTA_OT_rotate90(bpy.types.Operator):
    bl_idname = "harta.rotate90"
    bl_label = "Roteste 90"
    bl_description = "Roteste obiectele selectate cu 90 de grade, fiecare in jurul lui"
    bl_options = {"REGISTER", "UNDO"}
    direction: bpy.props.IntProperty(default=1)

    @classmethod
    def poll(cls, context):
        return bool(context.selected_objects)

    def execute(self, context):
        rot = Matrix.Rotation(math.radians(90.0 * self.direction), 4, "Z")
        for obj in context.selected_objects:
            loc = obj.matrix_world.translation.copy()
            obj.matrix_world = Matrix.Translation(loc) @ rot @ Matrix.Translation(-loc) @ obj.matrix_world
        return {"FINISHED"}


class HARTA_OT_snap(bpy.types.Operator):
    bl_idname = "harta.snap"
    bl_label = "Lipeste de vecin"
    bl_description = ("Roteste obiectul activ la fel ca cel mai apropiat obiect si il lipeste de el, "
                      "cu fatadele aliniate (siruri de cladiri fara goluri)")
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return context.active_object is not None

    def execute(self, context):
        a = context.active_object
        if not is_placeable(a):
            self.report({"WARNING"}, "Selecteaza o cladire sau un obiect")
            return {"CANCELLED"}

        def xy_box(obj):
            lo, hi = local_box(obj)
            pts = [obj.matrix_world @ Vector((x, y, 0.0)) for x in (lo.x, hi.x) for y in (lo.y, hi.y)]
            return min(p.x for p in pts), max(p.x for p in pts), min(p.y for p in pts), max(p.y for p in pts)

        ax0, ax1, ay0, ay1 = xy_box(a)
        best, best_d = None, 60.0
        for obj in context.visible_objects:
            if obj is a or not is_placeable(obj):
                continue
            bx0, bx1, by0, by1 = xy_box(obj)
            d = math.hypot(max(0.0, bx0 - ax1, ax0 - bx1), max(0.0, by0 - ay1, ay0 - by1))
            if d < best_d:
                best, best_d = obj, d
        if best is None:
            self.report({"WARNING"}, "Niciun obiect la mai putin de 60 m")
            return {"CANCELLED"}

        # 1) aceeasi orientare ca vecinul (cea mai apropiata, din 90 in 90 de grade)
        yaw_n = yaw_of(best)
        delta = yaw_n + round((yaw_of(a) - yaw_n) / (math.pi / 2)) * (math.pi / 2) - yaw_of(a)
        loc = a.matrix_world.translation.copy()
        a.matrix_world = Matrix.Translation(loc) @ Matrix.Rotation(delta, 4, "Z") @ Matrix.Translation(-loc) @ a.matrix_world

        # 2) cutiile, in sistemul vecinului
        to_n = Matrix.Rotation(-yaw_n, 4, "Z") @ Matrix.Translation(-best.matrix_world.translation)

        def frame_box(obj):
            lo, hi = local_box(obj)
            pts = [to_n @ (obj.matrix_world @ Vector((x, y, lo.z))) for x in (lo.x, hi.x) for y in (lo.y, hi.y)]
            return [min(p[i] for p in pts) for i in (0, 1)], [max(p[i] for p in pts) for i in (0, 1)]

        alo, ahi = frame_box(a)
        nlo, nhi = frame_box(best)
        options = []
        for axis in (0, 1):
            if alo[axis] + ahi[axis] >= nlo[axis] + nhi[axis]:
                options.append((alo[axis] - nhi[axis], axis, -1.0))    # activul e dupa vecin: vine inapoi
            else:
                options.append((nlo[axis] - ahi[axis], axis, 1.0))     # activul e inainte: vine inainte
        gap, axis, sign = max(options)          # axa pe care stau unul langa altul
        move = [0.0, 0.0]
        move[axis] = sign * gap
        other = 1 - axis
        # fatadele in linie pe cealalta axa, cand sunt deja aproape
        d_lo, d_hi = nlo[other] - alo[other], nhi[other] - ahi[other]
        d = d_lo if abs(d_lo) <= abs(d_hi) else d_hi
        if abs(d) < 0.5 * (ahi[other] - alo[other]):
            move[other] = d
        world = Matrix.Rotation(yaw_n, 3, "Z") @ Vector((move[0], move[1], 0.0))
        a.matrix_world = Matrix.Translation(world) @ a.matrix_world
        self.report({"INFO"}, f"Lipit de {best.name}")
        return {"FINISHED"}


class HARTA_OT_draw_line(bpy.types.Operator):
    bl_idname = "harta.draw_line"
    bl_label = "Deseneaza linie"
    bl_description = ("Click stanga pe teren pune puncte; Backspace sterge ultimul punct, C inchide linia "
                      "(zona), Enter termina, Esc renunta")
    bl_options = {"REGISTER", "UNDO"}

    def invoke(self, context, event):
        if context.area is None or context.area.type != "VIEW_3D":
            self.report({"WARNING"}, "Porneste unealta din viewport")
            return {"CANCELLED"}
        self.points = []
        self.obj = None
        self.cyclic = False
        context.window_manager.modal_handler_add(self)
        self._header(context)
        return {"RUNNING_MODAL"}

    def _header(self, context):
        context.area.header_text_set(
            f"Linie: {len(self.points)} puncte   |   click = punct   Backspace = sterge ultimul   "
            f"C = inchide zona   Enter = gata   Esc = renunta   (rotita si butonul din mijloc misca vederea)")

    def _hit(self, context, event):
        region, rv3d = context.region, context.region_data
        coord = (event.mouse_region_x, event.mouse_region_y)
        origin = view3d_utils.region_2d_to_origin_3d(region, rv3d, coord)
        direction = view3d_utils.region_2d_to_vector_3d(region, rv3d, coord)
        hit, loc, *_rest = context.scene.ray_cast(context.evaluated_depsgraph_get(), origin, direction)
        if hit:
            return loc
        if abs(direction.z) < 1e-6:
            return None
        t = (context.scene.harta.z - origin.z) / direction.z
        return origin + direction * t if t > 0 else None

    def _update(self, context):
        if not self.points:
            if self.obj is not None:
                bpy.data.objects.remove(self.obj)
                self.obj = None
            return
        if self.obj is None:
            curve = bpy.data.curves.new("linie", "CURVE")
            curve.dimensions = "3D"
            self.obj = bpy.data.objects.new("Linie", curve)
            self.obj["harta_tip"] = "linie"
            self.obj.show_in_front = True
            ensure_collection(context, LINES).objects.link(self.obj)
        curve = self.obj.data
        curve.splines.clear()
        spline = curve.splines.new("POLY")
        spline.points.add(len(self.points) - 1)
        for point, co in zip(spline.points, self.points):
            point.co = (co.x, co.y, co.z + 0.1, 1.0)
        spline.use_cyclic_u = self.cyclic

    def modal(self, context, event):
        if event.type in {"MIDDLEMOUSE", "WHEELUPMOUSE", "WHEELDOWNMOUSE", "TRACKPADPAN", "TRACKPADZOOM",
                          "MOUSEMOVE", "INBETWEEN_MOUSEMOVE"} or event.type.startswith("NDOF"):
            return {"PASS_THROUGH"}
        if event.value == "PRESS":
            if event.type == "LEFTMOUSE":
                hit = self._hit(context, event)
                if hit is not None:
                    self.points.append(hit.copy())
                    self._update(context)
            elif event.type == "BACK_SPACE" and self.points:
                self.points.pop()
                self._update(context)
            elif event.type == "C" and len(self.points) >= 3:
                self.cyclic = not self.cyclic
                self._update(context)
            elif event.type in {"RET", "NUMPAD_ENTER", "SPACE"}:
                return self._finish(context, keep=True)
            elif event.type in {"ESC", "RIGHTMOUSE"}:
                return self._finish(context, keep=False)
        self._header(context)
        return {"RUNNING_MODAL"}

    def _finish(self, context, keep):
        context.area.header_text_set(None)
        if self.obj is not None and (not keep or len(self.points) < 2):
            bpy.data.objects.remove(self.obj)
            self.obj = None
        if self.obj is None:
            return {"CANCELLED"}
        select_only(context, [self.obj])
        return {"FINISHED"}


class HARTA_OT_array(bpy.types.Operator):
    bl_idname = "harta.array"
    bl_label = "Multiplica"
    bl_description = ("Copii ale obiectului activ de-a lungul liniei selectate (selecteaza linia, apoi "
                      "obiectul, cu Shift). Fara linie, copiile merg drept in fata obiectului")
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return context.active_object is not None

    def execute(self, context):
        s = context.scene.harta
        src = context.active_object
        if not is_placeable(src):
            self.report({"WARNING"}, "Obiectul activ (ultimul selectat) trebuie sa fie cel de multiplicat")
            return {"CANCELLED"}
        lines = [o for o in context.selected_objects if o.get("harta_tip") == "linie"]
        lo, hi = local_box(src)
        step = s.spacing or max((hi.x - lo.x) * src.matrix_world.to_scale().x, 0.5)
        yaw0 = yaw_of(src)
        copies = []
        if lines:
            pts, cyclic = line_points(context, lines[0])
            for pos, direction in sample_polyline(pts, cyclic, step):
                # rotatia obiectului fata de axa X devine rotatia fata de linie
                yaw = math.atan2(direction.y, direction.x) + yaw0
                side = Vector((-direction.y, direction.x, 0.0))
                for k in ((1.0, -1.0) if s.both_sides else (1.0,)):
                    copies.append(place_copy(src, pos + side * (s.offset * k), yaw + (math.pi if k < 0 else 0.0)))
        else:
            forward = src.matrix_world.to_quaternion() @ Vector((1.0, 0.0, 0.0))
            forward.z = 0.0
            forward.normalize()
            for k in range(1, s.count):
                copies.append(place_copy(src, src.matrix_world.translation + forward * step * k, yaw0))
        ground = Ground(context)
        if ground:
            drop_to_ground(copies, ground)
        select_only(context, copies)
        self.report({"INFO"}, f"{len(copies)} copii, la {step:.1f} m una de alta")
        return {"FINISHED"}


class HARTA_OT_scatter(bpy.types.Operator):
    bl_idname = "harta.scatter"
    bl_label = "Imprastie in zona"
    bl_description = ("Copii la intamplare ale obiectelor selectate in interiorul liniei inchise selectate "
                      "(copaci, tufe, pietre, tomberoane)")
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        s = context.scene.harta
        zones = [o for o in context.selected_objects if o.get("harta_tip") == "linie"]
        palette = [o for o in context.selected_objects if is_placeable(o)]
        if not zones or not palette:
            self.report({"WARNING"}, "Selecteaza o linie inchisa (zona) si obiectele de imprastiat")
            return {"CANCELLED"}
        pts, _cyclic = line_points(context, zones[0])
        poly = [(p.x, p.y) for p in pts]
        if len(poly) < 3:
            self.report({"WARNING"}, "Zona are nevoie de cel putin 3 puncte")
            return {"CANCELLED"}
        rng = random.Random(s.seed)
        xs, ys = [p[0] for p in poly], [p[1] for p in poly]
        placed = []
        tries = 0
        min_d2 = s.min_dist ** 2
        while len(placed) < s.scatter_count and tries < s.scatter_count * 60:
            tries += 1
            x, y = rng.uniform(min(xs), max(xs)), rng.uniform(min(ys), max(ys))
            if point_in_polygon(x, y, poly) and all((x - px) ** 2 + (y - py) ** 2 >= min_d2 for px, py in placed):
                placed.append((x, y))
        copies = []
        for x, y in placed:
            src = rng.choice(palette)
            yaw = rng.uniform(0.0, 2.0 * math.pi) if s.random_yaw else yaw_of(src)
            scale = src.matrix_world.to_scale() * (1.0 + rng.uniform(-s.random_scale, s.random_scale))
            copies.append(place_copy(src, Vector((x, y, src.matrix_world.translation.z)), yaw, scale))
        ground = Ground(context)
        if ground:
            drop_to_ground(copies, ground)
        select_only(context, copies)
        self.report({"INFO"}, f"{len(copies)} copii in zona")
        return {"FINISHED"}


class HARTA_OT_open_library(bpy.types.Operator):
    bl_idname = "harta.open_library"
    bl_label = "Deschide biblioteca GTA"
    bl_description = "Asset Browser jos, pe biblioteca GTA V (generator): de acolo tragi modelele in scena"

    def execute(self, context):
        if open_asset_browser(context.window, context.screen) is None:
            self.report({"WARNING"}, "Nu am gasit loc pentru Asset Browser")
            return {"CANCELLED"}
        _TRIES["assets"] = 0
        bpy.app.timers.register(_set_library, first_interval=0.2)
        return {"FINISHED"}


class HARTA_OT_tool(bpy.types.Operator):
    bl_idname = "harta.tool"
    bl_label = "Unealta"
    tool: bpy.props.StringProperty()

    def execute(self, context):
        bpy.ops.wm.tool_set_by_id(name=self.tool)
        return {"FINISHED"}


class HARTA_PT_main(bpy.types.Panel):
    bl_label = "Harta"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Harta"
    bl_order = 0

    def draw(self, context):
        layout = self.layout
        s = context.scene.harta

        box = layout.box()
        box.label(text="1. Terenul & Relief", icon="WORLD")
        if any(_is_ground_obj(o) for o in context.scene.objects):
            box.label(text="Dupa ce sculptezi Teren:")
            op1 = box.operator("harta.drop_all", text="Muleaza TOT (strazi + cladiri)", icon="SNAP_FACE")
            op1.only_buildings = False
            op1.conform_roads = True
            op2 = box.operator("harta.drop_all", text="Doar cladirile pe teren", icon="HOME")
            op2.only_buildings = True
            op2.conform_roads = False
        else:
            col = box.column(align=True)
            col.prop(s, "center")
            col.prop(s, "size")
            col.prop(s, "z")
            box.operator("harta.new_map", icon="ADD")

        box = layout.box()
        box.label(text="2. Cladiri si obiecte", icon="HOME")
        box.operator("harta.open_library", icon="FILEBROWSER")
        box.label(text="Tragi modelele din Asset Browser (jos)")
        obj = context.active_object
        if obj is not None and obj.select_get():
            kind = FX.classify(obj)
            d = obj.dimensions
            text = {"gta": "model GTA", "nou": "model nou", "mlo": "interior GTA"}.get(kind, "nu se exporta")
            box.label(text=f"{obj.name}: {d.x:.1f} x {d.y:.1f} x {d.z:.1f} m ({text})")
        row = box.row(align=True)
        row.operator("harta.drop", text="Pune pe sol (J)", icon="TRIA_DOWN")
        box.operator("harta.foundation", text="Genereaza fundatie", icon="MESH_CUBE")
        row = box.row(align=True)
        row.operator("harta.rotate90", text="90 stanga", icon="LOOP_BACK").direction = 1
        row.operator("harta.rotate90", text="90 dreapta", icon="LOOP_FORWARDS").direction = -1
        box.operator("harta.snap", icon="SNAP_ON")

        box = layout.box()
        box.label(text="3. Linii, siruri si zone", icon="CURVE_BEZCURVE")
        box.operator("harta.draw_line", icon="CURVE_PATH")
        col = box.column(align=True)
        col.prop(s, "spacing")
        col.prop(s, "offset")
        col.prop(s, "both_sides")
        col.prop(s, "count")
        box.operator("harta.array", icon="MOD_ARRAY")
        col = box.column(align=True)
        col.prop(s, "scatter_count")
        col.prop(s, "min_dist")
        col.prop(s, "random_scale")
        col.prop(s, "random_yaw")
        col.prop(s, "seed")
        box.operator("harta.scatter", icon="PARTICLES")

        box = layout.box()
        box.label(text="4. Masurare", icon="DRIVER_DISTANCE")
        row = box.row(align=True)
        row.operator("harta.tool", text="Rigla", icon="DRIVER_DISTANCE").tool = "builtin.measure"
        row.operator("harta.tool", text="Selectie", icon="RESTRICT_SELECT_OFF").tool = "builtin.select_box"


# ------------------------------------------------------------------------------------------ texturi GTA 1-click

_GTA_PAL_CACHE = None
_GTA_FAM_ENUM_CACHE = []


def _load_gta_palette():
    global _GTA_PAL_CACHE
    if _GTA_PAL_CACHE is not None:
        return _GTA_PAL_CACHE
    import json
    lib_dirs = [
        ROOT / "output" / "gta_asset_library",
        ROOT / "output" / "paleta_tmp",
    ]
    pal_paths = [
        Path(r"C:\FXServer\server-data\resources\[gta_bucuresti]\mapeditor\paleta.json"),
        ROOT / "output" / "paleta.json",
    ]
    # indexeaza toate .dds locale (lowercase -> Path)
    dds_map = {}
    for d in lib_dirs:
        if d.is_dir():
            for p in d.glob("*.dds"):
                dds_map.setdefault(p.stem.lower(), p)
    fams = []
    pal_file = next((p for p in pal_paths if p.is_file()), None)
    if pal_file:
        try:
            data = json.loads(pal_file.read_text(encoding="utf-8"))
            for fam in data.get("familii", []):
                items = []
                for t in fam.get("texturi", []):
                    tn = str(t.get("tex", ""))
                    fp = dds_map.get(tn.lower())
                    if fp:
                        items.append((tn, fp, float(t.get("scala", 4.0) or 4.0)))
                if items:
                    fams.append((fam.get("id", "alt"), fam.get("nume", fam.get("id", "Alte")), items))
        except Exception:
            pass
    # fallback: toate .dds din gta_asset_library daca nu s-a gasit paleta
    if not fams and dds_map:
        all_items = [(k, v, 4.0) for k, v in sorted(dds_map.items()) if not k.endswith(("_n", "_nm", "_nrm", "_s"))][:80]
        fams.append(("toate", "Biblioteca GTA", all_items))
    _GTA_PAL_CACHE = (fams, dds_map)
    return _GTA_PAL_CACHE


def _gta_tex_family_items():
    global _GTA_FAM_ENUM_CACHE
    fams, _ = _load_gta_palette()
    _GTA_FAM_ENUM_CACHE = [(fid, f"{fname} ({len(it)})", "") for fid, fname, it in fams] or [("none", "Fara texturi", "")]
    return _GTA_FAM_ENUM_CACHE


def _get_or_make_gta_mat(tex_name, dds_path, uv_mul=1.0):
    mname = f"gta_tex_{tex_name}" if abs(uv_mul - 1.0) < 1e-3 else f"gta_tex_{tex_name}_{uv_mul:.1f}"
    mat = bpy.data.materials.get(mname)
    if mat is not None:
        return mat
    mat = bpy.data.materials.new(mname)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Roughness"].default_value = 0.82
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

    img = bpy.data.images.load(str(dds_path), check_existing=True)
    tex = nt.nodes.new("ShaderNodeTexImage")
    tex.image = img
    tc = nt.nodes.new("ShaderNodeTexCoord")
    mp = nt.nodes.new("ShaderNodeMapping")
    mp.inputs["Scale"].default_value = (uv_mul, uv_mul, 1.0)
    nt.links.new(tc.outputs["UV"], mp.inputs["Vector"])
    nt.links.new(mp.outputs["Vector"], tex.inputs["Vector"])
    nt.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])

    # leaga normal map daca exista langa .dds
    _, dds_map = _load_gta_palette()
    for suf in ("_n", "_nm", "_nrm"):
        np_path = dds_map.get(tex_name.lower() + suf)
        if np_path:
            nimg = bpy.data.images.load(str(np_path), check_existing=True)
            nimg.colorspace_settings.name = "Non-Color"
            ntex = nt.nodes.new("ShaderNodeTexImage")
            ntex.image = nimg
            nmap = nt.nodes.new("ShaderNodeNormalMap")
            nmap.inputs["Strength"].default_value = 0.65
            nt.links.new(mp.outputs["Vector"], ntex.inputs["Vector"])
            nt.links.new(ntex.outputs["Color"], nmap.inputs["Color"])
            nt.links.new(nmap.outputs["Normal"], bsdf.inputs["Normal"])
            break
    return mat


class HARTA_OT_apply_gta_tex(bpy.types.Operator):
    bl_idname = "harta.apply_gta_tex"
    bl_label = "Aplica textura GTA"
    bl_options = {"REGISTER", "UNDO"}
    tex_name: bpy.props.StringProperty()
    dds_path: bpy.props.StringProperty()

    def execute(self, context):
        objs = [o for o in context.selected_objects if o.type == "MESH"]
        if not objs:
            self.report({"WARNING"}, "Selecteaza cel putin un obiect (ex. un cvartal sau trotuar)")
            return {"CANCELLED"}
        mat = _get_or_make_gta_mat(self.tex_name, self.dds_path, context.scene.harta.tex_scale)
        if context.mode == "EDIT_MESH":
            import bmesh
            for o in objs:
                if mat.name not in o.data.materials:
                    o.data.materials.append(mat)
                mi = o.data.materials.find(mat.name)
                bm = bmesh.from_edit_mesh(o.data)
                for f in bm.faces:
                    if f.select:
                        f.material_index = mi
                bmesh.update_edit_mesh(o.data)
        else:
            for o in objs:
                if o.data.materials:
                    o.data.materials[0] = mat
                else:
                    o.data.materials.append(mat)
        self.report({"INFO"}, f"Aplicat {self.tex_name} pe {len(objs)} obiect(e)")
        return {"FINISHED"}


class HARTA_PT_textures(bpy.types.Panel):
    bl_label = "5. Texturi GTA (1-click)"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Harta"
    bl_order = 1

    def draw(self, context):
        layout = self.layout
        s = context.scene.harta
        fams, _ = _load_gta_palette()
        if not fams:
            layout.label(text="Nu s-au gasit .dds in gta_asset_library", icon="ERROR")
            return
        col = layout.column(align=True)
        col.prop(s, "tex_family", text="")
        row = col.row(align=True)
        row.prop(s, "tex_search", text="", icon="VIEWZOOM")
        row.prop(s, "tex_scale", text="UV")

        cur = next((it for fid, _, it in fams if fid == s.tex_family), fams[0][2])
        q = s.tex_search.strip().lower()
        shown = [x for x in cur if not q or q in x[0].lower()][:24]
        grid = layout.column(align=True)
        for tname, fp, _ in shown:
            op = grid.operator("harta.apply_gta_tex", text=tname, icon="TEXTURE")
            op.tex_name = tname
            op.dds_path = str(fp)
        if len(cur) > len(shown):
            layout.label(text=f"+ inca {len(cur) - len(shown)} (foloseste Cauta)")


# ------------------------------------------------------------------------------------------ chunk-uri (harta pe bucati)

def _find_chunks_dir():
    """Gaseste folderul *_chunks pentru fisierul .blend deschis acum (chunk, MASTER sau harta intreaga)."""
    if not bpy.data.filepath:
        return None
    fp = Path(bpy.data.filepath).resolve()
    if fp.parent.name.endswith("_chunks") and (fp.parent / "chunks_info.json").is_file():
        return fp.parent
    cand = fp.parent / f"{fp.stem}_chunks"
    if cand.is_dir():
        return cand
    stem_clean = fp.stem.replace("_merged", "").replace("_MASTER", "")
    cand2 = fp.parent / f"{stem_clean}_chunks"
    if cand2.is_dir():
        return cand2
    return None


def _chunk_plan_json_path():
    if not bpy.data.filepath:
        return None
    fp = Path(bpy.data.filepath).resolve()
    stem = fp.stem.replace("_merged", "").replace("_MASTER", "")
    base_dir = fp.parent.parent if fp.parent.name.endswith("_chunks") else fp.parent
    cand = base_dir / f"{stem}.json"
    return cand if cand.is_file() else None


def _make_chunk_box_obj(name, slug, x0, y0, x1, y1, z0=-10.0, z1=140.0):
    cx, cy, cz = (x0 + x1) * 0.5, (y0 + y1) * 0.5, (z0 + z1) * 0.5
    hx, hy, hz = max(5.0, (x1 - x0) * 0.5), max(5.0, (y1 - y0) * 0.5), max(5.0, (z1 - z0) * 0.5)
    verts = [
        (-hx, -hy, -hz), (hx, -hy, -hz), (hx, hy, -hz), (-hx, hy, -hz),
        (-hx, -hy,  hz), (hx, -hy,  hz), (hx, hy,  hz), (-hx, hy,  hz),
    ]
    faces = [(0, 1, 2, 3), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]
    me = bpy.data.meshes.new(f"ChunkBox_{slug}")
    me.from_pydata(verts, [], faces)
    me.update()
    obj = bpy.data.objects.new(f"ChunkBox_{name}", me)
    obj.location = (cx, cy, cz)
    obj.display_type = "WIRE"
    obj.show_name = True
    obj.show_in_front = True
    obj["harta_tip"] = "previzualizare"
    obj["chunk_id"] = slug
    obj["chunk_nume"] = name
    return obj


class HARTA_OT_preview_chunks(bpy.types.Operator):
    bl_idname = "harta.preview_chunks"
    bl_label = "Previzualizeaza / Editeaza chunk-uri"
    bl_description = ("Afiseaza cutii wireframe editabile peste harta (din plan.json sau grila auto). "
                      "Le poti muta cu G si redimensiona cu S+X / S+Y inainte sa imparti harta!")
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        import json
        # Stergem preview vechi
        old_col = bpy.data.collections.get("_Chunk_Preview")
        if old_col is not None:
            for o in list(old_col.objects):
                bpy.data.objects.remove(o, do_unlink=True)
            bpy.data.collections.remove(old_col)

        col = bpy.data.collections.new("_Chunk_Preview")
        context.scene.collection.children.link(col)

        zones = []
        pjson = _chunk_plan_json_path()
        if pjson is not None:
            try:
                zones = json.loads(pjson.read_text(encoding="utf-8")).get("chunks") or []
            except (OSError, ValueError):
                zones = []

        if not zones:
            # Generam grila initiala din limitele obiectelor din scena
            size = float(context.scene.harta.chunk_size)
            mc = _load_tool("map_chunks")
            objs = [o for o in context.scene.objects
                    if o.type not in ("CAMERA", "LIGHT", "SPEAKER") and o.get("harta_tip") != "previzualizare"]
            if not objs:
                self.report({"WARNING"}, "Scena nu are obiecte")
                return {"CANCELLED"}
            pts = [mc._obj_xy_center(o) for o in objs]
            min_x, max_x = min(p[0] for p in pts), max(p[0] for p in pts)
            min_y, max_y = min(p[1] for p in pts), max(p[1] for p in pts)
            nx = max(1, int(math.ceil((max_x - min_x) / size)))
            ny = max(1, int(math.ceil((max_y - min_y) / size)))
            for ix in range(nx):
                for iy in range(ny):
                    x0, x1 = min_x + ix * size, min_x + (ix + 1) * size
                    y0, y1 = min_y + iy * size, min_y + (iy + 1) * size
                    if any(x0 <= p[0] <= x1 and y0 <= p[1] <= y1 for p in pts):
                        zones.append({"id": f"{ix}_{iy}", "nume": f"Zona_{ix}_{iy}",
                                      "x0": round(x0, 1), "y0": round(y0, 1),
                                      "x1": round(x1, 1), "y1": round(y1, 1)})

        for i, z in enumerate(zones):
            nm = str(z.get("nume") or z.get("id") or f"Zona_{i+1}")
            sl = str(z.get("id") or nm)
            box_o = _make_chunk_box_obj(nm, sl, float(z["x0"]), float(z["y0"]), float(z["x1"]), float(z["y1"]))
            col.objects.link(box_o)
        self.report({"INFO"}, f"{len(zones)} cutii de chunk afisate! Muta cu G, redimensioneaza cu S+X / S+Y, apoi Imparte.")
        return {"FINISHED"}


class HARTA_OT_save_chunk_zones(bpy.types.Operator):
    bl_idname = "harta.save_chunk_zones"
    bl_label = "Salveaza zonele in browser (.json)"
    bl_description = "Salveaza cutiile _Chunk_Preview modificate in fisierul .json al orasului ca sa le vezi si in browser"

    def execute(self, context):
        import json
        mc = _load_tool("map_chunks")
        zones = mc.read_preview_boxes_from_scene()
        if not zones:
            self.report({"WARNING"}, "Nu exista cutii _Chunk_Preview in scena")
            return {"CANCELLED"}
        pjson = _chunk_plan_json_path()
        if pjson is None:
            self.report({"WARNING"}, "Nu am gasit fisierul .json al planului langa .blend")
            return {"CANCELLED"}
        data = json.loads(pjson.read_text(encoding="utf-8"))
        palette = ["#38bdf8", "#f59e0b", "#34d399", "#f472b6", "#a78bfa", "#fb7185", "#2dd4bf", "#facc15"]
        for i, z in enumerate(zones):
            z["culoare"] = palette[i % len(palette)]
        data["chunks"] = zones
        pjson.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
        self.report({"INFO"}, f"Salvat {len(zones)} zone de chunk in {pjson.name} (apasa F5 in browser)!")
        return {"FINISHED"}


class HARTA_OT_clear_chunk_preview(bpy.types.Operator):
    bl_idname = "harta.clear_chunk_preview"
    bl_label = "Sterge preview chunk-uri"
    bl_description = "Ascunde / sterge cutiile wireframe din colectia _Chunk_Preview"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        col = bpy.data.collections.get("_Chunk_Preview")
        if col is not None:
            for o in list(col.objects):
                bpy.data.objects.remove(o, do_unlink=True)
            bpy.data.collections.remove(col)
        return {"FINISHED"}


class HARTA_OT_split_chunks(bpy.types.Operator):
    bl_idname = "harta.split_chunks"
    bl_label = "Imparte harta in chunk-uri"
    bl_description = ("Imparte harta curenta in fisiere mici chunk_X_Y.blend (editare rapida la 60 FPS) "
                      "si creeaza <harta>_MASTER.blend care le leaga automat pe toate")
    bl_options = {"REGISTER"}

    def execute(self, context):
        import subprocess
        if not bpy.data.filepath:
            self.report({"WARNING"}, "Salveaza intai fisierul .blend (Ctrl+S) ca sa stiu unde pun chunk-urile")
            return {"CANCELLED"}
        fp = Path(bpy.data.filepath).resolve()
        if fp.parent.name.endswith("_chunks"):
            self.report({"WARNING"}, "Esti deja intr-un chunk! Deschide harta intreaga ca s-o imparti.")
            return {"CANCELLED"}
        mc = _load_tool("map_chunks")
        out_dir = fp.parent / f"{fp.stem}_chunks"
        res = mc.split_current_scene(out_dir, chunk_size=float(context.scene.harta.chunk_size), base_name=fp.stem)
        # Construim MASTER.blend intr-un Blender rapid in fundal ca sa nu inchidem scena curenta
        subprocess.run(
            [bpy.app.binary_path, "-b", "--factory-startup", "-P", str(ROOT / "tools" / "map_chunks.py"), "--",
             "--master", str(out_dir), "--out", str(res["master_path"])],
            capture_output=True, text=True, check=False,
        )
        subprocess.Popen(["explorer.exe", str(out_dir)])
        self.report({"INFO"}, f"Gata! {res['count']} chunk-uri + {Path(res['master_path']).name} in {out_dir.name}/")
        return {"FINISHED"}


class HARTA_OT_merge_chunks(bpy.types.Operator):
    bl_idname = "harta.merge_chunks"
    bl_label = "Reuneste chunk-urile (pt. Export)"
    bl_description = ("Salveaza chunk-ul curent si reuneste toate chunk-urile modificate intr-un singur "
                      "<harta>_merged.blend gata de export in FiveM din browser")
    bl_options = {"REGISTER"}

    def execute(self, context):
        import subprocess
        cdir = _find_chunks_dir()
        if not cdir:
            self.report({"WARNING"}, "Nu am gasit niciun folder *_chunks langa fisierul curent")
            return {"CANCELLED"}
        if bpy.data.filepath and Path(bpy.data.filepath).stem.startswith("chunk_"):
            bpy.ops.wm.save_mainfile()
        base = cdir.name[:-len("_chunks")] if cdir.name.endswith("_chunks") else cdir.name
        out_blend = cdir.parent / f"{base}_merged.blend"
        proc = subprocess.run(
            [bpy.app.binary_path, "-b", "--factory-startup", "-P", str(ROOT / "tools" / "map_chunks.py"), "--",
             "--merge", str(cdir), "--out", str(out_blend)],
            capture_output=True, text=True, check=False,
        )
        if proc.returncode != 0 or not out_blend.is_file():
            self.report({"ERROR"}, "Reunirea chunk-urilor a esuat (vezi consola Blender)")
            return {"CANCELLED"}
        self.report({"INFO"}, f"Reunit in {out_blend.name}! Acum il poti alege in browser la Export -> Din Blender (.blend)")
        return {"FINISHED"}


class HARTA_OT_open_chunks_dir(bpy.types.Operator):
    bl_idname = "harta.open_chunks_dir"
    bl_label = "Deschide folderul chunk-uri"
    bl_description = "Deschide folderul cu chunk_X_Y.blend si MASTER.blend in Windows Explorer"

    def execute(self, context):
        import subprocess
        cdir = _find_chunks_dir()
        if not cdir:
            self.report({"WARNING"}, "Nu exista inca chunk-uri pentru harta asta. Apasa 'Imparte harta in chunk-uri'.")
            return {"CANCELLED"}
        subprocess.Popen(["explorer.exe", str(cdir)])
        return {"FINISHED"}


class HARTA_PT_chunks(bpy.types.Panel):
    bl_label = "6. Chunk-uri (pe bucati)"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Harta"
    bl_order = 2

    def draw(self, context):
        layout = self.layout
        s = context.scene.harta
        cdir = _find_chunks_dir()
        in_chunk = bool(bpy.data.filepath and Path(bpy.data.filepath).stem.startswith("chunk_"))
        if in_chunk:
            layout.label(text=f"Editezi: {Path(bpy.data.filepath).name}", icon="FILE_3D")
            layout.label(text="Salveaza (Ctrl+S), MASTER se actualizeaza singur")
        else:
            has_prev = bpy.data.collections.get("_Chunk_Preview") is not None
            layout.prop(s, "chunk_size")
            layout.operator("harta.preview_chunks", text="Previzualizeaza / Editeaza margini", icon="SHADING_BBOX")
            if has_prev:
                layout.label(text="Muta cu G, intinde cu S+X / S+Y")
                row = layout.row(align=True)
                row.operator("harta.save_chunk_zones", text="Salveaza in browser", icon="FILE_TICK")
                row.operator("harta.clear_chunk_preview", text="", icon="TRASH")
            layout.operator("harta.split_chunks",
                            text="Imparte pe cutiile tale" if has_prev else "Imparte harta in chunk-uri",
                            icon="MOD_EXPLODE")
        if cdir:
            layout.separator()
            layout.operator("harta.merge_chunks", icon="AUTOMERGE_ON")
            layout.operator("harta.open_chunks_dir", icon="FILE_FOLDER")


# ------------------------------------------------------------------------------------------ ecranul

_TRIES = {"screen": 0, "assets": 0}


def _try(step, fn, *args):
    """Un pas din aranjarea ecranului; o eroare se scrie in consola si nu opreste pasii urmatori."""
    try:
        return fn(*args)
    except Exception:
        import traceback
        print(f"[harta] {step}:")
        traceback.print_exc()
        return None


def open_asset_browser(window, screen):
    """Asset Browser jos: unul existent, altfel fereastra lata de jos (Timeline in ecranul implicit)
    devine Asset Browser, altfel viewport-ul se imparte in doua. Intoarce zona sau None."""
    assets = next((a for a in screen.areas if a.ui_type == "ASSETS"), None)
    if assets is not None:
        return assets
    wide = [a for a in screen.areas if a.type != "VIEW_3D" and a.width >= window.width * 0.5]
    bottom = min(wide, key=lambda a: a.y, default=None)
    if bottom is None:
        view = max((a for a in screen.areas if a.type == "VIEW_3D"), key=lambda a: a.width * a.height, default=None)
        if view is None:
            return None
        with bpy.context.temp_override(window=window, screen=screen, area=view):
            bpy.ops.screen.area_split(direction="HORIZONTAL", factor=0.3)
        bottom = min((a for a in screen.areas if a.type == "VIEW_3D"), key=lambda a: a.y)
    with bpy.context.temp_override(window=window, screen=screen, area=bottom):
        bottom.ui_type = "ASSETS"
    target = int(window.height * 0.33)          # mai inalt, ca sa se vada miniaturile
    if bottom.height < target:
        with bpy.context.temp_override(window=window, screen=screen, area=bottom):
            _try("marit Asset Browser", bpy.ops.screen.area_move, x=bottom.x + bottom.width // 2,
                 y=bottom.y + bottom.height + 1, delta=target - bottom.height)
    return bottom


def _set_library():
    """Biblioteca GTA in Asset Browser (zona are parametri abia dupa ce s-a desenat o data)."""
    pending = False
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.ui_type != "ASSETS":
                continue
            params = getattr(area.spaces.active, "params", None)
            if params is None:
                pending = True
                continue
            if getattr(params, "asset_library_reference", None) != LIBRARY_NAME:
                _try("aleasa biblioteca GTA", setattr, params, "asset_library_reference", LIBRARY_NAME)
            area.tag_redraw()
    _TRIES["assets"] += 1
    return 0.3 if pending and _TRIES["assets"] < 30 else None


def _setup_viewport(area):
    space = area.spaces.active
    space.clip_start = 0.1
    space.clip_end = 10000.0
    space.shading.type = "SOLID"
    space.shading.color_type = "TEXTURE"
    space.show_region_ui = True


def _setup_import_method():
    lib = bpy.context.preferences.filepaths.asset_libraries.get(LIBRARY_NAME)
    if lib is not None and getattr(lib, "import_method", "APPEND_REUSE") != "APPEND_REUSE":
        lib.import_method = "APPEND_REUSE"      # tras in scena, modelul GTA se poate muta (cu Link nu)


def _setup_screen():
    """La pornire si la fiecare fisier deschis: viewport cu texturi, Asset Browser jos, biblioteca GTA."""
    windows = list(bpy.context.window_manager.windows)
    if not windows or any(w.screen is None for w in windows):
        _TRIES["screen"] += 1                   # fereastra nu e gata inca
        return 0.5 if _TRIES["screen"] < 40 else None
    _try("metoda de import", _setup_import_method)
    for window in windows:
        for area in window.screen.areas:
            if area.type == "VIEW_3D":
                _try("viewport", _setup_viewport, area)
        _try("Asset Browser", open_asset_browser, window, window.screen)
    _TRIES["assets"] = 0
    bpy.app.timers.register(_set_library, first_interval=0.3, persistent=True)
    return None


@bpy.app.handlers.persistent
def _on_load(_dummy):
    _TRIES["screen"] = 0
    bpy.app.timers.register(_setup_screen, first_interval=0.3, persistent=True)


KEYMAPS = []


def _register_keys():
    kc = bpy.context.window_manager.keyconfigs.addon
    if kc is None:
        return
    km = kc.keymaps.new(name="Object Mode", space_type="EMPTY")
    KEYMAPS.append((km, km.keymap_items.new("harta.drop", "J", "PRESS")))
    KEYMAPS.append((km, km.keymap_items.new("view3d.view_selected", "F", "PRESS")))


CLASSES = (HartaSettings, HARTA_OT_new_map, HARTA_OT_drop, HARTA_OT_drop_all, HARTA_OT_foundation, HARTA_OT_rotate90, HARTA_OT_snap, HARTA_OT_draw_line,
           HARTA_OT_array, HARTA_OT_scatter, HARTA_OT_open_library, HARTA_OT_tool, HARTA_OT_apply_gta_tex,
           HARTA_OT_preview_chunks, HARTA_OT_save_chunk_zones, HARTA_OT_clear_chunk_preview,
           HARTA_OT_split_chunks, HARTA_OT_merge_chunks, HARTA_OT_open_chunks_dir,
           HARTA_PT_main, HARTA_PT_textures, HARTA_PT_chunks)


def register():
    for cls in CLASSES:
        old = getattr(bpy.types, cls.__name__, None)
        if old is not None:
            try:
                bpy.utils.unregister_class(old)
            except RuntimeError:
                pass
        bpy.utils.register_class(cls)
    bpy.types.Scene.harta = bpy.props.PointerProperty(type=HartaSettings)
    _register_keys()
    if not bpy.app.background:
        handlers = bpy.app.handlers.load_post
        for handler in [h for h in handlers if getattr(h, "__name__", "") == "_on_load"]:
            handlers.remove(handler)
        handlers.append(_on_load)
        bpy.app.timers.register(_setup_screen, first_interval=0.5, persistent=True)


if __name__ == "__main__":
    register()
