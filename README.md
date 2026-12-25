A quality-of-life Blender addon for cleaning up mesh data after common rigging workflows — shape key filtering, bone cleanup, and finger weight isolation, all from a tidy N-panel sidebar.

---

## Features

### Shape Key Cleaner
Clean up shape keys after using **Mesh Data Transfer** from a character body to clothing. Instead of manually hunting through a long list of blendshapes, just tick what you want to keep and delete the rest in one click.

- **Preset toggles** — one-click checkboxes for `Breast`, `Nipple`, and `Corset`
- **Extra keyword field** — type any additional keywords (comma-separated) like `body, hip, small`
- **Case-insensitive substring match** — `breast` will match `Breasts_big`, `Breasts_small`, `BreastsLarge`, etc.
- `Basis` is always protected and will never be deleted

### Model Cleaner
- **Clean Unused Bones** — removes zero-weight bones from the armature while safely keeping Breast bones and all parent chains intact
- **Join Meshes by Material** — select many meshes; each set of meshes using the same materials becomes one object. Meshes with no material are left alone

### Weight Cleaner
**By Finger**
- Select which finger and side (Left / Right) you want to keep
- In Edit Mode with vertices selected, removes all other finger weights from those verts
- Auto-scans to confirm the target vertex group exists before making any changes

**By Name**
- Type part of a vertex group name (like `FrontHair`, or several: `FrontHair, BackHair`) to remove the weights of every matching group at once
- Edit Mode cleans the selected vertices; Object Mode cleans all vertices of every selected mesh
- Shows the matching groups before you click. Locked groups are skipped, and the groups themselves are never deleted
- **Normalize After** scales the remaining bone weights back to a total of 1.0

### Auto UDIM (UV Editor)
- Mark UV islands with a UDIM tile (`1001`, `1002`, ...) and an image size (`8K`, `4K`, `2K`, `1K`)
- **Auto Place in Tiles** packs every marked island into its tile, keeping your proportions and any stacked islands
- **Create UDIM Image** makes one tiled image with each tile at its own size
- Blender 4.2+ only

### Quick Screenshot
- Copies the current 3D viewport to the clipboard in one click — no camera or render setup needed
- **Wireframe** option draws clean mesh edges over the model, without the grid and icons
- Optionally include overlays, or also save a PNG to a folder (default: `Pictures/Blender Screenshots`)
- Looking through a camera uses the scene's render resolution; otherwise the image matches the viewport size
- Right-click the button → **Assign Shortcut** to give it a hotkey

### Acmation (Blender 5.0+, extension only)
- Floating Pose Mode picker: save bone selections as buttons, grouped by folder and character
- Open it from **Aconite → Acmation** or the **Pose** menu
- Replaces the separate Acmation add-on. Disable the old one and restart Blender; your saved sets are copied over automatically

### Render Alerts
- Plays a notification sound when rendering completes
- Accessible from both **Aconite → Render Alerts** and **Properties → Render → Render Notifications**
  
<img width="220" height="409" alt="Screenshot 2026-04-01 164051" src="https://github.com/user-attachments/assets/b485d7b5-07f9-40b5-b27a-eafc480f5378" />

---

## Installation & Auto-Updates

### Blender 4.2+ (Recommended — Auto-Update via Extensions)

1. In your GitHub repo settings, go to **Settings → Pages** and set **Source** to **GitHub Actions**.
2. Push to `main` (or push a tag like `v2.0.0`) — the workflow will build the extension `.zip` and publish `index.json` to GitHub Pages.
3. In Blender, go to **Edit → Preferences → Get Extensions**.
4. Click **Repositories (`+`) → Add Remote Repository**, paste the repository index URL:
   ```
   https://aconite0101.github.io/Aconite-s-Blender-Tools/index.json
   ```
5. Enable **Check for Updates on Startup**, then search for **Aconite's Blender Tools** and click **Install**.
6. Whenever you bump `version` in `blender_manifest.toml` and push, Blender will automatically offer an **Update** button.

### Blender 3.0 – 4.1 (Legacy Single-File Install)

1. Download `aconite_cleaner.py`
2. In Blender, go to **Edit → Preferences → Add-ons → Install**
3. Select the downloaded `.py` file
4. Enable the addon by ticking the checkbox next to **"Aconite's Blender Tools"**
5. Open the N-panel in the 3D Viewport (`N` key) and look for the **Aconite** tab

**Blender version:** 4.2.0+ (Extensions) / 3.0.0+ (legacy `.py`)

---

## Usage

### Cleaning shape keys after Mesh Data Transfer

This is the main use case the addon was built for. When you transfer shape keys from a body mesh to a clothing mesh, the cloth ends up with every single blendshape — including ones that have no effect on it. This tool lets you strip those down fast.

1. Select your clothing mesh
2. Go to the **Aconite** tab in the N-panel
3. Under **Shape Key Cleaner**, tick the keywords you want to keep (e.g. `Breast`, `Corset`)
4. Optionally type extra keywords in the text field
5. Click **Delete Non-matching Shape Keys**

### Cleaning finger weights

Useful when painting weights on gloves or sleeve cuffs that only need one finger's influence.

1. In **Edit Mode**, select the vertices you want to clean
2. Under **Weight Cleaner → By Finger**, choose the finger and side
3. Click **Keep This Finger Only**

### Removing weights by group name

1. Select one or more meshes, or select vertices in **Edit Mode**
2. Under **Weight Cleaner → By Name**, type part of the group name and check the list of matches
3. Lock any vertex group you want to protect
4. Click the **Remove from ...** button

### Placing UV islands in UDIM tiles

1. Unwrap your mesh, stay in **Edit Mode**, and open the **Aconite** tab in the UV Editor's N-panel
2. Select one or more islands, choose **Tile** and **Size**, then click **Mark Selected Islands**
3. Repeat for the other islands. Selecting any part of an island marks all of it
4. Click **Auto Place in Tiles**. Unmarked islands stay where they are
5. Optional: click **Create UDIM Image**, or export to Substance Painter with UV Tiles turned on

All islands in a tile share its size. Marking a tile with a new size changes the whole tile. If the island counts look old after you change seams or UVs, click the refresh button.

---

## Panels

| Panel | Location |
|---|---|
| Shape Key Cleaner | Aconite → Shape Key Cleaner |
| Model & Bone Cleaner | Aconite → Model & Bone Cleaner |
| Weight Cleaner | Aconite → Weight Cleaner |
| Auto UDIM | UV Editor → Aconite → Auto UDIM |
| Quick Screenshot | Aconite → Quick Screenshot |
| Acmation | Aconite → Acmation |
| Render Alerts | Aconite → Render Alerts / Properties → Render |

---

Built for personal VRChat / VRM rigging workflows.
