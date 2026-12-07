import json
import uuid
import bpy
from bpy.props import BoolProperty, EnumProperty, FloatVectorProperty, IntProperty, StringProperty
from bpy.types import Menu, Operator
from bpy_extras.io_utils import ExportHelper, ImportHelper

from . import hud
from .properties import (
    COLOR_PRESETS,
    GLYPH_PRESETS,
    ensure_default_folder,
    export_folder_to_dict,
    get_active_folder,
    get_selected_pose_bone_names,
    import_folder_from_dict,
    select_pose_bones,
)

_modal_running = False
_modal_should_stop = False
_context_button_index = 0


def _color_enum_items(self, context):
    items = [(key, label, "") for key, label, _rgb in COLOR_PRESETS]
    items.append(("CUSTOM", "Custom", "Pick a custom color"))
    return items


def _color_from_preset(preset_key: str, custom_rgb: tuple[float, float, float]) -> tuple[float, float, float]:
    for key, _label, rgb in COLOR_PRESETS:
        if key == preset_key:
            return rgb
    return tuple(custom_rgb)


def _preset_from_color(rgb: tuple[float, float, float]) -> str:
    for key, _label, prgb in COLOR_PRESETS:
        if all(abs(a - b) < 0.02 for a, b in zip(rgb, prgb)):
            return key
    return "CUSTOM"


def _find_view3d_window_region(context: bpy.types.Context, mx: int, my: int):
    screen = context.screen
    if screen is None:
        return None
    for area in screen.areas:
        if area.type != "VIEW_3D":
            continue
        for region in area.regions:
            if region.type == "WINDOW":
                if region.x <= mx <= region.x + region.width and region.y <= my <= region.y + region.height:
                    return region
    return None


class ACMATION_OT_hud_modal(Operator):
    bl_idname = "acmation.hud_modal"
    bl_label = "Acmation HUD Event Router"
    bl_options = {"INTERNAL"}

    _dragging: bool = False
    _resizing: bool = False
    _pending_btn_idx: int = -1
    _btn_dragging: bool = False
    _btn_shift: bool = False
    _btn_target_idx: int = -1
    _drag_start_x: int = 0
    _drag_start_y: int = 0
    _orig_panel_x: int = 0
    _orig_panel_y: int = 0
    _orig_panel_width: int = 276

    def invoke(self, context, event):
        global _modal_running, _modal_should_stop
        if _modal_running:
            return {"CANCELLED"}
        _modal_running = True
        _modal_should_stop = False
        context.window_manager.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        global _modal_running, _modal_should_stop, _context_button_index

        if _modal_should_stop:
            _modal_running = False
            return {"CANCELLED"}

        if context.mode != "POSE" or not hasattr(context.scene, "acmation"):
            self._dragging = False
            self._resizing = False
            self._pending_btn_idx = -1
            self._btn_dragging = False
            hud.set_drag_state(None)
            return {"PASS_THROUGH"}

        settings = context.scene.acmation
        if not settings.is_visible:
            self._dragging = False
            self._resizing = False
            self._pending_btn_idx = -1
            self._btn_dragging = False
            hud.set_drag_state(None)
            return {"PASS_THROUGH"}

        if self._dragging:
            if event.type == "MOUSEMOVE":
                settings.panel_x = self._orig_panel_x + (event.mouse_x - self._drag_start_x)
                settings.panel_y = self._orig_panel_y + (event.mouse_y - self._drag_start_y)
                hud.tag_redraw_view3d()
                return {"RUNNING_MODAL"}
            if event.type == "LEFTMOUSE" and event.value == "RELEASE":
                self._dragging = False
                return {"RUNNING_MODAL"}
            return {"RUNNING_MODAL"}

        if self._resizing:
            if event.type == "MOUSEMOVE":
                scale = max(0.75, float(context.preferences.system.ui_scale))
                delta = int((event.mouse_x - self._drag_start_x) / scale)
                settings.panel_width = max(160, min(640, self._orig_panel_width + delta))
                hud.tag_redraw_view3d()
                return {"RUNNING_MODAL"}
            if event.type == "LEFTMOUSE" and event.value == "RELEASE":
                self._resizing = False
                return {"RUNNING_MODAL"}
            return {"RUNNING_MODAL"}

        if self._pending_btn_idx >= 0:
            region = _find_view3d_window_region(context, event.mouse_x, event.mouse_y)
            if event.type == "MOUSEMOVE":
                if not self._btn_dragging:
                    dist = abs(event.mouse_x - self._drag_start_x) + abs(event.mouse_y - self._drag_start_y)
                    if dist >= 6:
                        self._btn_dragging = True
                if self._btn_dragging and region is not None:
                    rx = event.mouse_x - region.x
                    ry = event.mouse_y - region.y
                    action, payload = hud.hit_test(region, rx, ry)
                    self._btn_target_idx = payload if (action == "button" and isinstance(payload, int)) else -1
                    hud.set_drag_state(self._pending_btn_idx, self._btn_target_idx if self._btn_target_idx >= 0 else None)
                    hud.tag_redraw_view3d()
                return {"RUNNING_MODAL"}
            if event.type == "LEFTMOUSE" and event.value == "RELEASE":
                src = self._pending_btn_idx
                dst = self._btn_target_idx
                was_dragging = self._btn_dragging
                shift = self._btn_shift
                self._pending_btn_idx = -1
                self._btn_dragging = False
                self._btn_target_idx = -1
                hud.set_drag_state(None)
                if was_dragging:
                    if dst >= 0 and dst != src:
                        bpy.ops.acmation.swap_sets(index_a=src, index_b=dst)
                    else:
                        hud.tag_redraw_view3d()
                else:
                    bpy.ops.acmation.select_set(button_index=src, extend=shift)
                return {"RUNNING_MODAL"}
            return {"RUNNING_MODAL"}

        region = _find_view3d_window_region(context, event.mouse_x, event.mouse_y)
        if region is None:
            return {"PASS_THROUGH"}

        rx = event.mouse_x - region.x
        ry = event.mouse_y - region.y

        if event.type == "MOUSEMOVE":
            if hud.set_hover(region, rx, ry):
                region.tag_redraw()
            return {"PASS_THROUGH"}

        if event.type == "LEFTMOUSE" and event.value == "PRESS":
            action, payload = hud.hit_test(region, rx, ry)
            if action is None:
                return {"PASS_THROUGH"}

            if action == "drag_header":
                self._dragging = True
                self._drag_start_x = event.mouse_x
                self._drag_start_y = event.mouse_y
                self._orig_panel_x = settings.panel_x
                self._orig_panel_y = settings.panel_y
                return {"RUNNING_MODAL"}

            if action == "resize_handle":
                self._resizing = True
                self._drag_start_x = event.mouse_x
                self._orig_panel_width = settings.panel_width
                return {"RUNNING_MODAL"}

            if action == "toggle_collapse":
                settings.is_collapsed = not settings.is_collapsed
                hud.tag_redraw_view3d()
                return {"RUNNING_MODAL"}

            if action == "folder_menu":
                bpy.ops.wm.call_menu(name="ACMATION_MT_folder_menu")
                return {"RUNNING_MODAL"}

            if action == "save_set":
                bpy.ops.acmation.save_set("INVOKE_DEFAULT")
                return {"RUNNING_MODAL"}

            if action == "clear_selection":
                bpy.ops.acmation.clear_selection()
                return {"RUNNING_MODAL"}

            if action == "button" and isinstance(payload, int):
                self._pending_btn_idx = payload
                self._btn_dragging = False
                self._btn_target_idx = -1
                self._btn_shift = event.shift
                self._drag_start_x = event.mouse_x
                self._drag_start_y = event.mouse_y
                return {"RUNNING_MODAL"}

            if action == "panel_bg":
                return {"RUNNING_MODAL"}

        if event.type == "RIGHTMOUSE" and event.value == "PRESS":
            action, payload = hud.hit_test(region, rx, ry)
            if action == "button" and isinstance(payload, int):
                _context_button_index = payload
                bpy.ops.wm.call_menu(name="ACMATION_MT_button_context")
                return {"RUNNING_MODAL"}
            if action is not None:
                return {"RUNNING_MODAL"}

        return {"PASS_THROUGH"}


class ACMATION_OT_save_set(Operator):
    bl_idname = "acmation.save_set"
    bl_label = "Save Selection Set"
    bl_description = "Save currently selected pose bones as a button in the active folder"
    bl_options = {"UNDO"}

    set_name: StringProperty(name="Name", default="Set")
    color_preset: EnumProperty(name="Accent", items=_color_enum_items)
    custom_color: FloatVectorProperty(
        name="Custom Color",
        subtype="COLOR",
        size=3,
        min=0.0,
        max=1.0,
        default=(0.024, 0.714, 0.831),
    )
    glyph: EnumProperty(name="Glyph", items=GLYPH_PRESETS)

    def invoke(self, context, event):
        bones = get_selected_pose_bone_names(context)
        if not bones:
            self.report({"WARNING"}, "Select at least one pose bone first")
            return {"CANCELLED"}
        folder = get_active_folder(context.scene)
        self.set_name = bones[0] if len(bones) == 1 else f"Set_{len(folder.buttons) + 1:02d}"
        return context.window_manager.invoke_props_dialog(self, width=280)

    def draw(self, context):
        layout = self.layout
        bones = get_selected_pose_bone_names(context)
        layout.label(text=f"Controllers: {len(bones)} selected")
        layout.prop(self, "set_name")
        layout.prop(self, "color_preset")
        if self.color_preset == "CUSTOM":
            layout.prop(self, "custom_color", text="")
        layout.prop(self, "glyph")

    def execute(self, context):
        bones = get_selected_pose_bone_names(context)
        if not bones:
            self.report({"WARNING"}, "No pose bones selected")
            return {"CANCELLED"}

        folder = get_active_folder(context.scene)
        item = folder.buttons.add()
        item.uid = uuid.uuid4().hex[:8]
        item.name = self.set_name.strip() or "Set"
        item.color = _color_from_preset(self.color_preset, self.custom_color)
        item.glyph = self.glyph
        item.set_bones(bones)
        hud.tag_redraw_view3d()
        return {"FINISHED"}


class ACMATION_OT_edit_set(Operator):
    bl_idname = "acmation.edit_set"
    bl_label = "Edit Selection Set"
    bl_options = {"UNDO"}

    button_index: IntProperty(default=0, options={"HIDDEN", "SKIP_SAVE"})
    set_name: StringProperty(name="Name", default="Set")
    color_preset: EnumProperty(name="Accent", items=_color_enum_items)
    custom_color: FloatVectorProperty(
        name="Custom Color",
        subtype="COLOR",
        size=3,
        min=0.0,
        max=1.0,
        default=(0.024, 0.714, 0.831),
    )
    glyph: EnumProperty(name="Glyph", items=GLYPH_PRESETS)

    def invoke(self, context, event):
        folder = get_active_folder(context.scene)
        if not (0 <= self.button_index < len(folder.buttons)):
            return {"CANCELLED"}
        btn = folder.buttons[self.button_index]
        self.set_name = btn.name
        self.custom_color = tuple(btn.color)
        self.color_preset = _preset_from_color(tuple(btn.color))
        valid_glyphs = {g[0] for g in GLYPH_PRESETS}
        self.glyph = btn.glyph if btn.glyph in valid_glyphs else "◇"
        return context.window_manager.invoke_props_dialog(self, width=280)

    def draw(self, context):
        layout = self.layout
        layout.prop(self, "set_name")
        layout.prop(self, "color_preset")
        if self.color_preset == "CUSTOM":
            layout.prop(self, "custom_color", text="")
        layout.prop(self, "glyph")

    def execute(self, context):
        folder = get_active_folder(context.scene)
        if not (0 <= self.button_index < len(folder.buttons)):
            return {"CANCELLED"}
        btn = folder.buttons[self.button_index]
        btn.name = self.set_name.strip() or "Set"
        btn.color = _color_from_preset(self.color_preset, self.custom_color)
        btn.glyph = self.glyph
        hud.tag_redraw_view3d()
        return {"FINISHED"}


class ACMATION_OT_select_set(Operator):
    bl_idname = "acmation.select_set"
    bl_label = "Select Set"
    bl_options = {"UNDO"}

    button_index: IntProperty(default=0, options={"HIDDEN", "SKIP_SAVE"})
    extend: BoolProperty(default=False, options={"HIDDEN", "SKIP_SAVE"})

    def execute(self, context):
        folder = get_active_folder(context.scene)
        if not (0 <= self.button_index < len(folder.buttons)):
            return {"CANCELLED"}
        btn = folder.buttons[self.button_index]
        bones = btn.get_bones()
        matched = select_pose_bones(context, bones, extend=self.extend)
        if matched == 0 and bones:
            self.report({"WARNING"}, f"No matching bones found on active rig for '{btn.name}'")
        hud.tag_redraw_view3d()
        return {"FINISHED"}


class ACMATION_OT_clear_selection(Operator):
    bl_idname = "acmation.clear_selection"
    bl_label = "Clear Pose Selection"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        select_pose_bones(context, [], extend=False)
        hud.tag_redraw_view3d()
        return {"FINISHED"}


class ACMATION_OT_update_set_bones(Operator):
    bl_idname = "acmation.update_set_bones"
    bl_label = "Update Bones"
    bl_options = {"UNDO"}

    button_index: IntProperty(default=0, options={"HIDDEN", "SKIP_SAVE"})

    def execute(self, context):
        bones = get_selected_pose_bone_names(context)
        if not bones:
            self.report({"WARNING"}, "Select at least one pose bone first")
            return {"CANCELLED"}
        folder = get_active_folder(context.scene)
        if not (0 <= self.button_index < len(folder.buttons)):
            return {"CANCELLED"}
        folder.buttons[self.button_index].set_bones(bones)
        hud.tag_redraw_view3d()
        return {"FINISHED"}


class ACMATION_OT_delete_set(Operator):
    bl_idname = "acmation.delete_set"
    bl_label = "Delete Set"
    bl_options = {"UNDO"}

    button_index: IntProperty(default=0, options={"HIDDEN", "SKIP_SAVE"})

    def execute(self, context):
        folder = get_active_folder(context.scene)
        if 0 <= self.button_index < len(folder.buttons):
            folder.buttons.remove(self.button_index)
            hud.tag_redraw_view3d()
            return {"FINISHED"}
        return {"CANCELLED"}


class ACMATION_OT_move_set(Operator):
    bl_idname = "acmation.move_set"
    bl_label = "Move Set"
    bl_options = {"UNDO"}

    button_index: IntProperty(default=0, options={"HIDDEN", "SKIP_SAVE"})
    direction: EnumProperty(
        items=[("UP", "Move Up", ""), ("DOWN", "Move Down", "")],
        default="UP",
        options={"HIDDEN", "SKIP_SAVE"},
    )

    def execute(self, context):
        folder = get_active_folder(context.scene)
        idx = self.button_index
        target = idx - 1 if self.direction == "UP" else idx + 1
        if 0 <= idx < len(folder.buttons) and 0 <= target < len(folder.buttons):
            folder.buttons.move(idx, target)
            hud.tag_redraw_view3d()
            return {"FINISHED"}
        return {"CANCELLED"}


class ACMATION_OT_swap_sets(Operator):
    bl_idname = "acmation.swap_sets"
    bl_label = "Swap Sets"
    bl_options = {"UNDO"}

    index_a: IntProperty(default=0, options={"HIDDEN", "SKIP_SAVE"})
    index_b: IntProperty(default=0, options={"HIDDEN", "SKIP_SAVE"})

    def execute(self, context):
        folder = get_active_folder(context.scene)
        n = len(folder.buttons)
        a, b = self.index_a, self.index_b
        if 0 <= a < n and 0 <= b < n and a != b:
            folder.buttons.move(a, b)
            shifted_b = b - 1 if a < b else b + 1
            if shifted_b != a:
                folder.buttons.move(shifted_b, a)
            hud.tag_redraw_view3d()
            return {"FINISHED"}
        return {"CANCELLED"}


class ACMATION_OT_folder_select(Operator):
    bl_idname = "acmation.folder_select"
    bl_label = "Select Folder"
    bl_options = {"UNDO"}

    folder_index: IntProperty(default=0, options={"HIDDEN", "SKIP_SAVE"})

    def execute(self, context):
        settings = context.scene.acmation
        if 0 <= self.folder_index < len(settings.folders):
            settings.active_folder_index = self.folder_index
            hud.tag_redraw_view3d()
            return {"FINISHED"}
        return {"CANCELLED"}


class ACMATION_OT_folder_new(Operator):
    bl_idname = "acmation.folder_new"
    bl_label = "New Folder"
    bl_options = {"UNDO"}

    folder_name: StringProperty(name="Folder Name", default="Character")

    def invoke(self, context, event):
        settings = context.scene.acmation
        self.folder_name = f"Character_{len(settings.folders) + 1:02d}"
        return context.window_manager.invoke_props_dialog(self, width=240)

    def draw(self, context):
        self.layout.prop(self, "folder_name")

    def execute(self, context):
        settings = context.scene.acmation
        folder = settings.folders.add()
        folder.uid = uuid.uuid4().hex[:8]
        folder.name = self.folder_name.strip() or f"Character_{len(settings.folders):02d}"
        settings.active_folder_index = len(settings.folders) - 1
        hud.tag_redraw_view3d()
        return {"FINISHED"}


class ACMATION_OT_folder_rename(Operator):
    bl_idname = "acmation.folder_rename"
    bl_label = "Rename Folder"
    bl_options = {"UNDO"}

    folder_name: StringProperty(name="Folder Name", default="")

    def invoke(self, context, event):
        folder = get_active_folder(context.scene)
        self.folder_name = folder.name
        return context.window_manager.invoke_props_dialog(self, width=240)

    def draw(self, context):
        self.layout.prop(self, "folder_name")

    def execute(self, context):
        folder = get_active_folder(context.scene)
        if self.folder_name.strip():
            folder.name = self.folder_name.strip()
        hud.tag_redraw_view3d()
        return {"FINISHED"}


class ACMATION_OT_folder_delete(Operator):
    bl_idname = "acmation.folder_delete"
    bl_label = "Delete Folder"
    bl_options = {"UNDO"}

    def execute(self, context):
        settings = context.scene.acmation
        if len(settings.folders) <= 1:
            self.report({"WARNING"}, "At least one folder must remain")
            return {"CANCELLED"}
        idx = settings.active_folder_index
        settings.folders.remove(idx)
        settings.active_folder_index = max(0, min(idx, len(settings.folders) - 1))
        ensure_default_folder(context.scene)
        hud.tag_redraw_view3d()
        return {"FINISHED"}


class ACMATION_OT_folder_link_rig(Operator):
    bl_idname = "acmation.folder_link_rig"
    bl_label = "Link / Unlink Active Rig"
    bl_options = {"UNDO"}

    def execute(self, context):
        folder = get_active_folder(context.scene)
        obj = context.active_object
        if obj is None or obj.type != "ARMATURE":
            folder.target_armature = ""
            self.report({"INFO"}, "Unlinked folder from rig")
            return {"FINISHED"}
        if folder.target_armature == obj.name:
            folder.target_armature = ""
            self.report({"INFO"}, f"Unlinked '{folder.name}' from '{obj.name}'")
        else:
            folder.target_armature = obj.name
            self.report({"INFO"}, f"Linked '{folder.name}' to '{obj.name}'")
        hud.tag_redraw_view3d()
        return {"FINISHED"}


class ACMATION_OT_toggle_auto_switch(Operator):
    bl_idname = "acmation.toggle_auto_switch"
    bl_label = "Auto-Switch by Rig"

    def execute(self, context):
        settings = context.scene.acmation
        settings.auto_switch_folder = not settings.auto_switch_folder
        return {"FINISHED"}


class ACMATION_OT_export_folder(Operator, ExportHelper):
    bl_idname = "acmation.export_folder"
    bl_label = "Export Folder Preset"
    filename_ext = ".json"
    filter_glob: StringProperty(default="*.json", options={"HIDDEN"})

    def invoke(self, context, event):
        folder = get_active_folder(context.scene)
        self.filepath = f"{folder.name}.json"
        return super().invoke(context, event)

    def execute(self, context):
        folder = get_active_folder(context.scene)
        data = export_folder_to_dict(folder)
        with open(self.filepath, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        self.report({"INFO"}, f"Exported '{folder.name}' to {self.filepath}")
        return {"FINISHED"}


class ACMATION_OT_import_folder(Operator, ImportHelper):
    bl_idname = "acmation.import_folder"
    bl_label = "Import Folder Preset"
    filename_ext = ".json"
    filter_glob: StringProperty(default="*.json", options={"HIDDEN"})

    def execute(self, context):
        try:
            with open(self.filepath, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict) or "buttons" not in data:
                self.report({"ERROR"}, "Invalid Acmation preset JSON")
                return {"CANCELLED"}
            folder = import_folder_from_dict(context.scene, data)
            hud.tag_redraw_view3d()
            self.report({"INFO"}, f"Imported preset '{folder.name}'")
            return {"FINISHED"}
        except Exception as exc:
            self.report({"ERROR"}, f"Failed to import: {exc}")
            return {"CANCELLED"}


class ACMATION_OT_toggle_hud(Operator):
    bl_idname = "acmation.toggle_hud"
    bl_label = "Toggle Acmation HUD"
    bl_description = "Show or hide the Acmation floating Pose Mode picker"

    def execute(self, context):
        settings = context.scene.acmation
        settings.is_visible = not settings.is_visible
        ensure_modal_running()
        hud.tag_redraw_view3d()
        return {"FINISHED"}


class ACMATION_MT_button_context(Menu):
    bl_label = "Acmation Set"
    bl_idname = "ACMATION_MT_button_context"

    def draw(self, context):
        layout = self.layout
        layout.operator_context = "INVOKE_DEFAULT"
        idx = _context_button_index

        op = layout.operator("acmation.select_set", text="Select", icon="RESTRICT_SELECT_OFF")
        op.button_index = idx
        op.extend = False

        op_add = layout.operator("acmation.select_set", text="Add to Selection", icon="ADD")
        op_add.button_index = idx
        op_add.extend = True

        layout.separator()

        op_upd = layout.operator("acmation.update_set_bones", text="Update Bones", icon="FILE_REFRESH")
        op_upd.button_index = idx

        op_edit = layout.operator("acmation.edit_set", text="Edit", icon="GREASEPENCIL")
        op_edit.button_index = idx

        layout.separator()

        op_up = layout.operator("acmation.move_set", text="Move Up", icon="TRIA_UP")
        op_up.button_index = idx
        op_up.direction = "UP"

        op_dn = layout.operator("acmation.move_set", text="Move Down", icon="TRIA_DOWN")
        op_dn.button_index = idx
        op_dn.direction = "DOWN"

        layout.separator()

        op_del = layout.operator("acmation.delete_set", text="Delete", icon="TRASH")
        op_del.button_index = idx


class ACMATION_MT_folder_menu(Menu):
    bl_label = "Character Presets"
    bl_idname = "ACMATION_MT_folder_menu"

    def draw(self, context):
        layout = self.layout
        layout.operator_context = "INVOKE_DEFAULT"
        settings = context.scene.acmation
        active_folder = ensure_default_folder(context.scene)

        for idx, folder in enumerate(settings.folders):
            icon = "CHECKMARK" if idx == settings.active_folder_index else "FILE_FOLDER"
            label = f"{folder.name} ({folder.target_armature})" if folder.target_armature else folder.name
            op = layout.operator("acmation.folder_select", text=label, icon=icon)
            op.folder_index = idx

        layout.separator()
        active_obj = context.active_object
        if active_obj and active_obj.type == "ARMATURE":
            is_linked = active_folder.target_armature == active_obj.name
            link_text = f"Unlink '{active_obj.name}'" if is_linked else f"Link to '{active_obj.name}'"
            layout.operator("acmation.folder_link_rig", text=link_text, icon="ARMATURE_DATA")
        auto_icon = "CHECKBOX_HLT" if settings.auto_switch_folder else "CHECKBOX_DEHLT"
        layout.operator("acmation.toggle_auto_switch", text="Auto-Switch by Rig", icon=auto_icon)

        layout.separator()
        layout.operator("acmation.folder_new", text="New Folder", icon="FOLDER_REDIRECT")
        layout.operator("acmation.folder_rename", text="Rename Current", icon="GREASEPENCIL")
        layout.operator("acmation.folder_delete", text="Delete Current", icon="TRASH")

        layout.separator()
        layout.operator("acmation.export_folder", text="Export Preset JSON", icon="EXPORT")
        layout.operator("acmation.import_folder", text="Import Preset JSON", icon="IMPORT")


def _draw_pose_menu_item(self, context):
    if context.mode == "POSE" and hasattr(context.scene, "acmation"):
        self.layout.separator()
        icon = "HIDE_OFF" if context.scene.acmation.is_visible else "HIDE_ON"
        self.layout.operator("acmation.toggle_hud", text="Acmation Picker", icon=icon)


def _start_modal_timer():
    if _modal_running or _modal_should_stop:
        return None
    wm = bpy.context.window_manager
    if wm and wm.windows:
        try:
            bpy.ops.acmation.hud_modal("INVOKE_DEFAULT")
        except Exception:
            return 0.5
    return None


def ensure_modal_running() -> None:
    if not _modal_running and not _modal_should_stop:
        bpy.app.timers.register(_start_modal_timer, first_interval=0.1)


CLASSES = (
    ACMATION_OT_hud_modal,
    ACMATION_OT_save_set,
    ACMATION_OT_edit_set,
    ACMATION_OT_select_set,
    ACMATION_OT_clear_selection,
    ACMATION_OT_update_set_bones,
    ACMATION_OT_move_set,
    ACMATION_OT_swap_sets,
    ACMATION_OT_delete_set,
    ACMATION_OT_folder_select,
    ACMATION_OT_folder_new,
    ACMATION_OT_folder_rename,
    ACMATION_OT_folder_delete,
    ACMATION_OT_folder_link_rig,
    ACMATION_OT_toggle_auto_switch,
    ACMATION_OT_export_folder,
    ACMATION_OT_import_folder,
    ACMATION_OT_toggle_hud,
    ACMATION_MT_button_context,
    ACMATION_MT_folder_menu,
)


def register() -> None:
    global _modal_should_stop
    _modal_should_stop = False
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.VIEW3D_MT_pose.append(_draw_pose_menu_item)
    ensure_modal_running()


def unregister() -> None:
    global _modal_should_stop
    _modal_should_stop = True
    bpy.types.VIEW3D_MT_pose.remove(_draw_pose_menu_item)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
