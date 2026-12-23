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
    area_key,
    autosave_folder,
    button_group_index,
    buttons_in_group,
    ensure_default_folder,
    group_bones,
    group_index_by_uid,
    export_folder_to_dict,
    get_active_folder,
    get_selected_pose_bone_names,
    import_folder_from_dict,
    key_in,
    remove_folder_from_library,
    restore_for_rig,
    region_area_key,
    select_pose_bones,
    set_key,
)

_modal_windows: set[int] = set()  # windows that already have a HUD event router
_modal_should_stop = False
_modal_generation = 0  # bumped on file load so stale modal instances retire
_context_button_index = 0
_context_group_index = 0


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


def _find_hud_area_region(context: bpy.types.Context, mx: int, my: int):
    """(area, region) under the mouse where the HUD is currently drawn, else (None, None)."""
    screen = context.screen
    if screen is None:
        return None, None
    for area in screen.areas:
        if area.type not in {"VIEW_3D", "TEXT_EDITOR"}:
            continue
        for region in area.regions:
            if region.type != "WINDOW" or region.as_pointer() not in hud._panel_bounds:
                continue
            if region.x <= mx <= region.x + region.width and region.y <= my <= region.y + region.height:
                return area, region
    return None, None


def _find_view3d_window_region(context: bpy.types.Context, mx: int, my: int):
    return _find_hud_area_region(context, mx, my)[1]


class ACMATION_OT_hud_modal(Operator):
    bl_idname = "acmation.hud_modal"
    bl_label = "Acmation HUD Event Router"
    bl_description = "Routes mouse clicks to the Acmation picker"
    bl_options = {"INTERNAL"}

    _generation: int = -1
    _dragging: bool = False
    _resizing: bool = False
    _pending_kind: str = ""        # "button" or "group" while mouse is held on one
    _pending_btn_idx: int = -1      # index of that button / group
    _btn_dragging: bool = False
    _btn_shift: bool = False
    _drop_target: tuple | None = None  # ("button", idx) / ("group", idx)
    _drag_start_x: int = 0
    _drag_start_y: int = 0
    _orig_panel_x: int = 0
    _orig_panel_y: int = 0
    _orig_panel_width: int = 276
    _on_release: tuple | None = None  # menu/dialog opened on mouse RELEASE (not press)

    def _run_release(self, kind: str, payload) -> None:
        global _context_button_index, _context_group_index
        if kind == "folder_menu":
            bpy.ops.wm.call_menu(name="ACMATION_MT_folder_menu")
        elif kind == "save_set":
            bpy.ops.acmation.save_set("INVOKE_DEFAULT")
        elif kind == "new_group":
            bpy.ops.acmation.group_new("INVOKE_DEFAULT")
        elif kind == "button_menu":
            _context_button_index = payload
            bpy.ops.wm.call_menu(name="ACMATION_MT_button_context")
        elif kind == "group_menu":
            _context_group_index = payload
            bpy.ops.wm.call_menu(name="ACMATION_MT_group_context")

    _window_ptr: int = 0

    def invoke(self, context, event):
        global _modal_should_stop
        if context.window is None:
            return {"CANCELLED"}
        wptr = context.window.as_pointer()
        if wptr in _modal_windows:
            return {"CANCELLED"}
        self._generation = _modal_generation
        self._window_ptr = wptr
        _modal_windows.add(wptr)
        _modal_should_stop = False
        context.window_manager.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def _clear_pending(self) -> None:
        self._pending_kind = ""
        self._pending_btn_idx = -1
        self._btn_dragging = False
        self._drop_target = None
        hud.set_drag_state(None)

    def modal(self, context, event):
        global _context_button_index, _context_group_index

        if self._generation != _modal_generation:
            return {"CANCELLED"}  # stale instance from a previous file
        if _modal_should_stop:
            _modal_windows.discard(self._window_ptr)
            return {"CANCELLED"}

        if context.mode != "POSE" or not hasattr(context.scene, "acmation"):
            self._dragging = False
            self._resizing = False
            self._pending_btn_idx = -1
            self._pending_kind = ""
            self._btn_dragging = False
            hud.set_drag_state(None)
            return {"PASS_THROUGH"}

        settings = context.scene.acmation
        obj = context.active_object
        if obj is not None and obj.type == "ARMATURE":
            if restore_for_rig(context.scene, obj.name):
                hud.tag_redraw_view3d()
        if not settings.is_visible:
            self._dragging = False
            self._resizing = False
            self._pending_btn_idx = -1
            self._pending_kind = ""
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

        if self._on_release is not None:
            # Menus open on release, so the release can't land on a menu item (e.g. Delete)
            if event.type in {"LEFTMOUSE", "RIGHTMOUSE"} and event.value == "RELEASE":
                kind, payload = self._on_release
                self._on_release = None
                self._run_release(kind, payload)
                return {"RUNNING_MODAL"}
            if event.type == "ESC":
                self._on_release = None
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
            swap_mode = event.ctrl  # Ctrl held = swap, otherwise re-order
            kind = self._pending_kind
            src = self._pending_btn_idx

            # Esc / right-click cancels a drag
            if event.type in {"ESC", "RIGHTMOUSE"} and event.value == "PRESS":
                self._clear_pending()
                hud.tag_redraw_view3d()
                return {"RUNNING_MODAL"}

            if event.type in {"MOUSEMOVE", "LEFT_CTRL", "RIGHT_CTRL"}:
                if not self._btn_dragging:
                    dist = abs(event.mouse_x - self._drag_start_x) + abs(event.mouse_y - self._drag_start_y)
                    if dist >= 6:
                        self._btn_dragging = True
                if self._btn_dragging:
                    self._drop_target = None
                    cursor = None
                    if region is not None:
                        rx = event.mouse_x - region.x
                        ry = event.mouse_y - region.y
                        cursor = (region.as_pointer(), rx, ry)
                        action, payload = hud.hit_test(region, rx, ry)
                        if isinstance(payload, int):
                            if kind == "button" and action == "button":
                                self._drop_target = ("button", payload)
                            elif action in {"group_header", "group_toggle"}:
                                self._drop_target = ("group", payload)
                    hud.set_drag_state(kind, src, self._drop_target, swap=swap_mode, cursor=cursor)
                    hud.tag_redraw_view3d()
                return {"RUNNING_MODAL"}

            if event.type == "LEFTMOUSE" and event.value == "RELEASE":
                target = self._drop_target
                was_dragging = self._btn_dragging
                shift = self._btn_shift
                self._clear_pending()
                if was_dragging:
                    if target is not None:
                        t_kind, dst = target
                        if kind == "button" and t_kind == "button" and dst != src:
                            if swap_mode:
                                bpy.ops.acmation.swap_sets(index_a=src, index_b=dst)
                            else:
                                bpy.ops.acmation.reorder_set(from_index=src, to_index=dst)
                        elif kind == "button" and t_kind == "group":
                            folder = get_active_folder(context.scene)
                            if 0 <= dst < len(folder.groups):
                                bpy.ops.acmation.set_button_group(button_index=src, group_uid=folder.groups[dst].uid)
                        elif kind == "group" and t_kind == "group" and dst != src:
                            if swap_mode:
                                bpy.ops.acmation.swap_groups(index_a=src, index_b=dst)
                            else:
                                bpy.ops.acmation.reorder_group(from_index=src, to_index=dst)
                    hud.tag_redraw_view3d()
                elif kind == "button":
                    bpy.ops.acmation.select_set(button_index=src, extend=shift)
                else:
                    bpy.ops.acmation.group_select(group_index=src, extend=shift)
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
                area, _r = _find_hud_area_region(context, event.mouse_x, event.mouse_y)
                if area is not None and area.type == "TEXT_EDITOR":
                    settings.picker_collapsed = not settings.picker_collapsed
                else:
                    settings.is_collapsed = not settings.is_collapsed
                hud.tag_redraw_view3d()
                return {"RUNNING_MODAL"}

            if action in {"folder_menu", "save_set", "new_group"}:
                self._on_release = (action, None)
                return {"RUNNING_MODAL"}

            if action == "clear_selection":
                bpy.ops.acmation.clear_selection()
                return {"RUNNING_MODAL"}

            if action == "hide_view":
                key = region_area_key(region)
                if key:
                    set_key(settings, "hidden_views", key, True)
                    self.report({"INFO"}, "Acmation hidden in this view (Pose menu > Acmation Picker to show)")
                    hud.tag_redraw_view3d()
                return {"RUNNING_MODAL"}

            if action == "group_toggle" and isinstance(payload, int):
                bpy.ops.acmation.group_toggle(group_index=payload)
                return {"RUNNING_MODAL"}

            if action in {"button", "group_header"} and isinstance(payload, int):
                self._pending_kind = "button" if action == "button" else "group"
                self._pending_btn_idx = payload
                self._btn_dragging = False
                self._drop_target = None
                self._btn_shift = event.shift
                self._drag_start_x = event.mouse_x
                self._drag_start_y = event.mouse_y
                return {"RUNNING_MODAL"}

            if action == "panel_bg":
                return {"RUNNING_MODAL"}

        if event.type == "RIGHTMOUSE" and event.value == "PRESS":
            action, payload = hud.hit_test(region, rx, ry)
            if action == "button" and isinstance(payload, int):
                self._on_release = ("button_menu", payload)
                return {"RUNNING_MODAL"}
            if action in {"group_header", "group_toggle"} and isinstance(payload, int):
                self._on_release = ("group_menu", payload)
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
        obj = context.active_object
        if (
            not folder.target_armature
            and obj is not None
            and obj.type == "ARMATURE"
            and not any(f.target_armature == obj.name for f in context.scene.acmation.folders)
        ):
            folder.target_armature = obj.name  # auto-link so it can be restored for this rig
        autosave_folder(folder)
        hud.tag_redraw_view3d()
        return {"FINISHED"}


class ACMATION_OT_edit_set(Operator):
    bl_idname = "acmation.edit_set"
    bl_label = "Edit Selection Set"
    bl_description = "Rename the button or change its color and icon"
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
        autosave_folder(folder)
        hud.tag_redraw_view3d()
        return {"FINISHED"}


class ACMATION_OT_select_set(Operator):
    bl_idname = "acmation.select_set"
    bl_label = "Select Set"
    bl_description = "Select the bones stored in this button"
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
    bl_description = "Deselect all pose bones"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        select_pose_bones(context, [], extend=False)
        hud.tag_redraw_view3d()
        return {"FINISHED"}


class ACMATION_OT_update_set_bones(Operator):
    bl_idname = "acmation.update_set_bones"
    bl_label = "Update Bones"
    bl_description = "Replace this button's bones with the currently selected bones"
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
        autosave_folder(folder)
        hud.tag_redraw_view3d()
        return {"FINISHED"}


def _confirm(op, context, event, title: str, message: str):
    try:
        return context.window_manager.invoke_confirm(op, event, title=title, message=message, confirm_text="Delete")
    except TypeError:  # older signature
        return context.window_manager.invoke_confirm(op, event)


class ACMATION_OT_delete_set(Operator):
    bl_idname = "acmation.delete_set"
    bl_label = "Delete Button"
    bl_description = "Delete this button"
    bl_options = {"UNDO"}

    button_index: IntProperty(default=0, options={"HIDDEN", "SKIP_SAVE"})

    def invoke(self, context, event):
        folder = get_active_folder(context.scene)
        name = folder.buttons[self.button_index].name if 0 <= self.button_index < len(folder.buttons) else ""
        return _confirm(self, context, event, "Delete Button?", f"Delete button '{name}'?")

    def execute(self, context):
        folder = get_active_folder(context.scene)
        if 0 <= self.button_index < len(folder.buttons):
            folder.buttons.remove(self.button_index)
            autosave_folder(folder)
            hud.tag_redraw_view3d()
            return {"FINISHED"}
        return {"CANCELLED"}


class ACMATION_OT_move_set(Operator):
    bl_idname = "acmation.move_set"
    bl_label = "Move Set"
    bl_description = "Move the button up or down inside its folder"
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
        if not (0 <= idx < len(folder.buttons)):
            return {"CANCELLED"}
        siblings = buttons_in_group(folder, button_group_index(folder, idx))
        pos = siblings.index(idx)
        npos = pos - 1 if self.direction == "UP" else pos + 1
        if 0 <= npos < len(siblings):
            target = siblings[npos]
            folder.buttons.move(idx, target)
            shifted = target - 1 if idx < target else target + 1
            if shifted != idx:
                folder.buttons.move(shifted, idx)
            autosave_folder(folder)
            hud.tag_redraw_view3d()
            return {"FINISHED"}
        return {"CANCELLED"}


class ACMATION_OT_reorder_set(Operator):
    bl_idname = "acmation.reorder_set"
    bl_label = "Re-order Set"
    bl_description = "Move a button to a new position"
    bl_options = {"UNDO"}

    from_index: IntProperty(default=0, options={"HIDDEN", "SKIP_SAVE"})
    to_index: IntProperty(default=0, options={"HIDDEN", "SKIP_SAVE"})

    def execute(self, context):
        folder = get_active_folder(context.scene)
        n = len(folder.buttons)
        a, b = self.from_index, self.to_index
        if 0 <= a < n and 0 <= b < n and a != b:
            folder.buttons[a].group_uid = folder.buttons[b].group_uid  # join target's group
            folder.buttons.move(a, b)
            autosave_folder(folder)
            hud.tag_redraw_view3d()
            return {"FINISHED"}
        return {"CANCELLED"}


class ACMATION_OT_swap_sets(Operator):
    bl_idname = "acmation.swap_sets"
    bl_label = "Swap Sets"
    bl_description = "Swap the positions of two buttons"
    bl_options = {"UNDO"}

    index_a: IntProperty(default=0, options={"HIDDEN", "SKIP_SAVE"})
    index_b: IntProperty(default=0, options={"HIDDEN", "SKIP_SAVE"})

    def execute(self, context):
        folder = get_active_folder(context.scene)
        n = len(folder.buttons)
        a, b = self.index_a, self.index_b
        if 0 <= a < n and 0 <= b < n and a != b:
            ga, gb = folder.buttons[a].group_uid, folder.buttons[b].group_uid
            folder.buttons[a].group_uid, folder.buttons[b].group_uid = gb, ga
            folder.buttons.move(a, b)
            shifted_b = b - 1 if a < b else b + 1
            if shifted_b != a:
                folder.buttons.move(shifted_b, a)
            autosave_folder(folder)
            hud.tag_redraw_view3d()
            return {"FINISHED"}
        return {"CANCELLED"}


# ---------------------------------------------------------------------------
# Groups (inside a character folder)
# ---------------------------------------------------------------------------

def _valid_group(folder, idx: int) -> bool:
    return 0 <= idx < len(folder.groups)


class ACMATION_OT_group_new(Operator):
    bl_idname = "acmation.group_new"
    bl_label = "New Button Folder"
    bl_description = "Create a collapsible folder of buttons"
    bl_options = {"UNDO"}

    button_index: IntProperty(default=-1, options={"HIDDEN", "SKIP_SAVE"})
    group_name: StringProperty(name="Name", default="Folder_01")
    color_preset: EnumProperty(name="Accent", items=_color_enum_items)
    custom_color: FloatVectorProperty(
        name="Custom Color", subtype="COLOR", size=3, min=0.0, max=1.0,
        default=(0.024, 0.714, 0.831),
    )

    def invoke(self, context, event):
        folder = get_active_folder(context.scene)
        n = len(folder.groups)
        names = {g.name for g in folder.groups}
        i = n + 1
        while f"Folder_{i:02d}" in names:
            i += 1
        self.group_name = f"Folder_{i:02d}"
        self.color_preset = COLOR_PRESETS[n % len(COLOR_PRESETS)][0]
        return context.window_manager.invoke_props_dialog(self, width=260)

    def draw(self, context):
        layout = self.layout
        layout.prop(self, "group_name")
        layout.prop(self, "color_preset")
        if self.color_preset == "CUSTOM":
            layout.prop(self, "custom_color", text="")

    def execute(self, context):
        folder = get_active_folder(context.scene)
        grp = folder.groups.add()
        grp.uid = uuid.uuid4().hex[:8]
        grp.name = self.group_name.strip() or "Group"
        grp.color = _color_from_preset(self.color_preset, self.custom_color)
        grp.expanded = True
        if 0 <= self.button_index < len(folder.buttons):
            folder.buttons[self.button_index].group_uid = grp.uid
        autosave_folder(folder)
        hud.tag_redraw_view3d()
        return {"FINISHED"}


class ACMATION_OT_group_edit(Operator):
    bl_idname = "acmation.group_edit"
    bl_label = "Rename / Color Folder"
    bl_description = "Rename the button folder or change its color"
    bl_options = {"UNDO"}

    group_index: IntProperty(default=0, options={"HIDDEN", "SKIP_SAVE"})
    group_name: StringProperty(name="Name", default="Group")
    color_preset: EnumProperty(name="Accent", items=_color_enum_items)
    custom_color: FloatVectorProperty(
        name="Custom Color", subtype="COLOR", size=3, min=0.0, max=1.0,
        default=(0.024, 0.714, 0.831),
    )

    def invoke(self, context, event):
        folder = get_active_folder(context.scene)
        if not _valid_group(folder, self.group_index):
            return {"CANCELLED"}
        grp = folder.groups[self.group_index]
        self.group_name = grp.name
        self.custom_color = tuple(grp.color)
        self.color_preset = _preset_from_color(tuple(grp.color))
        return context.window_manager.invoke_props_dialog(self, width=260)

    def draw(self, context):
        layout = self.layout
        layout.prop(self, "group_name")
        layout.prop(self, "color_preset")
        if self.color_preset == "CUSTOM":
            layout.prop(self, "custom_color", text="")

    def execute(self, context):
        folder = get_active_folder(context.scene)
        if not _valid_group(folder, self.group_index):
            return {"CANCELLED"}
        grp = folder.groups[self.group_index]
        grp.name = self.group_name.strip() or grp.name
        grp.color = _color_from_preset(self.color_preset, self.custom_color)
        autosave_folder(folder)
        hud.tag_redraw_view3d()
        return {"FINISHED"}


class ACMATION_OT_group_delete(Operator):
    bl_idname = "acmation.group_delete"
    bl_label = "Delete Folder"
    bl_description = "Delete the button folder; its buttons are kept as loose buttons"
    bl_options = {"UNDO"}

    group_index: IntProperty(default=0, options={"HIDDEN", "SKIP_SAVE"})

    def invoke(self, context, event):
        folder = get_active_folder(context.scene)
        name = folder.groups[self.group_index].name if _valid_group(folder, self.group_index) else ""
        return _confirm(self, context, event, "Delete Folder?", f"Delete folder '{name}'? Its buttons are kept.")

    def execute(self, context):
        folder = get_active_folder(context.scene)
        if not _valid_group(folder, self.group_index):
            return {"CANCELLED"}
        uid = folder.groups[self.group_index].uid
        for btn in folder.buttons:
            if btn.group_uid == uid:
                btn.group_uid = ""
        folder.groups.remove(self.group_index)
        autosave_folder(folder)
        hud.tag_redraw_view3d()
        return {"FINISHED"}


class ACMATION_OT_group_toggle(Operator):
    bl_idname = "acmation.group_toggle"
    bl_label = "Expand / Collapse Folder"
    bl_description = "Expand or collapse this button folder"

    group_index: IntProperty(default=0, options={"HIDDEN", "SKIP_SAVE"})

    def execute(self, context):
        folder = get_active_folder(context.scene)
        if not _valid_group(folder, self.group_index):
            return {"CANCELLED"}
        grp = folder.groups[self.group_index]
        grp.expanded = not grp.expanded
        autosave_folder(folder)
        hud.tag_redraw_view3d()
        return {"FINISHED"}


class ACMATION_OT_group_expand_all(Operator):
    bl_idname = "acmation.group_expand_all"
    bl_label = "Expand / Collapse All Folders"
    bl_description = "Expand or collapse every button folder"

    expand: BoolProperty(default=True, options={"HIDDEN", "SKIP_SAVE"})

    def execute(self, context):
        folder = get_active_folder(context.scene)
        for grp in folder.groups:
            grp.expanded = self.expand
        autosave_folder(folder)
        hud.tag_redraw_view3d()
        return {"FINISHED"}


class ACMATION_OT_group_select(Operator):
    bl_idname = "acmation.group_select"
    bl_label = "Select Folder Bones"
    bl_description = "Select every bone in this button folder"
    bl_options = {"UNDO"}

    group_index: IntProperty(default=0, options={"HIDDEN", "SKIP_SAVE"})
    extend: BoolProperty(default=False, options={"HIDDEN", "SKIP_SAVE"})

    def execute(self, context):
        folder = get_active_folder(context.scene)
        if not _valid_group(folder, self.group_index):
            return {"CANCELLED"}
        bones = group_bones(folder, self.group_index)
        matched = select_pose_bones(context, bones, extend=self.extend)
        if matched == 0 and bones:
            self.report({"WARNING"}, f"No matching bones found for folder '{folder.groups[self.group_index].name}'")
        hud.tag_redraw_view3d()
        return {"FINISHED"}


class ACMATION_OT_set_button_group(Operator):
    bl_idname = "acmation.set_button_group"
    bl_label = "Move to Folder"
    bl_description = "Move the button into a button folder (or out of it)"
    bl_options = {"UNDO"}

    button_index: IntProperty(default=0, options={"HIDDEN", "SKIP_SAVE"})
    group_uid: StringProperty(default="", options={"HIDDEN", "SKIP_SAVE"})

    def execute(self, context):
        folder = get_active_folder(context.scene)
        n = len(folder.buttons)
        if not (0 <= self.button_index < n):
            return {"CANCELLED"}
        if self.group_uid and group_index_by_uid(folder, self.group_uid) < 0:
            return {"CANCELLED"}
        folder.buttons[self.button_index].group_uid = self.group_uid
        folder.buttons.move(self.button_index, n - 1)  # becomes last in that group
        autosave_folder(folder)
        hud.tag_redraw_view3d()
        return {"FINISHED"}


class ACMATION_OT_reorder_group(Operator):
    bl_idname = "acmation.reorder_group"
    bl_label = "Re-order Folder"
    bl_description = "Move a button folder to a new position"
    bl_options = {"UNDO"}

    from_index: IntProperty(default=0, options={"HIDDEN", "SKIP_SAVE"})
    to_index: IntProperty(default=0, options={"HIDDEN", "SKIP_SAVE"})

    def execute(self, context):
        folder = get_active_folder(context.scene)
        a, b = self.from_index, self.to_index
        if _valid_group(folder, a) and _valid_group(folder, b) and a != b:
            folder.groups.move(a, b)
            autosave_folder(folder)
            hud.tag_redraw_view3d()
            return {"FINISHED"}
        return {"CANCELLED"}


class ACMATION_OT_swap_groups(Operator):
    bl_idname = "acmation.swap_groups"
    bl_label = "Swap Folders"
    bl_description = "Swap the positions of two button folders"
    bl_options = {"UNDO"}

    index_a: IntProperty(default=0, options={"HIDDEN", "SKIP_SAVE"})
    index_b: IntProperty(default=0, options={"HIDDEN", "SKIP_SAVE"})

    def execute(self, context):
        folder = get_active_folder(context.scene)
        a, b = self.index_a, self.index_b
        if _valid_group(folder, a) and _valid_group(folder, b) and a != b:
            folder.groups.move(a, b)
            shifted_b = b - 1 if a < b else b + 1
            if shifted_b != a:
                folder.groups.move(shifted_b, a)
            autosave_folder(folder)
            hud.tag_redraw_view3d()
            return {"FINISHED"}
        return {"CANCELLED"}


class ACMATION_MT_move_to_group(Menu):
    bl_label = "Move to Folder"
    bl_idname = "ACMATION_MT_move_to_group"

    def draw(self, context):
        layout = self.layout
        folder = get_active_folder(context.scene)
        idx = _context_button_index
        current = folder.buttons[idx].group_uid if 0 <= idx < len(folder.buttons) else ""
        op = layout.operator(
            "acmation.set_button_group", text="(none)",
            icon="CHECKMARK" if group_index_by_uid(folder, current) < 0 else "BLANK1",
        )
        op.button_index = idx
        op.group_uid = ""
        if len(folder.groups):
            layout.separator()
        for grp in folder.groups:
            op = layout.operator(
                "acmation.set_button_group", text=grp.name,
                icon="CHECKMARK" if grp.uid == current else "FILE_FOLDER",
            )
            op.button_index = idx
            op.group_uid = grp.uid


class ACMATION_MT_group_context(Menu):
    bl_label = "Button Folder"
    bl_idname = "ACMATION_MT_group_context"

    def draw(self, context):
        layout = self.layout
        layout.operator_context = "INVOKE_DEFAULT"
        idx = _context_group_index

        op = layout.operator("acmation.group_select", text="Select Folder", icon="RESTRICT_SELECT_OFF")
        op.group_index = idx
        op.extend = False
        op = layout.operator("acmation.group_select", text="Add Folder to Selection", icon="ADD")
        op.group_index = idx
        op.extend = True

        layout.separator()
        op = layout.operator("acmation.group_edit", text="Rename / Color", icon="GREASEPENCIL")
        op.group_index = idx

        layout.separator()
        op = layout.operator("acmation.group_expand_all", text="Expand All", icon="DISCLOSURE_TRI_DOWN")
        op.expand = True
        op = layout.operator("acmation.group_expand_all", text="Collapse All", icon="DISCLOSURE_TRI_RIGHT")
        op.expand = False

        layout.separator()
        op = layout.operator("acmation.group_delete", text="Delete Folder (keep buttons)", icon="TRASH")
        op.group_index = idx


class ACMATION_OT_folder_select(Operator):
    bl_idname = "acmation.folder_select"
    bl_label = "Select Folder"
    bl_description = "Switch to this character"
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
    bl_label = "New Character"
    bl_description = "Create a new character preset"
    bl_options = {"UNDO"}

    folder_name: StringProperty(name="Character Name", default="Character")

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
        autosave_folder(folder)
        hud.tag_redraw_view3d()
        return {"FINISHED"}


class ACMATION_OT_folder_rename(Operator):
    bl_idname = "acmation.folder_rename"
    bl_label = "Rename Character"
    bl_description = "Rename the current character"
    bl_options = {"UNDO"}

    folder_name: StringProperty(name="Character Name", default="")

    def invoke(self, context, event):
        folder = get_active_folder(context.scene)
        self.folder_name = folder.name
        return context.window_manager.invoke_props_dialog(self, width=240)

    def draw(self, context):
        self.layout.prop(self, "folder_name")

    def execute(self, context):
        folder = get_active_folder(context.scene)
        if self.folder_name.strip():
            old_name = folder.name
            folder.name = self.folder_name.strip()
            autosave_folder(folder, old_name=old_name)
        hud.tag_redraw_view3d()
        return {"FINISHED"}


class ACMATION_OT_folder_delete(Operator):
    bl_idname = "acmation.folder_delete"
    bl_label = "Delete Character"
    bl_description = "Delete the current character and all its buttons"
    bl_options = {"UNDO"}

    def invoke(self, context, event):
        name = get_active_folder(context.scene).name
        return _confirm(self, context, event, "Delete Character?",
                        f"Delete character '{name}' and ALL its buttons?")

    def execute(self, context):
        settings = context.scene.acmation
        if len(settings.folders) <= 1:
            self.report({"WARNING"}, "At least one folder must remain")
            return {"CANCELLED"}
        idx = settings.active_folder_index
        remove_folder_from_library(settings.folders[idx].name)
        settings.folders.remove(idx)
        settings.active_folder_index = max(0, min(idx, len(settings.folders) - 1))
        ensure_default_folder(context.scene)
        hud.tag_redraw_view3d()
        return {"FINISHED"}


class ACMATION_OT_folder_link_rig(Operator):
    bl_idname = "acmation.folder_link_rig"
    bl_label = "Link / Unlink Active Rig"
    bl_description = "Link the current character to the active armature, so it switches automatically"
    bl_options = {"UNDO"}

    def execute(self, context):
        folder = get_active_folder(context.scene)
        obj = context.active_object
        if obj is None or obj.type != "ARMATURE":
            folder.target_armature = ""
            autosave_folder(folder)
            self.report({"INFO"}, "Unlinked folder from rig")
            return {"FINISHED"}
        if folder.target_armature == obj.name:
            folder.target_armature = ""
            self.report({"INFO"}, f"Unlinked '{folder.name}' from '{obj.name}'")
        else:
            folder.target_armature = obj.name
            self.report({"INFO"}, f"Linked '{folder.name}' to '{obj.name}'")
        autosave_folder(folder)
        hud.tag_redraw_view3d()
        return {"FINISHED"}


class ACMATION_OT_toggle_auto_switch(Operator):
    bl_idname = "acmation.toggle_auto_switch"
    bl_label = "Auto-Switch by Rig"
    bl_description = "Switch character automatically when you change the active rig"

    def execute(self, context):
        settings = context.scene.acmation
        settings.auto_switch_folder = not settings.auto_switch_folder
        return {"FINISHED"}


class ACMATION_OT_export_folder(Operator, ExportHelper):
    bl_idname = "acmation.export_folder"
    bl_label = "Export Character Preset"
    bl_description = "Save the current character's buttons and folders to a JSON file"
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
    bl_label = "Import Character Preset"
    bl_description = "Load a character from a JSON preset file"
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
            autosave_folder(folder)
            hud.tag_redraw_view3d()
            self.report({"INFO"}, f"Imported preset '{folder.name}'")
            return {"FINISHED"}
        except Exception as exc:
            self.report({"ERROR"}, f"Failed to import: {exc}")
            return {"CANCELLED"}


class ACMATION_OT_toggle_hud(Operator):
    bl_idname = "acmation.toggle_hud"
    bl_label = "Toggle Acmation HUD"
    bl_description = "Show or hide the Acmation picker in this 3D view"

    def execute(self, context):
        settings = context.scene.acmation
        settings.is_visible = True
        area = context.area
        if area is not None and area.type == "VIEW_3D":
            win_region = next((r for r in area.regions if r.type == "WINDOW"), None)
            key = region_area_key(win_region) or area_key(context.screen, area)
            set_key(settings, "hidden_views", key, not key_in(settings, "hidden_views", key))
        ensure_modal_running()
        hud.tag_redraw_view3d()
        return {"FINISHED"}


class ACMATION_OT_show_all_views(Operator):
    bl_idname = "acmation.show_all_views"
    bl_label = "Show Picker in All 3D Views"
    bl_description = "Show the floating picker again in every 3D view"

    def execute(self, context):
        settings = context.scene.acmation
        settings.is_visible = True
        settings.hidden_views = "[]"
        hud.tag_redraw_view3d()
        return {"FINISHED"}


def _prune_picker_keys(settings) -> None:
    screens = {sc.name for sc in bpy.data.screens}
    try:
        keys = json.loads(settings.picker_areas or "[]")
    except Exception:
        keys = []
    settings.picker_areas = json.dumps([k for k in keys if str(k).split("|")[0] in screens])


class ACMATION_OT_open_picker_window(Operator):
    bl_idname = "acmation.open_picker_window"
    bl_label = "Open Picker Window"
    bl_description = "Open the Acmation picker in its own window (drag it to a second monitor)"

    def execute(self, context):
        wm = context.window_manager
        win = context.window
        screen = context.screen
        if win is None or screen is None:
            return {"CANCELLED"}
        area = context.area or max(screen.areas, key=lambda a: a.width * a.height)
        before = {w.as_pointer() for w in wm.windows}
        try:
            with context.temp_override(window=win, screen=screen, area=area):
                bpy.ops.screen.area_dupli("INVOKE_DEFAULT")
        except Exception as exc:
            self.report({"ERROR"}, f"Could not open window: {exc}")
            return {"CANCELLED"}
        new_wins = [w for w in wm.windows if w.as_pointer() not in before]
        if not new_wins:
            self.report({"ERROR"}, "Could not open a new window")
            return {"CANCELLED"}
        new_win = new_wins[0]
        new_area = max(new_win.screen.areas, key=lambda a: a.width * a.height)
        new_area.type = "TEXT_EDITOR"
        space = new_area.spaces.active
        for attr, value in (("text", None), ("show_region_header", False),
                            ("show_region_footer", False), ("show_region_ui", False)):
            try:
                setattr(space, attr, value)
            except Exception:
                pass
        settings = context.scene.acmation
        _prune_picker_keys(settings)
        set_key(settings, "picker_areas", area_key(new_win.screen, new_area), True)
        ensure_modal_running()
        hud.tag_redraw_view3d()
        self.report({"INFO"}, "Picker window opened: drag it to any monitor")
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
        layout.menu("ACMATION_MT_move_to_group", text="Move to Folder", icon="FILE_FOLDER")
        op_ng = layout.operator("acmation.group_new", text="New Folder from This", icon="NEWFOLDER")
        op_ng.button_index = idx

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
    bl_label = "Characters"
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
        layout.operator("acmation.group_new", text="New Button Folder", icon="NEWFOLDER")

        layout.separator()
        layout.operator("acmation.folder_new", text="New Character", icon="ADD")
        layout.operator("acmation.folder_rename", text="Rename Character", icon="GREASEPENCIL")
        layout.operator("acmation.folder_delete", text="Delete Character...", icon="TRASH")

        layout.separator()
        layout.operator("acmation.open_picker_window", text="Open Picker Window", icon="WINDOW")
        layout.operator("acmation.show_all_views", text="Show in All 3D Views", icon="HIDE_OFF")

        layout.separator()
        layout.operator("acmation.export_folder", text="Export Preset JSON", icon="EXPORT")
        layout.operator("acmation.import_folder", text="Import Preset JSON", icon="IMPORT")


def _draw_pose_menu_item(self, context):
    if context.mode == "POSE" and hasattr(context.scene, "acmation"):
        self.layout.separator()
        settings = context.scene.acmation
        area = context.area
        win_region = next((r for r in area.regions if r.type == "WINDOW"), None) if area else None
        hidden = key_in(settings, "hidden_views", region_area_key(win_region))
        icon = "HIDE_ON" if hidden else "HIDE_OFF"
        self.layout.operator("acmation.toggle_hud", text="Acmation Picker (this view)", icon=icon)
        self.layout.operator("acmation.open_picker_window", text="Acmation Picker Window", icon="WINDOW")


def _window_watch():
    """Give every Blender window (incl. picker windows) its own HUD event router."""
    if _modal_should_stop:
        return None
    wm = bpy.context.window_manager
    if not wm or not wm.windows:
        return 0.5  # UI not ready yet
    live = {w.as_pointer(): w for w in wm.windows}
    for ptr in list(_modal_windows):
        if ptr not in live:
            _modal_windows.discard(ptr)  # window was closed
    for ptr, win in live.items():
        if ptr in _modal_windows:
            continue
        try:
            # Timers have no window in context; a modal handler needs one.
            with bpy.context.temp_override(window=win, screen=win.screen):
                bpy.ops.acmation.hud_modal("INVOKE_DEFAULT")
        except Exception as exc:
            print(f"[Acmation] HUD start retry: {exc}")
    return 1.0


def ensure_modal_running() -> None:
    if _modal_should_stop:
        return
    if not bpy.app.timers.is_registered(_window_watch):
        bpy.app.timers.register(_window_watch, first_interval=0.1, persistent=True)


def reset_modal_state() -> None:
    """Blender drops modal handlers when a file is loaded; forget the old ones."""
    global _modal_generation
    _modal_windows.clear()
    _modal_generation += 1


CLASSES = (
    ACMATION_OT_hud_modal,
    ACMATION_OT_save_set,
    ACMATION_OT_edit_set,
    ACMATION_OT_select_set,
    ACMATION_OT_clear_selection,
    ACMATION_OT_update_set_bones,
    ACMATION_OT_move_set,
    ACMATION_OT_reorder_set,
    ACMATION_OT_swap_sets,
    ACMATION_OT_group_new,
    ACMATION_OT_group_edit,
    ACMATION_OT_group_delete,
    ACMATION_OT_group_toggle,
    ACMATION_OT_group_expand_all,
    ACMATION_OT_group_select,
    ACMATION_OT_set_button_group,
    ACMATION_OT_reorder_group,
    ACMATION_OT_swap_groups,
    ACMATION_MT_move_to_group,
    ACMATION_MT_group_context,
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
    ACMATION_OT_show_all_views,
    ACMATION_OT_open_picker_window,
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
    if bpy.app.timers.is_registered(_window_watch):
        bpy.app.timers.unregister(_window_watch)
    _modal_windows.clear()
    bpy.types.VIEW3D_MT_pose.remove(_draw_pose_menu_item)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
