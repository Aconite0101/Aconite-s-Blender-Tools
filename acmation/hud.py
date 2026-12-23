import blf
import bpy
import gpu
from gpu_extras.batch import batch_for_shader

from .properties import (
    button_group_index,
    key_in,
    region_area_key,
    get_active_folder,
    get_selected_pose_bone_names,
    group_bones,
    sync_folder_to_active_rig,
)

# Global draw handler & hit-test cache per region pointer
_draw_handler = None
_picker_draw_handler = None
_hit_regions: dict[int, list[tuple[tuple[float, float, float, float], str, object]]] = {}
_panel_bounds: dict[int, tuple[float, float, float, float]] = {}
_hover_state: dict[int, tuple[str, object] | None] = {}
# Drag state while a button or group header is being dragged:
# {"kind": "button"|"group", "src": int, "target": ("button"|"group", int) | None,
#  "swap": bool, "cursor": (region_ptr, x, y) | None}
_drag_state: dict | None = None


def set_drag_state(
    kind: str | None,
    src: int = -1,
    target: tuple[str, int] | None = None,
    swap: bool = False,
    cursor: tuple[int, float, float] | None = None,
) -> None:
    global _drag_state
    if kind is None:
        _drag_state = None
    else:
        _drag_state = {"kind": kind, "src": src, "target": target, "swap": swap, "cursor": cursor}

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


def _forget_region(region) -> None:
    ptr = region.as_pointer()
    _hit_regions.pop(ptr, None)
    _panel_bounds.pop(ptr, None)


def _draw_callback_view3d() -> None:
    """Floating HUD inside 3D views (unless hidden for that view)."""
    context = bpy.context
    region = context.region
    if region is None or region.type != "WINDOW":
        return
    scene = context.scene
    if context.mode != "POSE" or not hasattr(scene, "acmation"):
        _forget_region(region)
        return
    settings = scene.acmation
    if not settings.is_visible or key_in(settings, "hidden_views", region_area_key(region)):
        _forget_region(region)
        return
    _draw_hud(context, region, picker=False)


def _draw_callback_picker() -> None:
    """Full-size picker inside a dedicated picker window (Text Editor area)."""
    context = bpy.context
    region = context.region
    if region is None or region.type != "WINDOW":
        return
    scene = context.scene
    if not hasattr(scene, "acmation"):
        return
    if not key_in(scene.acmation, "picker_areas", region_area_key(region)):
        return
    if context.mode != "POSE":
        _forget_region(region)
        scale = _ui_scale(context)
        shader = gpu.shader.from_builtin("UNIFORM_COLOR")
        gpu.state.blend_set("ALPHA")
        _draw_rect(shader, 0, 0, region.width, region.height, COL_BG)
        gpu.state.blend_set("NONE")
        _draw_text(0, "ACMATION", int(12 * scale), region.height - int(24 * scale), int(11 * scale), COL_TEXT)
        _draw_text(0, "Enter Pose Mode on a rig to use the picker",
                   int(12 * scale), region.height - int(46 * scale), int(10.5 * scale), COL_TEXT_MUTED)
        return
    _draw_hud(context, region, picker=True)


def _draw_hud(context, region, picker: bool) -> None:
    scene = context.scene
    settings = scene.acmation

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
    panel_w = region.width if picker else int(settings.panel_width * scale)
    collapsed = settings.picker_collapsed if picker else settings.is_collapsed
    logical_w = panel_w / scale

    buttons = folder.buttons
    groups = folder.groups
    num_btns = len(buttons)
    num_groups = len(groups)
    cols = max(1, min(6 if picker else 4, int((logical_w - 20) // 115)))
    ghead_h = int(24 * scale)
    empty_grp_h = int(22 * scale)

    # Build the content rows: loose buttons first, then each group (header + grid)
    members: dict[int, list[int]] = {-1: []}
    for gi in range(num_groups):
        members[gi] = []
    for bi in range(num_btns):
        members.setdefault(button_group_index(folder, bi), []).append(bi)

    def _grid_h(count: int) -> int:
        r = (count + cols - 1) // cols
        return r * btn_h + max(0, r - 1) * btn_gap

    items: list[tuple[str, int, int]] = []  # (kind, group_index, height)
    if members[-1]:
        items.append(("grid", -1, _grid_h(len(members[-1]))))
    for gi in range(num_groups):
        items.append(("ghead", gi, ghead_h))
        if groups[gi].expanded:
            if members[gi]:
                items.append(("grid", gi, _grid_h(len(members[gi]))))
            else:
                items.append(("gempty", gi, empty_grp_h))

    if items:
        content_h = sum(h for _k, _g, h in items) + btn_gap * (len(items) - 1)
    else:
        content_h = int(44 * scale)

    if collapsed:
        body_h = 0
    else:
        body_h = pad + content_h + int(10 * scale) + footer_h + pad

    panel_h = header_h + body_h

    # Clamp panel top-left inside region
    margin = int(8 * scale)
    if picker:
        px, top_y = 0, region.height  # fill the picker window from the top
    else:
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
    if picker:
        _draw_rect(shader, 0, 0, region.width, region.height, COL_BG)
    _draw_rect(shader, px, py, panel_w, panel_h, COL_BG)
    _draw_border(shader, px, py, panel_w, panel_h, COL_BORDER)

    # 2. Header bar
    hy = top_y - header_h
    _draw_rect(shader, px + 1, hy, panel_w - 2, header_h - 1, COL_HEADER)
    if not collapsed:
        _draw_line(shader, px, hy, px + panel_w, hy, COL_DIVIDER)

    # Collapse button (rightmost)
    col_btn_w = int(20 * scale)
    col_btn_h = int(20 * scale)
    col_bx = px + panel_w - pad - col_btn_w
    col_by = hy + (header_h - col_btn_h) * 0.5
    if hover == ("toggle_collapse", None):
        _draw_rect(shader, col_bx, col_by, col_btn_w, col_btn_h, COL_BTN_HOVER)
    col_glyph = "+" if collapsed else "—"
    _draw_text(font_id, col_glyph, col_bx + int(6 * scale), col_by + int(6 * scale), txt_size, COL_TEXT_MUTED)
    hits.append(((col_bx, col_by, col_btn_w, col_btn_h), "toggle_collapse", None))

    right_edge = col_bx
    if not picker:
        # "Hide in this view" button
        hid_bx = col_bx - int(4 * scale) - col_btn_w
        if hover == ("hide_view", None):
            _draw_rect(shader, hid_bx, col_by, col_btn_w, col_btn_h, COL_BTN_HOVER)
        _draw_text(font_id, "✕", hid_bx + int(6 * scale), col_by + int(6 * scale), small_size, COL_TEXT_MUTED)
        hits.append(((hid_bx, col_by, col_btn_w, col_btn_h), "hide_view", None))
        right_edge = hid_bx

    # Folder pill (left of collapse)
    folder_label = _truncate_text(font_id, folder.name, small_size, int(84 * scale)) + " ▾"
    blf.size(font_id, small_size)
    pill_text_w = blf.dimensions(font_id, folder_label)[0]
    pill_w = pill_text_w + int(14 * scale)
    pill_h = int(20 * scale)
    pill_x = right_edge - int(6 * scale) - pill_w
    pill_y = hy + (header_h - pill_h) * 0.5
    pill_border = COL_TEXT_MUTED if hover == ("folder_menu", None) else COL_PILL_BORDER
    _draw_rect(shader, pill_x, pill_y, pill_w, pill_h, COL_PILL_BG)
    _draw_border(shader, pill_x, pill_y, pill_w, pill_h, pill_border)
    _draw_text(font_id, folder_label, pill_x + int(7 * scale), pill_y + int(6 * scale), small_size, COL_TEXT)
    hits.append(((pill_x, pill_y, pill_w, pill_h), "folder_menu", None))

    # Drag grip + Title
    _draw_text(font_id, "::", px + pad, hy + int(11 * scale), small_size, COL_TEXT_DIM)
    _draw_text(font_id, "ACMATION", px + pad + int(14 * scale), hy + int(11 * scale), title_size, COL_TEXT)
    if not picker:
        hits.append(((px, hy, pill_x - px, header_h), "drag_header", None))

    ds = _drag_state
    bar_th = max(2.0, 2.0 * scale)

    def _draw_button(idx: int, bx: float, by: float, col_w: float) -> None:
        btn = buttons[idx]
        btn_bones = set(btn.get_bones())
        is_active = len(btn_bones) > 0 and btn_bones.issubset(selected_bones)
        is_hovered = hover == ("button", idx)
        is_drag_src = ds is not None and ds["kind"] == "button" and ds["src"] == idx
        is_drop = (
            ds is not None and ds["kind"] == "button"
            and ds["target"] == ("button", idx) and ds["src"] != idx
        )
        is_swap_dst = is_drop and ds["swap"]

        bg = COL_BTN_ACTIVE if is_active else (COL_BTN_HOVER if (is_hovered or is_swap_dst) else COL_BTN_BG)
        border = (
            COL_SAVE_HOVER if is_swap_dst
            else (COL_TEXT_DIM if is_drag_src
                  else (COL_BTN_BORDER_ACTIVE if is_active else (COL_TEXT_MUTED if is_hovered else COL_BORDER)))
        )
        _draw_rect(shader, bx, by, col_w, btn_h, bg)
        _draw_border(shader, bx, by, col_w, btn_h, border)

        accent = (btn.color[0], btn.color[1], btn.color[2], 0.45 if is_drag_src else 1.0)
        _draw_rect(shader, bx + 1, by + 1, max(2.0, 2.5 * scale), btn_h - 2, accent)
        glyph = btn.glyph or "◇"
        _draw_text(font_id, glyph, bx + int(9 * scale), by + int(9 * scale), txt_size, accent)
        label = _truncate_text(font_id, btn.name, txt_size, col_w - int(30 * scale))
        _draw_text(font_id, label, bx + int(24 * scale), by + int(9 * scale), txt_size, COL_TEXT_DIM if is_drag_src else COL_TEXT)

        # Re-order: insertion bar on the side where the dragged button will land
        if is_drop and not ds["swap"]:
            half_gap = btn_gap * 0.5
            if ds["src"] < idx:
                ix = bx + col_w + half_gap - bar_th * 0.5
            else:
                ix = bx - half_gap - bar_th * 0.5
            _draw_rect(shader, ix, by - int(2 * scale), bar_th, btn_h + int(4 * scale), COL_SAVE_HOVER)

        hits.append(((bx, by, col_w, btn_h), "button", idx))

    def _draw_group_header(gi: int, y_top: float) -> None:
        grp = groups[gi]
        gx = px + pad
        gw = panel_w - pad * 2
        gy = y_top - ghead_h
        g_bones = set(group_bones(folder, gi))
        is_active = len(g_bones) > 0 and g_bones.issubset(selected_bones)
        is_hovered = hover in (("group_header", gi), ("group_toggle", gi))
        is_src = ds is not None and ds["kind"] == "group" and ds["src"] == gi
        is_btn_drop = ds is not None and ds["kind"] == "button" and ds["target"] == ("group", gi)
        is_grp_swap = (
            ds is not None and ds["kind"] == "group" and ds["swap"]
            and ds["target"] == ("group", gi) and ds["src"] != gi
        )
        highlight = is_btn_drop or is_grp_swap

        bg = COL_BTN_ACTIVE if is_active else (COL_BTN_HOVER if (is_hovered or highlight) else COL_HEADER)
        border = (
            COL_SAVE_HOVER if highlight
            else (COL_TEXT_DIM if is_src
                  else (COL_BTN_BORDER_ACTIVE if is_active else (COL_TEXT_MUTED if is_hovered else COL_BORDER)))
        )
        _draw_rect(shader, gx, gy, gw, ghead_h, bg)
        _draw_border(shader, gx, gy, gw, ghead_h, border)
        accent = (grp.color[0], grp.color[1], grp.color[2], 0.45 if is_src else 1.0)
        _draw_rect(shader, gx + 1, gy + 1, max(3.0, 3.0 * scale), ghead_h - 2, accent)

        arrow_w = int(20 * scale)
        arrow_col = COL_TEXT if hover == ("group_toggle", gi) else COL_TEXT_MUTED
        _draw_text(font_id, "▾" if grp.expanded else "▸", gx + int(9 * scale), gy + int(7 * scale), txt_size, arrow_col)

        count_str = f"({len(members.get(gi, []))})"
        blf.size(font_id, small_size)
        count_w = blf.dimensions(font_id, count_str)[0]
        name_x = gx + int(9 * scale) + arrow_w
        name_max = gw - (name_x - gx) - count_w - int(16 * scale)
        name = _truncate_text(font_id, grp.name, txt_size, name_max)
        _draw_text(font_id, name, name_x, gy + int(7 * scale), txt_size, COL_TEXT_DIM if is_src else COL_TEXT)
        _draw_text(font_id, count_str, gx + gw - count_w - int(8 * scale), gy + int(7 * scale), small_size, COL_TEXT_MUTED)

        hits.append(((gx, gy, gw, ghead_h), "group_header", gi))
        hits.append(((gx, gy, int(9 * scale) + arrow_w, ghead_h), "group_toggle", gi))

    # 3. Body
    if not collapsed:
        # Footer first (bottom): [+ Save ......] [+ Group] [Clear]
        fy = py + pad
        clear_w = int(54 * scale)
        group_w = int(64 * scale)
        save_w = panel_w - (pad * 2) - clear_w - group_w - btn_gap * 2

        save_bg = COL_SAVE_HOVER if hover == ("save_set", None) else COL_SAVE_BG
        _draw_rect(shader, px + pad, fy, save_w, footer_h, save_bg)
        _draw_text(font_id, "+ Save", px + pad + int(10 * scale), fy + int(10 * scale), txt_size, COL_SAVE_TEXT)
        count_str = f"{len(selected_bones):02d}"
        blf.size(font_id, small_size)
        cw = blf.dimensions(font_id, count_str)[0]
        _draw_text(font_id, count_str, px + pad + save_w - cw - int(10 * scale), fy + int(10 * scale), small_size, (0.35, 0.35, 0.40, 1.0))
        hits.append(((px + pad, fy, save_w, footer_h), "save_set", None))

        gbx = px + pad + save_w + btn_gap
        g_bg = COL_BTN_HOVER if hover == ("new_group", None) else COL_BTN_BG
        _draw_rect(shader, gbx, fy, group_w, footer_h, g_bg)
        _draw_border(shader, gbx, fy, group_w, footer_h, COL_BORDER)
        _draw_text(font_id, "+ Folder", gbx + int(9 * scale), fy + int(10 * scale), small_size, COL_TEXT_MUTED)
        hits.append(((gbx, fy, group_w, footer_h), "new_group", None))

        cx = gbx + group_w + btn_gap
        clear_bg = COL_BTN_HOVER if hover == ("clear_selection", None) else COL_BTN_BG
        _draw_rect(shader, cx, fy, clear_w, footer_h, clear_bg)
        _draw_border(shader, cx, fy, clear_w, footer_h, COL_BORDER)
        _draw_text(font_id, "Clear", cx + int(12 * scale), fy + int(10 * scale), small_size, COL_TEXT_MUTED)
        hits.append(((cx, fy, clear_w, footer_h), "clear_selection", None))

        # Divider above footer
        div_y = fy + footer_h + int(6 * scale)
        _draw_line(shader, px + pad, div_y, px + panel_w - pad, div_y, COL_DIVIDER)

        grid_top = hy - pad
        if not items:
            ey = div_y + int(6 * scale)
            eh = grid_top - ey
            _draw_border(shader, px + pad, ey, panel_w - pad * 2, eh, COL_DIVIDER)
            _draw_text(font_id, "Select controllers, click + Save", px + pad + int(14 * scale), ey + eh * 0.45, small_size, COL_TEXT_MUTED)
        else:
            col_w = (panel_w - pad * 2 - btn_gap * (cols - 1)) / cols
            cur_y = grid_top
            block_bottom: dict[int, float] = {}
            for k, (kind, gi, h) in enumerate(items):
                if kind == "grid":
                    for pos, bi in enumerate(members[gi]):
                        r, c = divmod(pos, cols)
                        bx = px + pad + c * (col_w + btn_gap)
                        by = cur_y - (r + 1) * btn_h - r * btn_gap
                        _draw_button(bi, bx, by, col_w)
                elif kind == "ghead":
                    _draw_group_header(gi, cur_y)
                else:  # empty, expanded group: drop zone
                    ex, ey = px + pad + int(12 * scale), cur_y - h
                    ew = panel_w - pad * 2 - int(12 * scale)
                    _draw_border(shader, ex, ey, ew, h, COL_DIVIDER)
                    _draw_text(font_id, "empty · drag buttons here", ex + int(10 * scale), ey + int(7 * scale), small_size, COL_TEXT_DIM)
                    hits.append(((ex, ey, ew, h), "group_header", gi))
                if gi >= 0:
                    block_bottom[gi] = cur_y - h
                cur_y -= h + btn_gap

            # Group re-order indicator: horizontal bar above / below the target group
            if ds is not None and ds["kind"] == "group" and not ds["swap"] and ds["target"] is not None:
                tgi = ds["target"][1]
                if tgi != ds["src"] and tgi in block_bottom:
                    if ds["src"] < tgi:
                        bar_y = block_bottom[tgi] - btn_gap * 0.5
                    else:
                        bar_y = None
                        # top of target header: find its y by re-walking items
                        yy = grid_top
                        for kind, gi, h in items:
                            if kind == "ghead" and gi == tgi:
                                bar_y = yy + btn_gap * 0.5
                                break
                            yy -= h + btn_gap
                    if bar_y is not None:
                        _draw_rect(shader, px + pad, bar_y - bar_th * 0.5, panel_w - pad * 2, bar_th, COL_SAVE_HOVER)

            # Drag ghost following the cursor
            if ds is not None and ds["cursor"] is not None and ds["cursor"][0] == ptr:
                _cp, gx, gy = ds["cursor"]
                ghost = None
                if ds["kind"] == "button" and 0 <= ds["src"] < num_btns:
                    b = buttons[ds["src"]]
                    tgt = ds["target"]
                    if tgt is not None and tgt[0] == "group":
                        hint = "into folder"
                    else:
                        hint = "swap" if ds["swap"] else "move · Ctrl swap"
                    ghost = (b.glyph or "◇", b.name, b.color, hint)
                elif ds["kind"] == "group" and 0 <= ds["src"] < num_groups:
                    g = groups[ds["src"]]
                    hint = "swap" if ds["swap"] else "move · Ctrl swap"
                    ghost = ("▤", g.name, g.color, hint)
                if ghost is not None:
                    g_glyph, g_name, g_col, hint = ghost
                    g_label = _truncate_text(font_id, g_name, txt_size, int(110 * scale))
                    blf.size(font_id, txt_size)
                    lw = blf.dimensions(font_id, g_label)[0]
                    blf.size(font_id, small_size)
                    hw = blf.dimensions(font_id, hint)[0]
                    gw = int(24 * scale) + lw + int(10 * scale) + hw + int(10 * scale)
                    gh = btn_h
                    gx0 = gx + int(12 * scale)
                    gy0 = gy - gh - int(4 * scale)
                    g_accent = (g_col[0], g_col[1], g_col[2], 1.0)
                    _draw_rect(shader, gx0, gy0, gw, gh, (COL_BTN_ACTIVE[0], COL_BTN_ACTIVE[1], COL_BTN_ACTIVE[2], 0.92))
                    _draw_border(shader, gx0, gy0, gw, gh, COL_BTN_BORDER_ACTIVE)
                    _draw_rect(shader, gx0 + 1, gy0 + 1, max(2.0, 2.5 * scale), gh - 2, g_accent)
                    _draw_text(font_id, g_glyph, gx0 + int(9 * scale), gy0 + int(9 * scale), txt_size, g_accent)
                    _draw_text(font_id, g_label, gx0 + int(24 * scale), gy0 + int(9 * scale), txt_size, COL_TEXT)
                    _draw_text(font_id, hint, gx0 + int(24 * scale) + lw + int(10 * scale), gy0 + int(9 * scale), small_size, COL_TEXT_MUTED)

    if not collapsed and not picker:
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
    global _draw_handler, _picker_draw_handler
    if _draw_handler is None:
        _draw_handler = bpy.types.SpaceView3D.draw_handler_add(_draw_callback_view3d, (), "WINDOW", "POST_PIXEL")
    if _picker_draw_handler is None:
        _picker_draw_handler = bpy.types.SpaceTextEditor.draw_handler_add(
            _draw_callback_picker, (), "WINDOW", "POST_PIXEL"
        )


def unregister_draw_handler() -> None:
    global _draw_handler, _picker_draw_handler, _drag_state
    if _draw_handler is not None:
        bpy.types.SpaceView3D.draw_handler_remove(_draw_handler, "WINDOW")
        _draw_handler = None
    if _picker_draw_handler is not None:
        bpy.types.SpaceTextEditor.draw_handler_remove(_picker_draw_handler, "WINDOW")
        _picker_draw_handler = None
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
            if area.type in {"VIEW_3D", "TEXT_EDITOR"}:
                area.tag_redraw()
