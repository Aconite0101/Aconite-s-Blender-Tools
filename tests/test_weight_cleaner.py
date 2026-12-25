"""Run with Blender:  blender -b --factory-startup --python-exit-code 1 --python tests/test_weight_cleaner.py
Add `-- legacy` to test aconite_cleaner.py instead of the extension.
"""
import importlib.util
import os
import sys
import unittest

import bpy
import bmesh  # must come after bpy

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PKG = "aconite_blender_tools"
LEGACY = "legacy" in sys.argv
_spec = importlib.util.spec_from_file_location(
    PKG, os.path.join(ROOT, "aconite_cleaner.py" if LEGACY else "__init__.py"),
    submodule_search_locations=None if LEGACY else [ROOT])
addon = importlib.util.module_from_spec(_spec)
sys.modules[PKG] = addon
_spec.loader.exec_module(addon)

GROUPS = {"FrontHair.1": 0.4, "FrontHair.2": 0.2, "BackHair": 0.1, "Head": 0.1, "Neck": 0.2, "Mask": 0.7}


def weights(obj, vert):
    return {obj.vertex_groups[g.group].name: round(g.weight, 4) for g in obj.data.vertices[vert].groups}


class WeightCleaner(unittest.TestCase):
    def setUp(self):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        if not hasattr(bpy.types.Scene, "aconite_cleaner"):
            addon.register()
        self.props = bpy.context.scene.aconite_cleaner
        self.props.weight_search = "fronthair"
        self.props.weight_normalize = True
        bpy.ops.object.armature_add()
        self.arm = bpy.context.object
        bpy.ops.object.mode_set(mode='EDIT')
        for name in GROUPS:
            if name != "Mask":
                self.arm.data.edit_bones.new(name).tail = (0, 0, 1)
        bpy.ops.object.mode_set(mode='OBJECT')
        self.a = self.make("A")
        self.b = self.make("B")
        self.select(self.a, self.b)

    def make(self, name):
        me = bpy.data.meshes.new(name)
        me.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
        obj = bpy.data.objects.new(name, me)
        bpy.context.collection.objects.link(obj)
        for group, weight in GROUPS.items():
            obj.vertex_groups.new(name=group).add([0, 1, 2], weight, 'REPLACE')
        obj.modifiers.new("Armature", 'ARMATURE').object = self.arm
        return obj

    def select(self, *objs):
        bpy.context.view_layer.update()  # new objects cannot be selected before this
        for obj in bpy.context.view_layer.objects:
            obj.select_set(obj in objs)
        bpy.context.view_layer.objects.active = objs[0]

    def run_op(self):
        try:
            return bpy.ops.object.aconite_clean_weights_by_name()
        except RuntimeError as ex:  # raised only for ERROR reports
            self.fail(str(ex))

    def test_object_mode_all_meshes_normalized(self):
        self.assertEqual(self.run_op(), {'FINISHED'})
        for obj in (self.a, self.b):
            for v in range(3):
                self.assertEqual(weights(obj, v), {"BackHair": .25, "Head": .25, "Neck": .5, "Mask": .7})
            self.assertEqual(len(obj.vertex_groups), len(GROUPS))

    def test_unselected_mesh_untouched(self):
        self.select(self.a)
        self.run_op()
        self.assertEqual(weights(self.b, 0), GROUPS)

    def test_edit_mode_selected_vertices_on_both_meshes(self):
        bpy.context.tool_settings.mesh_select_mode = (True, False, False)
        bpy.ops.object.mode_set(mode='EDIT')
        bpy.ops.mesh.select_all(action='DESELECT')
        for obj in (self.a, self.b):
            bm = bmesh.from_edit_mesh(obj.data)
            bm.verts.ensure_lookup_table()
            bm.verts[0].select_set(True)
            bmesh.update_edit_mesh(obj.data)
        self.assertEqual(len(bpy.context.objects_in_mode), 2)
        self.assertEqual(self.run_op(), {'FINISHED'})
        self.assertEqual(bpy.context.mode, 'EDIT_MESH')
        self.assertEqual(len(bpy.context.objects_in_mode), 2)
        bpy.ops.object.mode_set(mode='OBJECT')
        for obj in (self.a, self.b):
            self.assertNotIn("FrontHair.1", weights(obj, 0))
            self.assertEqual(weights(obj, 1), GROUPS)

    def test_weight_paint_mode(self):
        self.select(self.a)
        bpy.ops.object.mode_set(mode='WEIGHT_PAINT')
        self.assertEqual(self.run_op(), {'FINISHED'})
        self.assertNotIn("FrontHair.1", weights(self.a, 0))

    def test_locked_groups(self):
        self.a.vertex_groups["FrontHair.2"].lock_weight = True
        self.a.vertex_groups["Neck"].lock_weight = True
        self.run_op()
        self.assertEqual(weights(self.a, 0), {
            "FrontHair.2": .2, "BackHair": .3, "Head": .3, "Neck": .2, "Mask": .7})

    def test_multiple_terms_without_normalize(self):
        self.props.weight_search = " FRONThair.1, backhair ,"
        self.props.weight_normalize = False
        self.run_op()
        self.assertEqual(weights(self.a, 0), {"FrontHair.2": .2, "Head": .1, "Neck": .2, "Mask": .7})

    def test_panel_draws(self):
        class Layout:
            """Accept every layout call and record the text shown."""
            def __init__(self):
                self.texts = []
            def box(self, **kw): return self
            row = column = box
            def separator(self, **kw): pass
            def label(self, text="", **kw): self.texts.append(text)
            def prop(self, owner, name, **kw): getattr(owner, name)
            def operator(self, idname, text="", **kw): self.texts.append(text)

        class Panel:
            layout = Layout()
            draw_by_name = addon.ACONITE_PT_finger_weights.draw_by_name

        self.a.vertex_groups["Neck"].lock_weight = True
        self.b.vertex_groups["Neck"].lock_weight = True
        self.props.weight_search = "hair,neck"
        addon.ACONITE_PT_finger_weights.draw(Panel(), bpy.context)
        for text in ("Matched 3 group(s)", "BackHair", "Skipping 1 locked group(s)", "Remove from 2 Mesh(es)"):
            self.assertIn(text, Panel.layout.texts)

    def test_undo_in_one_step(self):
        bpy.context.preferences.edit.use_global_undo = True
        for mode in ('OBJECT', 'EDIT'):
            with self.subTest(mode=mode):
                bpy.ops.object.mode_set(mode=mode)
                bpy.ops.ed.undo_push(message="before")
                self.assertEqual(bpy.ops.object.aconite_clean_weights_by_name('EXEC_DEFAULT', True), {'FINISHED'})
                bpy.ops.ed.undo()
                bpy.ops.object.mode_set(mode='OBJECT')
                for name in "AB":
                    self.assertEqual(weights(bpy.data.objects[name], 0), GROUPS)

    def test_empty_and_unmatched_search(self):
        for search in ("", " , ", "nothing"):
            self.props.weight_search = search
            self.assertEqual(self.run_op(), {'CANCELLED'})
        self.assertEqual(weights(self.a, 0), GROUPS)

    def test_shared_mesh_cleaned_once(self):
        self.b.data = self.a.data
        self.assertEqual(len(addon.get_weight_clean_meshes(bpy.context)), 1)

    def test_no_weight_left(self):
        self.props.weight_search = "hair,head,neck"
        self.assertEqual(addon.clean_weights_by_name(self.a, self.props.weight_search, False, True), (3, 3))
        self.assertEqual(weights(self.a, 0), {"Mask": .7})

    def test_no_armature_is_not_normalized(self):
        self.a.modifiers.clear()
        self.select(self.a)
        self.run_op()
        self.assertEqual(weights(self.a, 0), {"BackHair": .1, "Head": .1, "Neck": .2, "Mask": .7})


if __name__ == "__main__":
    unittest.main(argv=["test"], verbosity=2)
