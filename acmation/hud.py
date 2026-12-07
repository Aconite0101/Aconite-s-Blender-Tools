import blf
import bpy
import gpu
from gpu_extras.batch import batch_for_shader

from .properties import get_active_folder, get_selected_pose_bone_names, sync_folder_to_active_rig

# Global draw handler & hit-test cache per region pointer
_draw_handler = None
_hit_regions: dict[int, list[tuple[tuple[float, float, float, float], str, object]]] = {}
_panel_bounds: dict[int, tuple[float, float, float, float]] = {}
_hover_state: dict[int, tuple[str, object] | None] = {}
_drag_state: tuple[int, int | None] | None = None


def set_drag_state(source_idx: int | None, target_idx: int | None = None) -> None:
    global _drag_state
    _drag_state = (source_idx, target_idx) if source_idx is not None else None

# Typographic Minimal Palette (RGBA)
COL_BG = (0.078, 0.078, 0.090, 0.94)
COL_HEADER = (0.098, 0.098, 0.114, 0.98)
COL_BORDER = (0.180, 0.180, 0.204, 1.0)
COL_DIVIDER = (0.153, 0.153, 0.173, 1.0)
COL_BTN_BG = (0.102, 0.102, 0.122, 1.0)
COL_BTN_HOVER = (0.137, 0.137, 0.165, 1.0)
COL_BTN_ACTIVE = (0.157, 0.157, 0.188, 1.0)
COL_BTN_BORDER_ACTIVE = (0.831, 0.831, 0.847, 1.0)
COL_SAVE_BG = (0.957, 0.957, 0.961, 1.0)
COL_SAVE_HOVER = (1.0, 1.0, 1.0, 1.0)
COL_SAVE_TEXT = (0.039, 0.039, 0.047, 1.0)
COL_TEXT = (0.92, 0.92, 0.94, 1.0)
COL_TEXT_MUTED = (0.56, 0.56, 0.62, 1.0)
COL_TEXT_DIM = (0.40, 0.40, 0.46, 1.0)
COL_PILL_BG = (0.110, 0.110, 0.130, 1.0)
COL_PILL_BORDER = (0.200, 0.200, 0.230, 1.0)


def _ui_scale(context: bpy.types.Context) -> float:
    return max(0.75, float(context.preferences.system.ui_scale))


def _draw_rect(shader, x: float, y: float, w: float, h: float, color: tuple[float, float, float, float]) -> None:
    verts = ((x, y), (x + w, y), (x + w, y + h), (x, y + h))
    indices = ((0, 1, 2), (0, 2, 3))
    batch = batch_for_shader(shader, "TRIS", {"pos": verts}, indices=indices)
    shader.bind()
    shader.uniform_float("color", color)
    batch.draw(shader)


def _draw_border(shader, x: float, y: float, w: float, h: float, color: tuple[float, float, float, float]) -> None:
    verts = ((x, y), (x + w, y), (x + w, y + h), (x, y + h), (x, y))
    batch = batch_for_shader(shader, "LINE_STRIP", {"pos": verts})
    shader.bind()
    shader.uniform_float("color", color)
    batch.draw(shader)


def _draw_line(shader, x1: float, y1: float, x2: float, y2: float, color: tuple[float, float, float, float]) -> None:
    batch = batch_for_shader(shader, "LINE_STRIP", {"pos": ((x1, y1), (x2, y2))})
    shader.bind()
    shader.uniform_float("color", color)
    batch.draw(shader)


def _draw_text(font_id: int, text: str, x: float, y: float, size: int, color: tuple[float, float, float, float]) -> None:
    blf.size(font_id, size)
    blf.color(font_id, *color)
    blf.position(font_id, x, y, 0)
    blf.draw(font_id, text)


def _truncate_text(font_id: int, text: str, size: int, max_width: float) -> str:
    blf.size(font_id, size)
    if blf.dimensions(font_id, text)[0] <= max_width:
        return text
    ellipsis = "…"
    trimmed = text
    while len(trimmed) > 1 and blf.dimensions(font_id, trimmed + ellipsis)[0] > max_width:
        trimmed = trimmed[:-1]
    return trimmed + ellipsis


def _point_in_rect(px: float, py: float, rect: tuple[float, float, float, float]) -> bool:
    x, y, w, h = rect
    return x <= px <= x + w and y <= py <= y + h


def hit_test(region: bpy.types.Region, mx: float, my: float) -> tuple[str | None, object]:
    ptr = region.as_pointer()
    for rect, action, payload in reversed(_hit_regions.get(ptr, [])):
        if _point_in_rect(mx, my, rect):
            return action, payload
    bounds = _panel_bounds.get(ptr)
    if bounds and _point_in_rect(mx, my, bounds):
        return "panel_bg", None
    return None, None


def set_hover(region: bpy.types.Region, mx: float, my: float) -> bool:
    ptr = region.as_pointer()
    action, payload = hit_test(region, mx, my)
    new_hover = (action, payload) if action is not None else None
    changed = _hover_state.get(ptr) != new_hover
    _hover_state[ptr] = new_hover
    return changed


def _draw_callback() -> None:
    context = bpy.context
    if context.mode != "POSE":
        return

    region = context.region
    if region is None or region.type != "WINDOW":
        return

    scene = context.scene
    if not hasattr(scene, "acmation"):
        return

    settings = scene.acmation
    if not settings.is_visible:
        ptr = region.as_pointer()
        _hit_regions.pop(ptr, None)
        _panel_bounds.pop(ptr, None)
        return

    sync_folder_to_active_rig(scene, context.active_object)
    folder = get_active_folder(scene)
    selected_bones = set(get_selected_pose_bone_names(context))
    scale = _ui_scale(context)
    ptr = region.as_pointer()
    hover = _hover_state.get(ptr)

    # Layout metrics (Typographic Minimal)
    pad = int(10 * scale)
    header_h = int(32 * scale)
    btn_h = int(28 * scale)
    btn_gap = int(6 * scale)
    footer_h = int(30 * scale)
    panel_w = int(settings.panel_width * scale)

    buttons = folder.buttons
    num_btns = len(buttons)
    cols = max(1, min(4, int((settings.panel_width - 20) // 115)))
    rows = (num_btns + cols - 1) // cols if num_btns > 0 else 0

    if settings.is_collapsed:
        body_h = 0
    elif num_btns == 0:
        body_h = pad + int(44 * scale) + int(10 * scale) + footer_h + pad
    else:
        grid_h = rows * btn_h + max(0, rows - 1) * btn_gap
        body_h = pad + grid_h + int(10 * scale) + footer_h + pad

    panel_h = header_h + body_h

    # Clamp panel top-left inside region
    margin = int(8 * scale)
    px = max(margin, min(region.width - panel_w - margin, int(settings.panel_x)))
    top_y = max(panel_h + margin, min(region.height - margin, int(settings.panel_y)))
    py = top_y - panel_h

    hits: list[tuple[tuple[float, float, float, float], str, object]] = []
    _panel_bounds[ptr] = (px, py, panel_w, panel_h)

    shader = gpu.shader.from_builtin("UNIFORM_COLOR")
    gpu.state.blend_set("ALPHA")
    gpu.state.line_width_set(1.0)

    font_id = 0
    txt_size = int(11.5 * scale)
    title_size = int(11 * scale)
    small_size = int(10.5 * scale)

    # 1. Panel background & outer hairline border
    _draw_rect(shader, px, py, panel_w, panel_h, COL_BG)
    _draw_border(shader, px, py, panel_w, panel_h, COL_BORDER)

    # 2. Header bar
    hy = top_y - header_h
    _draw_rect(shader, px + 1, hy, panel_w - 2, header_h - 1, COL_HEADER)
    if not settings.is_collapsed:
        _draw_line(shader, px, hy, px + panel_w, hy, COL_DIVIDER)

    # Collapse button (rightmost)
    col_btn_w = int(20 * scale)
    col_btn_h = int(20 * scale)
    col_bx = px + panel_w - pad - col_btn_w
    col_by = hy + (header_h - col_btn_h) * 0.5
    if hover == ("toggle_collapse", None):
        _draw_rect(shader, col_bx, col_by, col_btn_w, col_btn_h, COL_BTN_HOVER)
    col_glyph = "+" if settings.is_collapsed else "—"
    _draw_text(font_id, col_glyph, col_bx + int(6 * scale), col_by + int(6 * scale), txt_size, COL_TEXT_MUTED)
    hits.append(((col_bx, col_by, col_btn_w, col_btn_h), "toggle_collapse", None))

    # Folder pill (left of collapse)
    folder_label = _truncate_text(font_id, folder.name, small_size, int(84 * scale)) + " ▾"
    blf.size(font_id, small_size)
    pill_text_w = blf.dimensions(font_id, folder_label)[0]
    pill_w = pill_text_w + int(14 * scale)
    pill_h = int(20 * scale)
    pill_x = col_bx - int(6 * scale) - pill_w
    pill_y = hy + (header_h - pill_h) * 0.5
    pill_border = COL_TEXT_MUTED if hover == ("folder_menu", None) else COL_PILL_BORDER
    _draw_rect(shader, pill_x, pill_y, pill_w, pill_h, COL_PILL_BG)
    _draw_border(shader, pill_x, pill_y, pill_w, pill_h, pill_border)
    _draw_text(font_id, folder_label, pill_x + int(7 * scale), pill_y + int(6 * scale), small_size, COL_TEXT)
    hits.append(((pill_x, pill_y, pill_w, pill_h), "folder_menu", None))

    # Drag grip + Title
    _draw_text(font_id, "::", px + pad, hy + int(11 * scale), small_size, COL_TEXT_DIM)
    _draw_text(font_id, "ACMATION", px + pad + int(14 * scale), hy + int(11 * scale), title_size, COL_TEXT)
    hits.append(((px, hy, pill_x - px, header_h), "drag_header", None))

    # 3. Body
    if not settings.is_collapsed:
        # Footer first (bottom)
        fy = py + pad
        clear_w = int(54 * scale)
        save_w = panel_w - (pad * 2) - clear_w - btn_gap

        # + Save button (inverted crisp white/dark)
        save_bg = COL_SAVE_HOVER if hover == ("save_set", None) else COL_SAVE_BG
        _draw_rect(shader, px + pad, fy, save_w, footer_h, save_bg)
        _draw_text(font_id, "+ Save", px + pad + int(10 * scale), fy + int(10 * scale), txt_size, COL_SAVE_TEXT)
        count_str = f"{len(selected_bones):02d}"
        blf.size(font_id, small_size)
        cw = blf.dimensions(font_id, count_str)[0]
        _draw_text(font_id, count_str, px + pad + save_w - cw - int(10 * scale), fy + int(10 * scale), small_size, (0.35, 0.35, 0.40, 1.0))
        hits.append(((px + pad, fy, save_w, footer_h), "save_set", None))

        # Clear button
        cx = px + pad + save_w + btn_gap
        clear_bg = COL_BTN_HOVER if hover == ("clear_selection", None) else COL_BTN_BG
        _draw_rect(shader, cx, fy, clear_w, footer_h, clear_bg)
        _draw_border(shader, cx, fy, clear_w, footer_h, COL_BORDER)
        _draw_text(font_id, "Clear", cx + int(12 * scale), fy + int(10 * scale), small_size, COL_TEXT_MUTED)
        hits.append(((cx, fy, clear_w, footer_h), "clear_selection", None))

        # Divider above footer
        div_y = fy + footer_h + int(6 * scale)
        _draw_line(shader, px + pad, div_y, px + panel_w - pad, div_y, COL_DIVIDER)

        # Selection Set Buttons or Empty State
        grid_top = hy - pad
        if num_btns == 0:
            ey = div_y + int(6 * scale)
            eh = grid_top - ey
            _draw_border(shader, px + pad, ey, panel_w - pad * 2, eh, COL_DIVIDER)
            _draw_text(font_id, "Select controllers, click + Save", px + pad + int(14 * scale), ey + eh * 0.45, small_size, COL_TEXT_MUTED)
        else:
            col_w = (panel_w - pad * 2 - btn_gap) / cols
            for idx, btn in enumerate(buttons):
                r = idx // cols
                c = idx % cols
                bx = px + pad + c * (col_w + btn_gap)
                by = grid_top - (r + 1) * btn_h - r * btn_gap

                btn_bones = set(btn.get_bones())
                is_active = len(btn_bones) > 0 and btn_bones.issubset(selected_bones)
                is_hovered = hover == ("button", idx)
                is_drag_src = _drag_state is not None and _drag_state[0] == idx
                is_drag_dst = _drag_state is not None and _drag_state[1] == idx and _drag_state[0] != idx

                bg = COL_BTN_ACTIVE if is_active else (COL_BTN_HOVER if (is_hovered or is_drag_dst) else COL_BTN_BG)
                border = (
                    COL_SAVE_HOVER if is_drag_dst
                    else (COL_TEXT_DIM if is_drag_src
                          else (COL_BTN_BORDER_ACTIVE if is_active else (COL_TEXT_MUTED if is_hovered else COL_BORDER)))
                )

                _draw_rect(shader, bx, by, col_w, btn_h, bg)
                _draw_border(shader, bx, by, col_w, btn_h, border)

                accent = (btn.color[0], btn.color[1], btn.color[2], 0.45 if is_drag_src else 1.0)
                # Left accent bar (2px)
                _draw_rect(shader, bx + 1, by + 1, max(2.0, 2.5 * scale), btn_h - 2, accent)

                # Glyph + Name
                glyph = btn.glyph or "◇"
                _draw_text(font_id, glyph, bx + int(9 * scale), by + int(9 * scale), txt_size, accent)
                label = _truncate_text(font_id, btn.name, txt_size, col_w - int(30 * scale))
                _draw_text(font_id, label, bx + int(24 * scale), by + int(9 * scale), txt_size, COL_TEXT_DIM if is_drag_src else COL_TEXT)

                hits.append(((bx, by, col_w, btn_h), "button", idx))

        # Bottom-right resize handle
        rh = int(12 * scale)
        rx1 = px + panel_w - rh
        ry1 = py
        rcol = COL_TEXT if hover == ("resize_handle", None) else COL_TEXT_DIM
        _draw_line(shader, px + panel_w - int(8 * scale), py + int(2 * scale), px + panel_w - int(2 * scale), py + int(8 * scale), rcol)
        _draw_line(shader, px + panel_w - int(5 * scale), py + int(2 * scale), px + panel_w - int(2 * scale), py + int(5 * scale), rcol)
        hits.append(((rx1, ry1, rh, rh), "resize_handle", None))

    gpu.state.blend_set("NONE")
    _hit_regions[ptr] = hits


def register_draw_handler() -> None:
    global _draw_handler
    if _draw_handler is None:
        _draw_handler = bpy.types.SpaceView3D.draw_handler_add(_draw_callback, (), "WINDOW", "POST_PIXEL")


def unregister_draw_handler() -> None:
    global _draw_handler
    if _draw_handler is not None:
        bpy.types.SpaceView3D.draw_handler_remove(_draw_handler, "WINDOW")
        _draw_handler = None
    _hit_regions.clear()
    _panel_bounds.clear()
    _hover_state.clear()
    _drag_state = None


def tag_redraw_view3d() -> None:
    wm = bpy.context.window_manager
    if wm is None:
        return
    for win in wm.windows:
        for area in win.screen.areas:
            if area.type == "VIEW_3D":
                area.tag_redraw()
