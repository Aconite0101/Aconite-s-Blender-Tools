import json
import glob
import os
import shutil
import uuid
import bpy
from bpy.props import (
    BoolProperty,
    CollectionProperty,
    FloatVectorProperty,
    IntProperty,
    StringProperty,
)
from bpy.types import PropertyGroup


COLOR_PRESETS = [
    ("CRIMSON", "Crimson", (0.937, 0.267, 0.267)),
    ("AMBER", "Amber", (0.961, 0.620, 0.043)),
    ("EMERALD", "Emerald", (0.063, 0.725, 0.506)),
    ("CYAN", "Cyan", (0.024, 0.714, 0.831)),
    ("BLUE", "Blue", (0.231, 0.510, 0.965)),
    ("VIOLET", "Violet", (0.545, 0.361, 0.965)),
    ("ROSE", "Rose", (0.957, 0.247, 0.369)),
    ("SLATE", "Slate", (0.631, 0.631, 0.667)),
]

GLYPH_PRESETS = [
    ("◇", "Diamond", "Diamond glyph"),
    ("○", "Circle", "Circle glyph"),
    ("△", "Triangle", "Triangle glyph"),
    ("□", "Square", "Square glyph"),
    ("✦", "Star", "Star glyph"),
    ("◎", "Target", "Target glyph"),
    ("⌖", "Crosshair", "Crosshair glyph"),
    ("⊹", "Cross", "Cross glyph"),
    ("◈", "Facet", "Facet glyph"),
    ("⬡", "Hex", "Hexagon glyph"),
    ("⊕", "Plus", "Plus circle glyph"),
    ("✕", "X", "X glyph"),
]


class AcmationButtonItem(PropertyGroup):
    uid: StringProperty(name="UID", default="")
    name: StringProperty(name="Name", default="Set")
    color: FloatVectorProperty(
        name="Color",
        subtype="COLOR",
        size=3,
        min=0.0,
        max=1.0,
        default=(0.024, 0.714, 0.831),
    )
    glyph: StringProperty(name="Glyph", default="◇")
    bones_json: StringProperty(name="Bones JSON", default="[]")
    group_uid: StringProperty(name="Group", default="")  # "" = loose (no group)

    def get_bones(self) -> list[str]:
        try:
            data = json.loads(self.bones_json)
            return [str(b) for b in data] if isinstance(data, list) else []
        except Exception:
            return []

    def set_bones(self, bone_names: list[str]) -> None:
        unique = list(dict.fromkeys(str(b) for b in bone_names))
        self.bones_json = json.dumps(unique)


class AcmationGroupItem(PropertyGroup):
    uid: StringProperty(name="UID", default="")
    name: StringProperty(name="Group Name", default="Group")
    color: FloatVectorProperty(
        name="Color",
        subtype="COLOR",
        size=3,
        min=0.0,
        max=1.0,
        default=(0.024, 0.714, 0.831),
    )
    expanded: BoolProperty(name="Expanded", default=True)


class AcmationFolderItem(PropertyGroup):
    uid: StringProperty(name="UID", default="")
    name: StringProperty(name="Folder Name", default="Character_01")
    target_armature: StringProperty(name="Linked Armature", default="")
    buttons: CollectionProperty(type=AcmationButtonItem)
    groups: CollectionProperty(type=AcmationGroupItem)


# --- Group helpers -----------------------------------------------------------

def group_index_by_uid(folder: AcmationFolderItem, uid: str) -> int:
    if not uid:
        return -1
    for idx, grp in enumerate(folder.groups):
        if grp.uid == uid:
            return idx
    return -1


def button_group_index(folder: AcmationFolderItem, button_index: int) -> int:
    """Group index of a button, or -1 if loose (or its group no longer exists)."""
    if not (0 <= button_index < len(folder.buttons)):
        return -1
    return group_index_by_uid(folder, folder.buttons[button_index].group_uid)


def buttons_in_group(folder: AcmationFolderItem, group_index: int) -> list[int]:
    """Button indices (collection order) in a group; group_index -1 = loose buttons."""
    return [i for i in range(len(folder.buttons)) if button_group_index(folder, i) == group_index]


def group_bones(folder: AcmationFolderItem, group_index: int) -> list[str]:
    bones: list[str] = []
    for i in buttons_in_group(folder, group_index):
        bones.extend(folder.buttons[i].get_bones())
    return list(dict.fromkeys(bones))


class AcmationSettings(PropertyGroup):
    folders: CollectionProperty(type=AcmationFolderItem)
    active_folder_index: IntProperty(name="Active Folder", default=0, min=0)
    auto_switch_folder: BoolProperty(name="Auto-Switch by Rig", default=True)
    panel_x: IntProperty(name="Panel X", default=24)
    panel_y: IntProperty(name="Panel Y", default=120)
    panel_width: IntProperty(name="Panel Width", default=276, min=160, max=640)
    is_collapsed: BoolProperty(name="Collapsed", default=False)
    picker_collapsed: BoolProperty(name="Picker Window Collapsed", default=False)
    is_visible: BoolProperty(name="Visible", default=True)
    # JSON lists of area keys ("<screen name>|<area index>")
    hidden_views: StringProperty(name="Hidden 3D Views", default="[]")
    picker_areas: StringProperty(name="Picker Window Areas", default="[]")


# --- Per-area visibility -------------------------------------------------------

def area_key(screen, area) -> str:
    if screen is None or area is None:
        return ""
    ptr = area.as_pointer()
    for idx, a in enumerate(screen.areas):
        if a.as_pointer() == ptr:
            return f"{screen.name}|{idx}"
    return ""


def region_area_key(region) -> str:
    """Area key found from a region alone (works in draw handlers and modals alike)."""
    if region is None:
        return ""
    rp = region.as_pointer()
    wm = bpy.context.window_manager
    if wm is None:
        return ""
    for win in wm.windows:
        screen = win.screen
        for idx, a in enumerate(screen.areas):
            for r in a.regions:
                if r.as_pointer() == rp:
                    return f"{screen.name}|{idx}"
    return ""


def _key_list(raw: str) -> list[str]:
    try:
        data = json.loads(raw)
        return [str(k) for k in data] if isinstance(data, list) else []
    except Exception:
        return []


def key_in(settings, prop: str, key: str) -> bool:
    return bool(key) and key in _key_list(getattr(settings, prop))


def set_key(settings, prop: str, key: str, present: bool) -> None:
    if not key:
        return
    keys = _key_list(getattr(settings, prop))
    if present and key not in keys:
        keys.append(key)
    elif not present and key in keys:
        keys.remove(key)
    setattr(settings, prop, json.dumps(keys))


def ensure_default_folder(scene: bpy.types.Scene) -> AcmationFolderItem:
    settings = scene.acmation
    if len(settings.folders) == 0:
        folder = settings.folders.add()
        folder.uid = uuid.uuid4().hex[:8]
        folder.name = "Character_01"
        settings.active_folder_index = 0
    if settings.active_folder_index >= len(settings.folders):
        settings.active_folder_index = max(0, len(settings.folders) - 1)
    return settings.folders[settings.active_folder_index]


def get_active_folder(scene: bpy.types.Scene) -> AcmationFolderItem:
    return ensure_default_folder(scene)


_last_auto_rig_name: str = ""


def sync_folder_to_active_rig(scene: bpy.types.Scene, active_obj: bpy.types.Object | None, force: bool = False) -> bool:
    """Auto-switch active folder when the active Pose Mode armature changes."""
    global _last_auto_rig_name
    settings = scene.acmation
    if not settings.auto_switch_folder:
        return False
    if active_obj is None or active_obj.type != "ARMATURE" or active_obj.mode != "POSE":
        return False
    if not force and active_obj.name == _last_auto_rig_name:
        return False
    _last_auto_rig_name = active_obj.name
    for idx, folder in enumerate(settings.folders):
        if folder.target_armature == active_obj.name:
            if settings.active_folder_index != idx:
                settings.active_folder_index = idx
                return True
            return False
    return False


def export_folder_to_dict(folder: AcmationFolderItem) -> dict:
    return {
        "acmation_preset_version": 1,
        "name": folder.name,
        "target_armature": folder.target_armature,
        "groups": [
            {
                "uid": grp.uid,
                "name": grp.name,
                "color": [round(float(c), 4) for c in grp.color],
                "expanded": bool(grp.expanded),
            }
            for grp in folder.groups
        ],
        "buttons": [
            {
                "name": btn.name,
                "color": [round(float(c), 4) for c in btn.color],
                "glyph": btn.glyph,
                "bones": btn.get_bones(),
                "group": btn.group_uid if group_index_by_uid(folder, btn.group_uid) >= 0 else "",
            }
            for btn in folder.buttons
        ],
    }


def import_folder_from_dict(scene: bpy.types.Scene, data: dict) -> AcmationFolderItem:
    settings = scene.acmation
    folder = settings.folders.add()
    folder.uid = uuid.uuid4().hex[:8]
    folder.name = str(data.get("name", "Imported_Rig"))[:64] or "Imported_Rig"
    folder.target_armature = str(data.get("target_armature", ""))
    uid_map: dict[str, str] = {}
    for gentry in data.get("groups", []) or []:
        if not isinstance(gentry, dict):
            continue
        grp = folder.groups.add()
        grp.uid = uuid.uuid4().hex[:8]
        uid_map[str(gentry.get("uid", ""))] = grp.uid
        grp.name = str(gentry.get("name", "Group"))[:64] or "Group"
        gcol = gentry.get("color", [0.024, 0.714, 0.831])
        if isinstance(gcol, (list, tuple)) and len(gcol) >= 3:
            grp.color = (float(gcol[0]), float(gcol[1]), float(gcol[2]))
        grp.expanded = bool(gentry.get("expanded", True))
    for entry in data.get("buttons", []):
        if not isinstance(entry, dict):
            continue
        btn = folder.buttons.add()
        btn.uid = uuid.uuid4().hex[:8]
        btn.name = str(entry.get("name", "Set"))[:64] or "Set"
        col = entry.get("color", [0.024, 0.714, 0.831])
        if isinstance(col, (list, tuple)) and len(col) >= 3:
            btn.color = (float(col[0]), float(col[1]), float(col[2]))
        btn.glyph = str(entry.get("glyph", "◇")) or "◇"
        bones = entry.get("bones", [])
        btn.set_bones(bones if isinstance(bones, list) else [])
        btn.group_uid = uid_map.get(str(entry.get("group", "")), "")
    settings.active_folder_index = len(settings.folders) - 1
    return folder


# ---------------------------------------------------------------------------
# Auto-save library: every change is mirrored to a JSON file in the add-on's
# user folder, so sets survive without saving the .blend or exporting by hand.
# ---------------------------------------------------------------------------

LIBRARY_FILE = "acmation_library.json"
_restored_rigs: set[str] = set()


def _library_path() -> str:
    try:
        # The extension is the parent package; this module is only a part of it.
        base = bpy.utils.extension_path_user(__package__.rpartition(".")[0], create=True)
    except Exception:
        base = os.path.join(bpy.utils.user_resource("CONFIG"), "acmation")
        os.makedirs(base, exist_ok=True)
    return os.path.join(base, LIBRARY_FILE)


def import_standalone_library() -> None:
    """Copy the sets saved by the old standalone Acmation add-on, if we have none yet."""
    path = _library_path()
    if os.path.exists(path):
        return
    old = glob.glob(os.path.join(
        glob.escape(bpy.utils.user_resource("EXTENSIONS")), ".user", "*", "acmation", LIBRARY_FILE))
    if not old:
        return
    try:
        shutil.copy(max(old, key=os.path.getmtime), path)
    except OSError as exc:
        print(f"[Acmation] Could not import the standalone library: {exc}")


def load_library() -> dict:
    path = _library_path()
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        folders = data.get("folders", {}) if isinstance(data, dict) else {}
        return folders if isinstance(folders, dict) else {}
    except Exception as exc:
        print(f"[Acmation] Could not read library: {exc}")
        return {}


def _write_library(folders: dict) -> None:
    path = _library_path()
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"acmation_library_version": 1, "folders": folders}, f, indent=2)
        os.replace(tmp, path)
    except Exception as exc:
        print(f"[Acmation] Could not write library: {exc}")


def autosave_folder(folder: AcmationFolderItem, old_name: str | None = None) -> None:
    """Store/update one folder in the library (call after any change)."""
    folders = load_library()
    if old_name and old_name != folder.name:
        folders.pop(old_name, None)
    folders[folder.name] = export_folder_to_dict(folder)
    _write_library(folders)


def remove_folder_from_library(name: str) -> None:
    folders = load_library()
    if folders.pop(name, None) is not None:
        _write_library(folders)


def _is_untouched_default(settings: AcmationSettings) -> bool:
    return (
        len(settings.folders) == 1
        and len(settings.folders[0].buttons) == 0
        and not settings.folders[0].target_armature
    )


def restore_for_rig(scene: bpy.types.Scene, rig_name: str) -> int:
    """Bring back library folders linked to `rig_name` that this scene is missing."""
    if not rig_name or rig_name in _restored_rigs:
        return 0
    _restored_rigs.add(rig_name)
    settings = scene.acmation
    existing = {f.name for f in settings.folders}
    if any(f.target_armature == rig_name for f in settings.folders):
        return 0
    added = 0
    for name, data in load_library().items():
        if not isinstance(data, dict) or name in existing:
            continue
        if data.get("target_armature") != rig_name:
            continue
        if _is_untouched_default(settings):
            settings.folders.remove(0)
        import_folder_from_dict(scene, data)
        added += 1
    return added


def restore_all_rigs(scene: bpy.types.Scene) -> int:
    added = 0
    for obj in scene.objects:
        if obj.type == "ARMATURE":
            added += restore_for_rig(scene, obj.name)
    return added


def reset_restore_cache() -> None:
    global _last_auto_rig_name
    _restored_rigs.clear()
    _last_auto_rig_name = ""


def get_selected_pose_bone_names(context: bpy.types.Context) -> list[str]:
    selected = getattr(context, "selected_pose_bones", None) or []
    return [pb.name for pb in selected]


def select_pose_bones(context: bpy.types.Context, bone_names: list[str], extend: bool = False) -> int:
    """Select pose bones by name across pose objects in Pose Mode (Blender 5.0+ PoseBone.select)."""
    target_set = set(bone_names)
    pose_objects = [
        obj for obj in (context.selected_objects or [])
        if obj.type == "ARMATURE" and obj.mode == "POSE"
    ]
    if context.active_object and context.active_object.type == "ARMATURE" and context.active_object.mode == "POSE":
        if context.active_object not in pose_objects:
            pose_objects.append(context.active_object)

    if not pose_objects:
        return 0

    matched_count = 0
    first_matched = None
    active_armature = None

    for obj in pose_objects:
        if not obj.pose:
            continue
        for pb in obj.pose.bones:
            if not extend:
                pb.select = False
            if pb.name in target_set:
                pb.select = True
                matched_count += 1
                if first_matched is None:
                    first_matched = pb.bone
                    active_armature = obj.data

    if first_matched is not None and active_armature is not None:
        active_armature.bones.active = first_matched

    return matched_count


CLASSES = (
    AcmationButtonItem,
    AcmationGroupItem,
    AcmationFolderItem,
    AcmationSettings,
)


def register() -> None:
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.acmation = bpy.props.PointerProperty(type=AcmationSettings)


def unregister() -> None:
    if hasattr(bpy.types.Scene, "acmation"):
        del bpy.types.Scene.acmation
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
