# Auto UDIM: design

Status: approved 2026-12-23

## Why
Large areas such as a body need more texture detail than small parts such as hands. Today, islands are sorted into UDIM tiles by hand. This tool lets the user mark islands with a tile and an image size, then places them all at once. Textures are mostly made in Substance Painter, sometimes in Blender. It is for general use, not only VRChat.

## Goals
- An **Aconite** tab in the UV editor sidebar with an **Auto UDIM** panel.
- Mark selected islands with a tile (1001, 1002...) and an image size (8K, 4K, 2K, 1K).
- Auto-place marked islands so each sits fully inside its tile.
- Optionally create a tiled image with every tile at its marked size.

## Non-goals
- Making seams or unwrapping.
- Choosing the tile for the user.
- Different image sizes for islands within one tile.
- Exporting to Substance Painter, or splitting tiles into materials.
- Adding the feature to the old single-file version (`aconite_cleaner.py`).

## Must not happen
- Unmarked islands move.
- An existing image is overwritten.
- A tile's size changes without a message.

## Panel
```
UV Editor > Aconite > Auto UDIM
 Tile [1001]   Size [8K][4K][2K][1K]
 [ Mark Selected Islands ] [ Unmark ]
 ------------------------------------
 1001   4K   3 islands   [select]
 1002   1K   2 islands   [select]
 Unmarked:   1 island    [select]
 ------------------------------------
 Padding [16 px]
 [ ] Allow Rotation
 [ ] Even Out Detail
 [ Auto Place in Tiles ]
 [ Create UDIM Image ]
```

## Behaviour
**Mark**
- Selecting any part of an island marks the whole island.
- Works on every mesh in Edit Mode, with UV sync selection on or off.
- A tile has one size. Marking an existing tile with a new size changes the whole tile and reports it.
- Marks are saved in the .blend file. Marking never moves UVs.

**Auto Place**
- Handles each tile separately, across all meshes in Edit Mode.
- Keeps the islands' relative sizes and scales the group to fit the tile.
- Even Out Detail (off by default) first matches island sizes to their real size on the model.
- Allow Rotation is off by default.
- Padding is in pixels around each island, measured at the tile's own size. Two neighbours are therefore at least twice the padding apart.
- If a tile has too many islands for the padding, a smaller padding is used and reported.
- Stacked islands (same outline in the same place, including mirrored) move as one piece. Islands that only partly overlap are separated.
- Restores the user's selection. One Undo reverts everything.
- Can be run again after marks change.

**Create UDIM Image**
- Makes a new 8-bit tiled image, with each used tile at its marked size.
- Blender starts a tiled image at 1001. If 1001 is unused, it is kept at 1K.
- Always makes a new image.

**Messages** instead of errors: not in Edit Mode, no UV map, nothing selected, nothing marked.

## Approaches
1. **Blender's packer, one tile at a time (chosen).** Fast, tight and little code. No control over the exact spot in a tile.
2. Move only. Keeps a hand-made layout but does not fill the tile.
3. Custom packer. Full control, but much more code and probably worse results.

## Checked in Blender 4.2.0 and 5.3.1
- `uv.pack_islands` packs islands from several meshes together and leaves unselected ones alone.
- With no image open it packed into the 0-1 square, not the wanted tile. The add-on must shift the result into the tile itself, and must check the case where a tiled image is open.
- `merge_overlap=True` also glues together unrelated islands that happen to overlap, such as body and clothes unwrapped separately. So the add-on finds true stacks itself, packs one island per stack with `merge_overlap=False`, and gives the others the same move, scale and rotation.
- `margin_method='FRACTION'` with padding / tile size gives the exact pixel padding at the edge, and twice that between neighbours.
- `image.tile_add` makes tiles of different sizes in one image (tested 4096 and 1024).

## Code
- New file `auto_udim.py`: properties, operators, panel, `register()` and `unregister()`.
- `__init__.py`: call those two functions.
- The mark is an integer face attribute holding the tile number (0 = unmarked). Tile sizes are stored on the scene.
- `blender_manifest.toml`: version 2.1.0, `UV` tag, and exclude `docs/` and tests from the package.
- `README.md`: new section.
- Tests run in background Blender 4.2 and 5.x: marking, size change, packing inside the tile, padding, stacks, partial overlaps, unmarked islands, several meshes and image sizes.

Left to the builder: how close two outlines must be to count as a stack, icons, and message wording.
