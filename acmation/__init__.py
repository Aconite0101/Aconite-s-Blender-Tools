import bpy
from bpy.app.handlers import persistent

from . import hud, operators, properties


@persistent
def _on_load_post(_dummy):
    if hasattr(bpy.context, "scene") and bpy.context.scene and hasattr(bpy.context.scene, "acmation"):
        properties.ensure_default_folder(bpy.context.scene)
    operators.ensure_modal_running()


def register() -> None:
    properties.register()
    operators.register()
    hud.register_draw_handler()
    if _on_load_post not in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.append(_on_load_post)


def unregister() -> None:
    if _on_load_post in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(_on_load_post)
    hud.unregister_draw_handler()
    operators.unregister()
    properties.unregister()


if __name__ == "__main__":
    register()
