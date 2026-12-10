# SeamBlend

One-click soft fade across the seams between materials in Blender 5.3+.

Where two materials meet on a mesh you usually get a hard, CG-looking line. SeamBlend
turns every such seam into a smooth cross-fade, without touching how your materials look
anywhere else.

## Install
Drag this link into Blender 5.3+ (you get update notifications too):
[SeamBlend 0.3.3-alpha](https://github.com/hassanziah-byte/seamblend/releases/download/v0.3.3-alpha/seamblend-0.3.3-alpha.zip?repository=https%3A%2F%2Fgithub.com%2Fhassanziah-byte%2Fseamblend%2Freleases%2Flatest%2Fdownload%2Findex.json&blender_version_min=5.3.0)

Or download `seamblend-<version>.zip` from
[Releases](https://github.com/hassanziah-byte/seamblend/releases) and use
*Edit › Preferences › Get Extensions › Install from Disk*.

## Use
1. Select one or more objects.
2. **3D View › N panel › SeamBlend › Blend Seams.**

Tweak it on the **SeamBlend** modifier (or in the N panel, which shows every blended object):

| Setting | What it does |
|---|---|
| **Fade Width** | Total width of the transition, in real units, centred on the seam |
| **Softness** | 0 = even fade, 1 = very soft start and end |
| *per seam* **Width** | Own width for that seam (0 = use Fade Width) |
| *per seam* **Shift** | Moves the fade toward one material or the other |

- Turn a seam on/off with its checkbox in the N panel. Glass/transmission materials are off by
  default (they are layers, not paint).
- The modifier's eye/camera icons, the per-object checkbox and the panel-header master switch
  hide the effect; hidden = your original materials exactly.
- **Remove** (X) deletes everything SeamBlend added. Deleting the `SeamBlend` modifier (or the
  object) by hand does the same: the materials go back to their own nodes automatically.
- **Keep UV Boundaries** appears when a Subdivision uses UV Smooth = All, which bends
  brushed/anisotropic textures into arcs near UV seams.

## How it works
- A `SeamBlend` Geometry Nodes modifier (pinned last) measures each point's distance to every
  material seam on the final evaluated mesh (after Subdivision, Mirror, Curve, …), so widths
  are real millimetres regardless of topology. It stores a per-seam weight that is exactly 0.5
  on the seam.
- Each material's look is copied once into a shared node group, `SeamBlend Look · <material>`.
  A blended material only gains 3 nodes per seam (that group, an Attribute, a Mix Shader). All
  added nodes are tagged; your own nodes are never edited. Objects without the weight render
  the original material, so shared materials stay safe.

## Known limits
- Inside the fade band the neighbour's copy uses the host faces' UVs, so UV-driven patterns
  may shift slightly there.
- A modifier after Subdivision disables GPU subdivision for that object (slower viewport on
  high levels).
- Displacement is not blended.

## Development
- Tests: `./run_blender.sh tests/verify_blend.py` (isolated Blender profile; set `BLENDER_EXE`).
- Release: `./release.sh`, then attach `dist/seamblend-<version>.zip` and `dist/index.json`
  to the GitHub release.

## License
GPL-3.0-or-later
