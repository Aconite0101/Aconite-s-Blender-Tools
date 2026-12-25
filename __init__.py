import importlib
import os
import shutil
import time
from datetime import datetime

import bpy
from bpy.app.handlers import persistent

from . import auto_udim
importlib.reload(auto_udim)  # Apply code changes when the add-on is re-enabled

try:
    import winsound
except ImportError:
    winsound = None

# Acmation uses the Blender 5.0 pose selection API.
if bpy.app.version >= (5, 0, 0):
    from . import acmation
    importlib.reload(acmation)  # Apply code changes when the add-on is re-enabled
else:
    acmation = None

_acmation_registered = False


# ==========================================
# 1. Helpers
# ==========================================
FINGERS = ("thumb", "index", "middle", "ring", "little")
SIDE_INDICATORS = {
    ".L": (".l", "_l", "l_", "left", "-l"),
    ".R": (".r", "_r", "r_", "right", "-r"),
}
MAX_PREVIEW_NAMES = 8


def get_keep_keywords(props):
    """Return normalized lowercase keywords for shape key preservation."""
    keywords = []
    if props.keep_breast:
        keywords.append("breast")
    if props.keep_nipple:
        keywords.append("nipple")
    if props.keep_corset:
        keywords.append("corset")

    if props.extra_keywords:
        for raw in props.extra_keywords.split(","):
            kw = raw.strip().lower()
            if kw and kw not in keywords:
                keywords.append(kw)
    return keywords


def should_keep_shape_key(key_name, keywords):
    """Return True if a shape key should be preserved."""
    if key_name == "Basis":
        return True
    name_lower = key_name.lower()
    return any(kw in name_lower for kw in keywords)


def count_shape_key_preview(obj, keywords):
    """Return (keep_count, remove_count) for a mesh object's shape keys."""
    if not obj or obj.type != 'MESH' or obj.data.shape_keys is None:
        return 0, 0
    keep_count = 0
    remove_count = 0
    for kb in obj.data.shape_keys.key_blocks:
        if should_keep_shape_key(kb.name, keywords):
            keep_count += 1
        else:
            remove_count += 1
    return keep_count, remove_count


def find_armature_from_meshes(meshes):
    """Find the first valid Armature modifier target from a list of mesh objects."""
    for mesh in meshes:
        for mod in mesh.modifiers:
            if mod.type == 'ARMATURE' and mod.object and mod.object.type == 'ARMATURE':
                return mod.object
    return None


def group_meshes_by_material(meshes):
    """Group meshes that use exactly the same materials.

    Return (groups, skipped): groups maps a sorted tuple of material names to its
    meshes, and skipped lists meshes with no material, which are left alone.
    """
    groups = {}
    skipped = []
    for obj in meshes:
        names = sorted({slot.material.name for slot in obj.material_slots if slot.material})
        if names:
            groups.setdefault(tuple(names), []).append(obj)
        else:
            skipped.append(obj)
    return groups, skipped


def find_matching_finger_groups(obj, finger, side):
    """Return vertex group names matching the selected finger and side."""
    if not obj or obj.type != 'MESH':
        return []
    finger_lower = finger.lower()
    indicators = SIDE_INDICATORS.get(side, ())
    matches = []
    for vg in obj.vertex_groups:
        vg_lower = vg.name.lower()
        if finger_lower in vg_lower and any(ind in vg_lower for ind in indicators):
            matches.append(vg.name)
    return matches


def get_weight_clean_meshes(context):
    """Return the mesh objects to clean, one per mesh data block."""
    if context.mode == 'EDIT_MESH':
        candidates = context.objects_in_mode
    else:
        candidates = context.selected_objects
    meshes = {}
    for obj in candidates:
        if obj.type == 'MESH' and obj.library is None and obj.data.library is None:
            meshes.setdefault(obj.data, obj)
    return list(meshes.values())


def find_groups_by_name(obj, search):
    """Return (unlocked, locked) vertex groups whose name contains any comma-separated term."""
    terms = [term.strip().lower() for term in search.split(",") if term.strip()]
    unlocked = []
    locked = []
    for vg in obj.vertex_groups:
        name = vg.name.lower()
        if any(term in name for term in terms):
            (locked if vg.lock_weight else unlocked).append(vg)
    return unlocked, locked


def get_deform_group_indices(obj):
    """Return the indices of vertex groups that belong to deforming bones."""
    armatures = [mod.object for mod in obj.modifiers if mod.type == 'ARMATURE' and mod.object]
    if obj.parent and obj.parent.type == 'ARMATURE':
        armatures.append(obj.parent)
    bones = {bone.name for arm in armatures for bone in arm.data.bones if bone.use_deform}
    return {vg.index for vg in obj.vertex_groups if vg.name in bones}


def normalize_vertex(vert, deform, locked):
    """Scale a vertex's unlocked bone weights so all its bone weights total 1.0."""
    unlocked = [g for g in vert.groups if g.group in deform and g.group not in locked]
    total = sum(g.weight for g in unlocked)
    if total <= 0:
        return
    locked_total = sum(g.weight for g in vert.groups if g.group in deform and g.group in locked)
    scale = max(0.0, 1.0 - locked_total) / total
    for g in unlocked:
        g.weight *= scale


def clean_weights_by_name(obj, search, selected_only, normalize):
    """Remove matching weights from a mesh that is not in Edit Mode.

    Return (cleaned vertex count, how many of those have no weight left).
    """
    targets, _locked = find_groups_by_name(obj, search)
    target_indices = {vg.index for vg in targets}
    cleaned = [
        v for v in obj.data.vertices
        if (v.select or not selected_only) and any(g.group in target_indices for g in v.groups)
    ]
    if not cleaned:
        return 0, 0

    vert_indices = [v.index for v in cleaned]
    for vg in targets:
        vg.remove(vert_indices)

    deform = get_deform_group_indices(obj)
    locked = {vg.index for vg in obj.vertex_groups if vg.lock_weight}
    empty = 0
    for v in cleaned:
        if normalize:
            normalize_vertex(v, deform, locked)
        # Without an armature we cannot tell bone groups apart, so count every group.
        if not any(g.weight > 0 and (not deform or g.group in deform) for g in v.groups):
            empty += 1
    obj.data.update()
    return len(cleaned), empty


def play_notification_sound():
    """Play the Windows notification sound asynchronously without opening a media window."""
    sound_path = r"C:\Windows\Media\notify.wav"
    if not os.path.exists(sound_path):
        return False
    if winsound is not None:
        winsound.PlaySound(sound_path, winsound.SND_FILENAME | winsound.SND_ASYNC)
    else:
        os.startfile(sound_path)
    return True


def standalone_acmation_enabled():
    """Return True if the old separate Acmation add-on is enabled; it would clash with ours."""
    return any(
        name.rpartition(".")[2] == "acmation"
        for name in bpy.context.preferences.addons.keys()
    )


def set_temporarily(saved, owner, **values):
    """Set attributes on owner, recording the old values in saved for restore_settings()."""
    for name, value in values.items():
        saved.append((owner, name, getattr(owner, name)))
        setattr(owner, name, value)


def restore_settings(saved):
    """Undo set_temporarily() calls, newest first."""
    while saved:
        setattr(*saved.pop())


def capture_viewport(context, region, filepath, show_overlays, wireframe):
    """Render the current 3D viewport to a PNG, leaving scene and view settings unchanged."""
    scene = context.scene
    render = scene.render
    settings = render.image_settings
    space = context.space_data
    saved = []
    deselected = []
    try:
        # Camera view keeps the scene resolution; a free view matches what is on screen.
        if space.region_3d.view_perspective != 'CAMERA':
            set_temporarily(
                saved, render,
                resolution_x=region.width, resolution_y=region.height,
                resolution_percentage=100, pixel_aspect_x=1.0, pixel_aspect_y=1.0,
            )
        overlay = space.overlay
        if wireframe:
            if not show_overlays:
                # Wires are an overlay, so hide every other overlay instead of all of them.
                for prop in overlay.bl_rna.properties:
                    if prop.type == 'BOOLEAN' and prop.identifier.startswith("show_") and not prop.is_readonly:
                        set_temporarily(saved, overlay, **{prop.identifier: False})
                # Selected objects would get orange wires.
                for obj in context.selected_objects:
                    obj.select_set(False)
                    deselected.append(obj)
            set_temporarily(
                saved, overlay,
                show_overlays=True, show_wireframes=True, wireframe_threshold=1.0, wireframe_opacity=1.0,
            )
        elif not show_overlays:
            set_temporarily(saved, overlay, show_overlays=False)

        # Recorded first so they are restored last: changing the format can reset them.
        set_temporarily(saved, settings, color_depth=settings.color_depth)
        set_temporarily(saved, settings, color_mode=settings.color_mode)
        set_temporarily(saved, settings, file_format=settings.file_format)
        if hasattr(settings, "media_type"):  # Blender 5.0+
            set_temporarily(saved, settings, media_type='IMAGE')
        settings.file_format = 'PNG'
        settings.color_mode = 'RGBA' if render.film_transparent else 'RGB'
        settings.color_depth = '8'

        with context.temp_override(region=region):
            bpy.ops.render.opengl(view_context=True)
        bpy.data.images["Render Result"].save_render(filepath, scene=scene)
    finally:
        restore_settings(saved)
        for obj in deselected:
            obj.select_set(True)


def copy_image_to_clipboard(context, filepath):
    """Copy an image file to the system clipboard. Return True on success."""
    image = bpy.data.images.load(filepath)
    try:
        # Another program can hold the clipboard for a moment, so retry briefly.
        for attempt in range(10):
            if attempt:
                time.sleep(0.05)
            try:
                with context.temp_override(edit_image=image):
                    if 'FINISHED' in bpy.ops.image.clipboard_copy():
                        return True
            except RuntimeError:
                pass
        return False
    except AttributeError:  # Blender version without clipboard image support
        return False
    finally:
        bpy.data.images.remove(image)


@persistent
def on_render_complete(scene, *args):
    """Play notification sound when a render finishes if enabled."""
    props = getattr(scene, "aconite_cleaner", None)
    if props and props.render_notify_enabled:
        play_notification_sound()


# ==========================================
# 2. Properties
# ==========================================
class AconiteCleanerProperties(bpy.types.PropertyGroup):
    # Shape Key Cleaner
    keep_breast: bpy.props.BoolProperty(
        name="Breast",
        description="Keep shape keys containing 'breast'",
        default=True,
    )
    keep_nipple: bpy.props.BoolProperty(
        name="Nipple",
        description="Keep shape keys containing 'nipple'",
        default=False,
    )
    keep_corset: bpy.props.BoolProperty(
        name="Corset",
        description="Keep shape keys containing 'corset'",
        default=False,
    )
    extra_keywords: bpy.props.StringProperty(
        name="Extra",
        description="Comma-separated keywords to keep (case-insensitive, e.g. body, hip, small)",
        default="",
    )

    # Weight Cleaner: By Finger
    finger_enum: bpy.props.EnumProperty(
        name="Finger",
        description="Select the finger whose weights you want to keep",
        items=[
            ('Thumb', "Thumb", "Thumb (โป้ง)"),
            ('Index', "Index", "Index (ชี้)"),
            ('Middle', "Middle", "Middle (กลาง)"),
            ('Ring', "Ring", "Ring (นาง)"),
            ('Little', "Little", "Little (ก้อย)"),
        ],
        default='Index',
    )
    side_enum: bpy.props.EnumProperty(
        name="Side",
        description="Select Left or Right side",
        items=[
            ('.L', "Left (.L)", "Left side"),
            ('.R', "Right (.R)", "Right side"),
        ],
        default='.L',
    )

    # Weight Cleaner: By Name
    weight_search: bpy.props.StringProperty(
        name="Search",
        description="Part of a vertex group name (case-insensitive). Separate several names with commas, e.g. FrontHair, BackHair",
        default="",
        options={'TEXTEDIT_UPDATE'},
    )
    weight_normalize: bpy.props.BoolProperty(
        name="Normalize After",
        description="Scale the remaining bone weights on cleaned vertices back to a total of 1.0. Locked groups are not changed",
        default=True,
    )

    # Render Notifier
    render_notify_enabled: bpy.props.BoolProperty(
        name="Sound Alert on Done",
        description="Play a notification sound when rendering finishes",
        default=True,
    )

    # Quick Screenshot
    screenshot_overlays: bpy.props.BoolProperty(
        name="Show Overlays",
        description="Include the grid, bones, outlines and other overlays in the screenshot",
        default=False,
    )
    screenshot_wireframe: bpy.props.BoolProperty(
        name="Wireframe",
        description="Draw the mesh edges over the model, without the grid and icons",
        default=False,
    )
    screenshot_save: bpy.props.BoolProperty(
        name="Also Save to Folder",
        description="Save a PNG file as well as copying to the clipboard",
        default=False,
    )
    screenshot_folder: bpy.props.StringProperty(
        name="Folder",
        description="Where to save screenshots. Leave empty to use Pictures/Blender Screenshots",
        subtype='DIR_PATH',
        default="",
    )


# ==========================================
# 3. Operators
# ==========================================
class OBJECT_OT_clean_shape_keys(bpy.types.Operator):
    bl_idname = "object.clean_shape_keys"
    bl_label = "Delete Non-matching Shape Keys"
    bl_description = "Remove all shape keys except Basis and those matching selected keywords"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        selected_meshes = [obj for obj in context.selected_objects if obj.type == 'MESH']
        if not selected_meshes:
            self.report({'WARNING'}, "No mesh objects selected.")
            return {'CANCELLED'}

        props = context.scene.aconite_cleaner
        keywords = get_keep_keywords(props)
        removed_count = 0

        for obj in selected_meshes:
            if obj.data.shape_keys is None:
                continue

            key_blocks = obj.data.shape_keys.key_blocks
            to_remove = [
                key.name for key in key_blocks
                if not should_keep_shape_key(key.name, keywords)
            ]

            for key_name in to_remove:
                kb = key_blocks.get(key_name)
                if kb:
                    obj.shape_key_remove(kb)
                    removed_count += 1

        self.report({'INFO'}, f"Removed {removed_count} shape key(s).")
        return {'FINISHED'}


class OBJECT_OT_clean_unused_bones(bpy.types.Operator):
    bl_idname = "object.clean_unused_bones"
    bl_label = "Clean Unused Bones"
    bl_description = "Remove zero-weight bones while keeping Breast bones and parent chains"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        selected_meshes = [obj for obj in context.selected_objects if obj.type == 'MESH']
        if not selected_meshes:
            self.report({'WARNING'}, "No mesh objects selected.")
            return {'CANCELLED'}

        armature = find_armature_from_meshes(selected_meshes)
        if not armature:
            self.report({'WARNING'}, "No armature found in selected meshes.")
            return {'CANCELLED'}

        valid_groups = set()
        for mesh in selected_meshes:
            for v in mesh.data.vertices:
                for g in v.groups:
                    if g.weight > 0:
                        try:
                            valid_groups.add(mesh.vertex_groups[g.group].name)
                        except IndexError:
                            pass

        bpy.ops.object.mode_set(mode='OBJECT')
        context.view_layer.objects.active = armature
        bpy.ops.object.mode_set(mode='EDIT')

        edit_bones = armature.data.edit_bones
        bones_to_keep = set()

        for bone in edit_bones:
            if bone.name in valid_groups or "Breast" in bone.name:
                bones_to_keep.add(bone.name)

        for bone in edit_bones:
            if bone.name in bones_to_keep:
                parent = bone.parent
                while parent:
                    bones_to_keep.add(parent.name)
                    parent = parent.parent

        bones_to_remove = [bone.name for bone in edit_bones if bone.name not in bones_to_keep]
        for bone_name in bones_to_remove:
            bone = edit_bones.get(bone_name)
            if bone:
                edit_bones.remove(bone)

        bpy.ops.object.mode_set(mode='OBJECT')
        self.report({'INFO'}, f"Removed {len(bones_to_remove)} unused bone(s) safely.")
        return {'FINISHED'}


class OBJECT_OT_join_by_material(bpy.types.Operator):
    bl_idname = "object.aconite_join_by_material"
    bl_label = "Join Meshes by Material"
    bl_description = "Join the selected meshes that use the same materials, one object per material"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        meshes = [o for o in context.selected_editable_objects if o.type == 'MESH']
        groups, skipped = group_meshes_by_material(meshes)
        groups = {key: objs for key, objs in groups.items() if len(objs) > 1}
        if not groups:
            self.report({'WARNING'}, "No selected meshes share the same materials.")
            return {'CANCELLED'}

        if context.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')

        active = context.active_object
        results = []
        joined = 0
        for objs in groups.values():
            # Keep the active object's name if it is in this group.
            target = active if active in objs else min(objs, key=lambda o: o.name)
            with context.temp_override(
                active_object=target, object=target,
                selected_objects=objs, selected_editable_objects=objs,
            ):
                bpy.ops.object.join()
            results.append(target)
            joined += len(objs)

        for obj in context.selected_objects:
            obj.select_set(False)
        for obj in results:
            obj.select_set(True)
        if active not in results:
            context.view_layer.objects.active = results[0]

        message = f"Joined {joined} meshes into {len(results)} object(s)."
        if skipped:
            message += f" Skipped {len(skipped)} without a material."
        self.report({'INFO'}, message)
        return {'FINISHED'}


class OBJECT_OT_clean_finger_weights(bpy.types.Operator):
    bl_idname = "object.clean_finger_weights"
    bl_label = "Keep This Finger Only"
    bl_description = "Remove weights from all other fingers on selected vertices in Edit Mode"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        obj = context.active_object
        if not obj or obj.type != 'MESH' or obj.mode != 'EDIT':
            self.report({'WARNING'}, "Please enter Edit Mode and select vertices of the target finger.")
            return {'CANCELLED'}

        props = context.scene.aconite_cleaner
        selected_finger = props.finger_enum.lower()
        selected_side = props.side_enum
        side_indicators = SIDE_INDICATORS[selected_side]

        target_groups_found = find_matching_finger_groups(obj, props.finger_enum, selected_side)
        if not target_groups_found:
            self.report(
                {'WARNING'},
                f"No vertex group found for {props.finger_enum} ({selected_side}) on this mesh.",
            )
            return {'CANCELLED'}

        bpy.ops.object.mode_set(mode='OBJECT')
        selected_verts = [v for v in obj.data.vertices if v.select]
        cleaned_count = 0

        for v in selected_verts:
            groups_to_remove = []
            for g in v.groups:
                vg_name = obj.vertex_groups[g.group].name.lower()
                if any(f in vg_name for f in FINGERS):
                    is_target_finger = selected_finger in vg_name
                    is_target_side = any(ind in vg_name for ind in side_indicators)
                    if not (is_target_finger and is_target_side):
                        groups_to_remove.append(g.group)

            for group_index in groups_to_remove:
                obj.vertex_groups[group_index].remove([v.index])
                cleaned_count += 1

        bpy.ops.object.mode_set(mode='EDIT')

        keep_names_str = ", ".join(target_groups_found)
        self.report(
            {'INFO'},
            f"Cleaned {cleaned_count} other-finger weight(s). Kept: {keep_names_str}",
        )
        return {'FINISHED'}


class OBJECT_OT_clean_weights_by_name(bpy.types.Operator):
    bl_idname = "object.aconite_clean_weights_by_name"
    bl_label = "Remove Matching Weights"
    bl_description = (
        "Remove weights from every unlocked vertex group matching the search. "
        "Edit Mode: selected vertices only. Other modes: all vertices of the selected meshes"
    )
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        props = context.scene.aconite_cleaner
        search = props.weight_search
        meshes = get_weight_clean_meshes(context)
        if not meshes:
            self.report({'WARNING'}, "No mesh objects selected.")
            return {'CANCELLED'}

        locked_names = set()
        targets = []
        for obj in meshes:
            unlocked, locked = find_groups_by_name(obj, search)
            locked_names.update(vg.name for vg in locked)
            if unlocked:
                targets.append(obj)
        if not targets:
            self.report({'WARNING'}, "No unlocked vertex group matches the search.")
            return {'CANCELLED'}

        edit_mode = context.mode == 'EDIT_MESH'
        if edit_mode:
            bpy.ops.object.mode_set(mode='OBJECT')
        cleaned = 0
        empty = 0
        no_armature = 0
        try:
            for obj in targets:
                obj_cleaned, obj_empty = clean_weights_by_name(
                    obj, search, edit_mode, props.weight_normalize)
                cleaned += obj_cleaned
                empty += obj_empty
                if obj_cleaned and props.weight_normalize and not get_deform_group_indices(obj):
                    no_armature += 1
        finally:
            if edit_mode:
                bpy.ops.object.mode_set(mode='EDIT')

        if not cleaned:
            self.report({'WARNING'}, "No matching weights on these vertices.")
            return {'CANCELLED'}

        message = f"Cleaned {cleaned} vertices."
        if locked_names:
            message += f" Skipped {len(locked_names)} locked group(s)."
        if no_armature:
            message += f" Not normalized on {no_armature} mesh(es) without bone groups."
        if empty:
            message += f" {empty} vertices have no weight left."
        self.report({'WARNING'} if empty or no_armature else {'INFO'}, message)
        return {'FINISHED'}


class VIEW3D_OT_quick_screenshot(bpy.types.Operator):
    bl_idname = "view3d.aconite_quick_screenshot"
    bl_label = "Quick Screenshot"
    bl_description = "Copy an image of the current 3D viewport to the clipboard, no camera needed"

    @classmethod
    def poll(cls, context):
        return context.area is not None and context.area.type == 'VIEW_3D'

    def execute(self, context):
        props = context.scene.aconite_cleaner
        region = context.region
        if region is None or region.type != 'WINDOW':
            region = next(r for r in context.area.regions if r.type == 'WINDOW')

        filename = datetime.now().strftime("Screenshot_%Y-%m-%d_%H-%M-%S-%f.png")
        temp_path = os.path.join(bpy.app.tempdir, filename)
        try:
            capture_viewport(
                context, region, temp_path, props.screenshot_overlays, props.screenshot_wireframe)
            copied = copy_image_to_clipboard(context, temp_path)

            # If the clipboard is unavailable, save the file so the shot is not lost.
            saved_path = None
            if props.screenshot_save or not copied:
                folder = bpy.path.abspath(props.screenshot_folder) or os.path.join(
                    os.path.expanduser("~"), "Pictures", "Blender Screenshots")
                os.makedirs(folder, exist_ok=True)
                saved_path = shutil.copy(temp_path, os.path.join(folder, filename))
        except (OSError, RuntimeError) as ex:
            self.report({'ERROR'}, f"Screenshot failed: {ex}")
            return {'CANCELLED'}
        finally:
            if os.path.exists(temp_path):
                os.remove(temp_path)

        if not copied:
            self.report({'WARNING'}, f"Clipboard unavailable. Saved to {saved_path}")
        elif saved_path:
            self.report({'INFO'}, f"Copied to clipboard and saved to {saved_path}")
        else:
            self.report({'INFO'}, "Screenshot copied to clipboard.")
        return {'FINISHED'}


class WM_OT_test_render_sound(bpy.types.Operator):
    bl_idname = "wm.test_render_sound"
    bl_label = "Test Sound"
    bl_description = "Play the render completion notification sound"

    def execute(self, context):
        if play_notification_sound():
            self.report({'INFO'}, "Notification sound played.")
        else:
            self.report({'WARNING'}, "Notification sound file not found.")
        return {'FINISHED'}


# ==========================================
# 4. UI Panels
# ==========================================
class ACONITE_PT_main_panel(bpy.types.Panel):
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'Aconite'
    bl_label = "Aconite's Blender Tools"

    def draw(self, context):
        layout = self.layout
        obj = context.active_object
        selected_meshes = [o for o in context.selected_objects if o.type == 'MESH']

        box = layout.box()
        col = box.column(align=True)
        if obj:
            icon = 'MESH_DATA' if obj.type == 'MESH' else 'ARMATURE_DATA' if obj.type == 'ARMATURE' else 'OBJECT_DATA'
            row = col.row(align=True)
            row.label(text=f"{obj.name}", icon=icon)
            row.label(text=f"[{obj.mode}]")
        else:
            col.label(text="No Active Object", icon='INFO')

        col.label(text=f"Selected Meshes: {len(selected_meshes)}", icon='RESTRICT_SELECT_OFF')


class ACONITE_PT_shape_keys(bpy.types.Panel):
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'Aconite'
    bl_parent_id = 'ACONITE_PT_main_panel'
    bl_label = "Shape Key Cleaner"

    def draw_header(self, context):
        self.layout.label(text="", icon='SHAPEKEY_DATA')

    def draw(self, context):
        layout = self.layout
        props = context.scene.aconite_cleaner

        box = layout.box()
        box.label(text="Keep Presets (Basis always kept):", icon='FILTER')
        row = box.row(align=True)
        row.prop(props, "keep_breast", toggle=True)
        row.prop(props, "keep_nipple", toggle=True)
        row.prop(props, "keep_corset", toggle=True)

        col = box.column(align=True)
        col.prop(props, "extra_keywords", text="Extra")

        obj = context.active_object
        if obj and obj.type == 'MESH' and obj.data.shape_keys:
            keywords = get_keep_keywords(props)
            keep_n, del_n = count_shape_key_preview(obj, keywords)
            info_row = box.row(align=True)
            info_row.label(text=f"Keep: {keep_n}", icon='CHECKMARK')
            info_row.label(text=f"Delete: {del_n}", icon='TRASH')

        row = layout.row()
        row.scale_y = 1.3
        row.operator("object.clean_shape_keys", icon='TRASH')


class ACONITE_PT_model_cleaner(bpy.types.Panel):
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'Aconite'
    bl_parent_id = 'ACONITE_PT_main_panel'
    bl_label = "Model & Bone Cleaner"

    def draw_header(self, context):
        self.layout.label(text="", icon='BONE_DATA')

    def draw(self, context):
        layout = self.layout
        selected_meshes = [o for o in context.selected_objects if o.type == 'MESH']
        armature = find_armature_from_meshes(selected_meshes)

        box = layout.box()
        if armature:
            box.label(text=f"Armature: {armature.name}", icon='ARMATURE_DATA')
        else:
            box.label(text="Select mesh(es) with Armature", icon='INFO')

        row = layout.row()
        row.scale_y = 1.25
        row.enabled = bool(armature)
        row.operator("object.clean_unused_bones", icon='BONE_DATA')

        groups, _skipped = group_meshes_by_material(selected_meshes)
        to_join = [objs for objs in groups.values() if len(objs) > 1]
        box = layout.box()
        if to_join:
            count = sum(len(objs) for objs in to_join)
            box.label(text=f"{count} meshes -> {len(to_join)} object(s)", icon='MATERIAL')
        else:
            box.label(text="Select meshes sharing a material", icon='INFO')
        row = layout.row()
        row.scale_y = 1.25
        row.enabled = bool(to_join)
        row.operator("object.aconite_join_by_material", icon='AUTOMERGE_ON')


class ACONITE_PT_finger_weights(bpy.types.Panel):
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'Aconite'
    bl_parent_id = 'ACONITE_PT_main_panel'
    bl_label = "Weight Cleaner"

    def draw_header(self, context):
        self.layout.label(text="", icon='MOD_ARMATURE')

    def draw(self, context):
        layout = self.layout
        props = context.scene.aconite_cleaner

        layout.label(text="By Finger", icon='VIEW_PAN')
        box = layout.box()
        row = box.row(align=True)
        row.prop(props, "side_enum", expand=True)

        col = box.column(align=True)
        col.prop(props, "finger_enum", expand=True)

        obj = context.active_object
        if obj and obj.type == 'MESH':
            matches = find_matching_finger_groups(obj, props.finger_enum, props.side_enum)
            if matches:
                box.label(text=f"Matched {len(matches)} group(s)", icon='CHECKMARK')
            else:
                box.label(text="No matching group found", icon='ERROR')

            if obj.mode != 'EDIT':
                box.label(text="Switch to Edit Mode & select verts", icon='INFO')

        row = layout.row()
        row.scale_y = 1.3
        row.enabled = bool(obj and obj.type == 'MESH' and obj.mode == 'EDIT')
        row.operator("object.clean_finger_weights", icon='MOD_ARMATURE')

        self.draw_by_name(context)

    def draw_by_name(self, context):
        layout = self.layout
        props = context.scene.aconite_cleaner
        meshes = get_weight_clean_meshes(context)

        layout.separator()
        layout.label(text="By Name", icon='VIEWZOOM')
        box = layout.box()
        box.prop(props, "weight_search", text="", icon='VIEWZOOM')

        names = set()
        locked_names = set()
        for obj in meshes:
            unlocked, locked = find_groups_by_name(obj, props.weight_search)
            names.update(vg.name for vg in unlocked)
            locked_names.update(vg.name for vg in locked)

        if not meshes:
            box.label(text="Select one or more meshes", icon='INFO')
        elif not props.weight_search.replace(",", "").strip():
            box.label(text="Type part of a group name", icon='INFO')
        elif names:
            box.label(text=f"Matched {len(names)} group(s)", icon='CHECKMARK')
            col = box.column(align=True)
            for name in sorted(names)[:MAX_PREVIEW_NAMES]:
                col.label(text=name, icon='GROUP_VERTEX')
            if len(names) > MAX_PREVIEW_NAMES:
                col.label(text=f"+ {len(names) - MAX_PREVIEW_NAMES} more")
        elif not locked_names:
            box.label(text="No matching group found", icon='ERROR')
        if locked_names:
            box.label(text=f"Skipping {len(locked_names)} locked group(s)", icon='LOCKED')

        box.prop(props, "weight_normalize")

        if context.mode == 'EDIT_MESH':
            text = "Remove from Selected Vertices"
        else:
            text = f"Remove from {len(meshes)} Mesh(es)"
        row = layout.row()
        row.scale_y = 1.3
        row.enabled = bool(names)
        row.operator("object.aconite_clean_weights_by_name", text=text, icon='TRASH')


class ACONITE_PT_quick_screenshot(bpy.types.Panel):
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'Aconite'
    bl_parent_id = 'ACONITE_PT_main_panel'
    bl_label = "Quick Screenshot"

    def draw_header(self, context):
        self.layout.label(text="", icon='RESTRICT_RENDER_OFF')

    def draw(self, context):
        layout = self.layout
        props = context.scene.aconite_cleaner

        row = layout.row()
        row.scale_y = 1.3
        row.operator("view3d.aconite_quick_screenshot", text="Copy Viewport to Clipboard", icon='COPYDOWN')

        col = layout.column()
        col.prop(props, "screenshot_wireframe")
        col.prop(props, "screenshot_overlays")
        col.prop(props, "screenshot_save")
        if props.screenshot_save:
            col.prop(props, "screenshot_folder", text="")


class ACONITE_PT_acmation(bpy.types.Panel):
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'Aconite'
    bl_parent_id = 'ACONITE_PT_main_panel'
    bl_label = "Acmation"

    @classmethod
    def poll(cls, context):
        return acmation is not None

    def draw_header(self, context):
        self.layout.label(text="", icon='POSE_HLT')

    def draw(self, context):
        col = self.layout.column(align=True)
        if not _acmation_registered:
            col.label(text="Old Acmation add-on is enabled", icon='ERROR')
            col.label(text="Disable it, then restart Blender")
            return
        col.operator("acmation.toggle_hud", text="Show / Hide Picker", icon='HIDE_OFF')
        col.operator("acmation.open_picker_window", icon='WINDOW')


class ACONITE_PT_render_alerts(bpy.types.Panel):
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'Aconite'
    bl_parent_id = 'ACONITE_PT_main_panel'
    bl_label = "Render Alerts"
    bl_options = {'DEFAULT_CLOSED'}

    def draw_header(self, context):
        self.layout.label(text="", icon='SOUND')

    def draw(self, context):
        layout = self.layout
        props = context.scene.aconite_cleaner
        row = layout.row(align=True)
        row.prop(props, "render_notify_enabled", toggle=True, icon='SOUND')
        row.operator("wm.test_render_sound", text="Test", icon='PLAY')


class RENDER_PT_notifier_panel(bpy.types.Panel):
    bl_label = "Render Notifications"
    bl_idname = "RENDER_PT_notifier_panel"
    bl_space_type = 'PROPERTIES'
    bl_region_type = 'WINDOW'
    bl_context = "render"

    def draw(self, context):
        layout = self.layout
        props = context.scene.aconite_cleaner
        row = layout.row(align=True)
        row.prop(props, "render_notify_enabled", toggle=True, icon='SOUND')
        row.operator("wm.test_render_sound", text="Test Sound", icon='PLAY')


# ==========================================
# 5. Registration
# ==========================================
classes = (
    AconiteCleanerProperties,
    OBJECT_OT_clean_shape_keys,
    OBJECT_OT_clean_unused_bones,
    OBJECT_OT_join_by_material,
    OBJECT_OT_clean_finger_weights,
    OBJECT_OT_clean_weights_by_name,
    VIEW3D_OT_quick_screenshot,
    WM_OT_test_render_sound,
    ACONITE_PT_main_panel,
    ACONITE_PT_shape_keys,
    ACONITE_PT_model_cleaner,
    ACONITE_PT_finger_weights,
    ACONITE_PT_quick_screenshot,
    ACONITE_PT_acmation,
    ACONITE_PT_render_alerts,
    RENDER_PT_notifier_panel,
)


def register():
    global _acmation_registered
    for cls in classes:
        bpy.utils.register_class(cls)
    bpy.types.Scene.aconite_cleaner = bpy.props.PointerProperty(type=AconiteCleanerProperties)
    if on_render_complete not in bpy.app.handlers.render_complete:
        bpy.app.handlers.render_complete.append(on_render_complete)
    auto_udim.register()
    if acmation is not None and not standalone_acmation_enabled():
        acmation.register()
        _acmation_registered = True


def unregister():
    global _acmation_registered
    if _acmation_registered:
        acmation.unregister()
        _acmation_registered = False
    auto_udim.unregister()
    if on_render_complete in bpy.app.handlers.render_complete:
        bpy.app.handlers.render_complete.remove(on_render_complete)
    if hasattr(bpy.types.Scene, "aconite_cleaner"):
        del bpy.types.Scene.aconite_cleaner
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
