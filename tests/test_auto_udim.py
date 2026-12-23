"""Run with Blender's Python module:  python tests/test_auto_udim.py
or with Blender itself:              blender -b --python tests/test_auto_udim.py
"""
import importlib.util
import os
import sys
import unittest

import bpy
import bmesh  # must come after bpy

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PKG = "aconite_blender_tools"
_spec = importlib.util.spec_from_file_location(
    PKG, os.path.join(ROOT, "__init__.py"), submodule_search_locations=[ROOT])
addon = importlib.util.module_from_spec(_spec)
sys.modules[PKG] = addon
_spec.loader.exec_module(addon)
au = sys.modules[PKG + ".auto_udim"]

EPS = 2e-4
SQUARE = ((0, 0), (1, 0), (1, 1), (0, 1))


def make(name, rects, scale3d=1.0, uv=True):
    """rects: (x, y, w, h) in UV space. Each is a separate 2-quad strip island."""
    me = bpy.data.meshes.new(name)
    bm = bmesh.new()
    layer = bm.loops.layers.uv.new("UVMap") if uv else None
    for i, (x, y, w, h) in enumerate(rects):
        sx = 3 * i
        rows = [[bm.verts.new((sx + a * scale3d, b * scale3d / 2, 0)) for a in (0, 1)] for b in (0, 1, 2)]
        for r in (0, 1):
            f = bm.faces.new((rows[r][0], rows[r][1], rows[r + 1][1], rows[r + 1][0]))
            if layer:
                for l, (a, b) in zip(f.loops, SQUARE):
                    l[layer].uv = (x + a * w, y + (r + b) * h / 2)
    bm.to_mesh(me)
    bm.free()
    ob = bpy.data.objects.new(name, me)
    bpy.context.collection.objects.link(ob)
    return ob


def edit(*obs):
    for o in obs:
        o.select_set(True)
    bpy.context.view_layer.objects.active = obs[0]
    bpy.ops.object.mode_set(mode='EDIT')
    bpy.context.scene.tool_settings.use_uv_select_sync = False


def bm_of(ob):
    bm = bmesh.from_edit_mesh(ob.data)
    bm.faces.ensure_lookup_table()
    return bm


def pick(ob, islands, faces=(0, 1)):
    """Select islands (two faces each) in the UV editor, sync off."""
    if not ob.data.uv_layers:
        return
    bm = bm_of(ob)
    want = {i * 2 + f for i in islands for f in faces}
    for f in bm.faces:
        f.select = True
        au.set_uv_select(bm, f, bm.loops.layers.uv.active, f.index in want)
    bmesh.update_edit_mesh(ob.data)


def box(ob, i):
    bm = bm_of(ob)
    uv = bm.loops.layers.uv.active
    pts = [l[uv].uv for f in bm.faces[i * 2:i * 2 + 2] for l in f.loops]
    return (min(p.x for p in pts), min(p.y for p in pts), max(p.x for p in pts), max(p.y for p in pts))


def marks(ob):
    bm = bm_of(ob)
    lay = bm.faces.layers.int.get(au.ATTR)
    return [f[lay] if lay else 0 for f in bm.faces]


def mark(tile, size, *targets):
    p = bpy.context.scene.aconite_udim
    p.tile, p.size = tile, str(size)
    for ob in bpy.context.objects_in_mode_unique_data:
        pick(ob, dict(targets).get(ob, ()))
    return bpy.ops.uv.aconite_udim_mark()


class Base(unittest.TestCase):
    def setUp(self):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        addon.register()
        self.p = bpy.context.scene.aconite_udim

    def tearDown(self):
        if bpy.context.object and bpy.context.object.mode == 'EDIT':
            bpy.ops.object.mode_set(mode='OBJECT')
        addon.unregister()

    def near(self, a, b, tol=EPS):
        self.assertEqual(len(a), len(b))
        for x, y in zip(a, b):
            self.assertAlmostEqual(x, y, delta=tol)

    def inside(self, b, tile, pad=0.0):
        u, v = (tile - 1001) % 10, (tile - 1001) // 10
        self.assertGreaterEqual(b[0], u + pad - EPS)
        self.assertGreaterEqual(b[1], v + pad - EPS)
        self.assertLessEqual(b[2], u + 1 - pad + EPS)
        self.assertLessEqual(b[3], v + 1 - pad + EPS)


class Marking(Base):
    def test_one_face_marks_whole_island(self):
        a = make("a", [(0, 0, .2, .2), (.5, .5, .2, .2)])
        edit(a)
        pick(a, [0], faces=(1,))
        self.p.tile = 1003
        self.assertEqual(bpy.ops.uv.aconite_udim_mark(), {'FINISHED'})
        self.assertEqual(marks(a), [1003, 1003, 0, 0])

    def test_mark_with_sync_on(self):
        a = make("a", [(0, 0, .2, .2), (.5, .5, .2, .2)])
        edit(a)
        bpy.context.scene.tool_settings.use_uv_select_sync = True
        bpy.ops.mesh.select_mode(type='FACE')
        bpy.ops.mesh.select_all(action='DESELECT')
        bm = bm_of(a)
        bm.faces[2].select = True
        bmesh.update_edit_mesh(a.data)
        bpy.ops.uv.aconite_udim_mark()
        self.assertEqual(marks(a), [0, 0, 1001, 1001])

    def test_size_belongs_to_tile(self):
        a = make("a", [(0, 0, .2, .2), (.5, .5, .2, .2)])
        edit(a)
        mark(1001, 4096, (a, [0]))
        mark(1001, 2048, (a, [1]))
        self.assertEqual(au.tile_size(bpy.context.scene, 1001), 2048)
        self.assertEqual(len(self.p.tiles), 1)

    def test_unmark_and_select(self):
        a = make("a", [(0, 0, .2, .2), (.5, .5, .2, .2)])
        edit(a)
        mark(1001, 4096, (a, [0, 1]))
        pick(a, [1])
        bpy.ops.uv.aconite_udim_unmark()
        self.assertEqual(marks(a), [1001, 1001, 0, 0])
        for sync in (False, True):
            bpy.context.scene.tool_settings.use_uv_select_sync = sync
            bpy.ops.uv.aconite_udim_select(tile=0)
            bm = bm_of(a)  # keeps the faces below valid
            sel = au.selected_islands(bpy.context, a.data)
            self.assertEqual([sorted(f.index for f in i) for i in sel], [[2, 3]])

    def test_nothing_selected_or_no_uv(self):
        a, b = make("a", [(0, 0, .2, .2)]), make("b", [(0, 0, 1, 1)], uv=False)
        edit(a, b)
        self.assertEqual(mark(1001, 1024), {'CANCELLED'})
        self.assertEqual(mark(1001, 1024, (a, [0])), {'FINISHED'})
        self.assertEqual(bpy.ops.uv.aconite_udim_place(), {'FINISHED'})
        self.assertIsNone(bm_of(b).loops.layers.uv.active)

    def test_object_mode_is_refused(self):
        make("a", [(0, 0, .2, .2)])
        for op in ("mark", "unmark", "select", "place", "create_image"):
            self.assertFalse(getattr(bpy.ops.uv, "aconite_udim_" + op).poll())


class Placing(Base):
    def test_tiles_padding_and_unmarked(self):
        a = make("a", [(0, 0, .5, .5), (.6, .1, .2, .2), (.1, .1, .1, .1), (.3, .3, .3, .1)])
        edit(a)
        mark(1001, 4096, (a, [0, 1]))
        mark(1012, 1024, (a, [2]))
        self.p.padding = 16
        self.assertEqual(bpy.ops.uv.aconite_udim_place(), {'FINISHED'})
        self.inside(box(a, 0), 1001, 16 / 4096)
        self.inside(box(a, 1), 1001, 16 / 4096)
        self.near(box(a, 2), (1 + 1 / 64, 1 + 1 / 64, 2 - 1 / 64, 2 - 1 / 64))
        self.near(box(a, 3), (.3, .3, .6, .4), 1e-6)

    def test_keeps_proportions(self):
        a = make("a", [(0, 0, .4, .4), (.6, .1, .1, .1)])
        edit(a)
        mark(1001, 4096, (a, [0, 1]))
        bpy.ops.uv.aconite_udim_place()
        w = [box(a, i)[2] - box(a, i)[0] for i in (0, 1)]
        self.assertAlmostEqual(w[0] / w[1], 4, delta=.01)

    def test_even_detail(self):
        a = make("a", [(0, 0, .4, .4), (.6, .1, .1, .1)])
        edit(a)
        mark(1001, 4096, (a, [0, 1]))
        self.p.even_detail = True
        bpy.ops.uv.aconite_udim_place()
        w = [box(a, i)[2] - box(a, i)[0] for i in (0, 1)]
        self.assertAlmostEqual(w[0] / w[1], 1, delta=.01)

    def test_stacks_move_together_partial_overlap_splits(self):
        a = make("a", [(0, 0, .2, .3), (.2, 0, -.2, .3), (.05, .05, .4, .4)])
        b = make("b", [(0, 0, .2, .3)])
        edit(a, b)
        for rot in (False, True):
            self.p.allow_rotation = rot
            mark(1002, 2048, (a, [0, 1, 2]), (b, [0]))
            bpy.ops.uv.aconite_udim_place()
            r = box(a, 0)
            self.near(box(a, 1), r)
            self.near(box(b, 0), r)
            o = box(a, 2)
            self.inside(r, 1002)
            self.inside(o, 1002)
            self.assertTrue(o[0] >= r[2] or o[2] <= r[0] or o[1] >= r[3] or o[3] <= r[1])

    def test_far_uvs_and_repeat(self):
        a = make("a", [(5.2, 3.1, .5, .5), (-2, 0, .2, .2)])
        edit(a)
        mark(1003, 1024, (a, [0, 1]))
        bpy.ops.uv.aconite_udim_place()
        first = box(a, 0)
        bpy.ops.uv.aconite_udim_place()
        again = box(a, 0)
        self.assertAlmostEqual(again[2] - again[0], first[2] - first[0], delta=.02)
        self.inside(box(a, 0), 1003)
        self.inside(box(a, 1), 1003)

    def test_hidden_faces_pins_and_selection_restored(self):
        a = make("a", [(0, 0, .2, .2), (.5, .5, .2, .2)])
        edit(a)
        mark(1002, 1024, (a, [0]))
        bm = bm_of(a)
        uv = bm.loops.layers.uv.active
        for l in bm.faces[0].loops:
            l[uv].pin_uv = True
        pick(a, [1])
        bm.faces[1].hide_set(True)
        bmesh.update_edit_mesh(a.data)

        def state():
            bm = bm_of(a)
            return [[(e.select, e.hide) for e in s] for s in (bm.verts, bm.edges, bm.faces)] + [
                [au.get_uv_select(bm, f, bm.loops.layers.uv.active) for f in bm.faces]]
        before = state()
        bpy.ops.uv.aconite_udim_place()
        self.assertEqual(state(), before)
        self.near(box(a, 0), (1 + 1 / 64, 1 / 64, 2 - 1 / 64, 1 - 1 / 64))
        self.assertFalse(bpy.context.scene.tool_settings.use_uv_select_sync)

    def test_large_padding_stays_inside(self):
        a = make("a", [(i % 10 / 10, i // 10 / 10, .08, .08) for i in range(100)])
        edit(a)
        mark(1001, 1024, (a, range(100)))
        self.p.padding = 128
        bpy.ops.uv.aconite_udim_place()
        for i in range(100):
            b = box(a, i)
            self.inside(b, 1001)
            self.assertGreater(b[2] - b[0], 1e-2)

    def test_non_square_material_image(self):
        a = make("a", [(0, 0, .2, .4), (0, 0, .2, .4), (.5, .1, .4, .1)])
        img = bpy.data.images.new("wide", 2048, 512)
        mat = bpy.data.materials.new("m")
        mat.use_nodes = True
        n = mat.node_tree.nodes.new('ShaderNodeTexImage')
        n.image = img
        mat.node_tree.nodes.active = n
        a.data.materials.append(mat)
        edit(a)
        mark(1002, 1024, (a, [0, 1, 2]))
        self.p.allow_rotation = True
        bpy.ops.uv.aconite_udim_place()
        self.near(box(a, 0), box(a, 1))
        b = box(a, 0)
        w, h = b[2] - b[0], b[3] - b[1]
        self.assertAlmostEqual(max(w, h) / min(w, h), 2, delta=.02)
        for i in range(3):
            self.inside(box(a, i), 1002)

    def test_nothing_marked(self):
        a = make("a", [(0, 0, .2, .2)])
        edit(a)
        self.assertEqual(bpy.ops.uv.aconite_udim_place(), {'CANCELLED'})


class ImageAndPanel(Base):
    def test_image_sizes(self):
        a = make("a", [(0, 0, .2, .2), (.5, .5, .2, .2)])
        edit(a)
        mark(1002, 2048, (a, [0]))
        mark(1011, 1024, (a, [1]))
        for n in (1, 2):
            self.assertEqual(bpy.ops.uv.aconite_udim_create_image(), {'FINISHED'})
            self.assertEqual(len(bpy.data.images), n)
        img = bpy.data.images[0]
        self.assertEqual({t.number: tuple(t.size) for t in img.tiles},
                         {1001: (1024, 1024), 1002: (2048, 2048), 1011: (1024, 1024)})
        self.assertFalse(img.is_float)

    def test_panel_draws(self):
        calls = []

        class Layout:
            def __getattr__(self, name):
                def f(*a, **k):
                    calls.append((name, a, k))
                    if name == "prop":
                        assert hasattr(a[0], a[1]), a[1]
                    if name == "operator":
                        assert a[0].split(".")[1] in dir(bpy.ops.uv), a[0]
                    if "icon" in k:
                        assert k["icon"] in icons, k["icon"]
                    return Layout()
                return f
        icons = bpy.types.UILayout.bl_rna.functions["prop"].parameters["icon"].enum_items.keys()

        class Panel:
            layout = Layout()
        au.ACONITE_PT_auto_udim.draw(Panel(), bpy.context)
        self.assertFalse(any(c[0] == "operator" for c in calls))
        a = make("a", [(0, 0, .2, .2), (.5, .5, .2, .2)])
        edit(a)
        mark(1001, 4096, (a, [0]))
        calls.clear()
        au.ACONITE_PT_auto_udim.draw(Panel(), bpy.context)
        text = " ".join(str(k.get("text", "")) for _, _, k in calls)
        for want in ("1001", "4K", "1 island", "Unmarked"):
            self.assertIn(want, text)


if __name__ == "__main__":
    r = unittest.main(argv=[sys.argv[0]], exit=False).result
    sys.exit(0 if r.wasSuccessful() else 1)
