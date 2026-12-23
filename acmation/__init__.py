import importlib

import bpy
from bpy.app.handlers import persistent

from . import properties, hud, operators

# Disabling/enabling an extension only re-imports this file; reload the
# submodules too so code changes apply without restarting Blender.
for _mod in (properties, hud, operators):
    importlib.reload(_mod)


@persistent
def _on_load_pre(_dummy):
    # Loading a file removes the running HUD modal; let it be restarted.
    operators.reset_modal_state()


@persistent
def _on_load_post(_dummy):
    operators.reset_modal_state()
    properties.reset_restore_cache()
    scene = getattr(bpy.context, "scene", None)
    if scene is not None and hasattr(scene, "acmation"):
        properties.ensure_default_folder(scene)
        properties.restore_all_rigs(scene)
    operators.ensure_modal_running()


def _remove_handlers() -> None:
    # Remove by name too, so handlers left by an older loaded copy are cleared.
    for handlers, name in ((bpy.app.handlers.load_pre, "_on_load_pre"),
                           (bpy.app.handlers.load_post, "_on_load_post")):
        for fn in list(handlers):
            if getattr(fn, "__name__", "") == name and getattr(fn, "__module__", "") == __name__:
                handlers.remove(fn)


def register() -> None:
    properties.import_standalone_library()
    properties.register()
    operators.register()
    hud.register_draw_handler()
    _remove_handlers()
    bpy.app.handlers.load_pre.append(_on_load_pre)
    bpy.app.handlers.load_post.append(_on_load_post)


def unregister() -> None:
    _remove_handlers()
    hud.unregister_draw_handler()
    operators.unregister()
    properties.unregister()

