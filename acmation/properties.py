import json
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

    def get_bones(self) -> list[str]:
        try:
            data = json.loads(self.bones_json)
            return [str(b) for b in data] if isinstance(data, list) else []
        except Exception:
            return []

    def set_bones(self, bone_names: list[str]) -> None:
        unique = list(dict.fromkeys(str(b) for b in bone_names))
        self.bones_json = json.dumps(unique)


class AcmationFolderItem(PropertyGroup):
    uid: StringProperty(name="UID", default="")
    name: StringProperty(name="Folder Name", default="Character_01")
    target_armature: StringProperty(name="Linked Armature", default="")
    buttons: CollectionProperty(type=AcmationButtonItem)


class AcmationSettings(PropertyGroup):
    folders: CollectionProperty(type=AcmationFolderItem)
    active_folder_index: IntProperty(name="Active Folder", default=0, min=0)
    auto_switch_folder: BoolProperty(name="Auto-Switch by Rig", default=True)
    panel_x: IntProperty(name="Panel X", default=24)
    panel_y: IntProperty(name="Panel Y", default=120)
    panel_width: IntProperty(name="Panel Width", default=276, min=160, max=640)
    is_collapsed: BoolProperty(name="Collapsed", default=False)
    is_visible: BoolProperty(name="Visible", default=True)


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
        "buttons": [
            {
                "name": btn.name,
                "color": [round(float(c), 4) for c in btn.color],
                "glyph": btn.glyph,
                "bones": btn.get_bones(),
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
    settings.active_folder_index = len(settings.folders) - 1
    return folder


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
