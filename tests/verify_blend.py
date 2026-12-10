"""Headless check: two-material grid -> SeamBlend -> attribute continuity,
node injection, removal restores originals. Run: ./run_blender.sh tests/verify_blend.py"""
import os, sys, importlib.util, bpy
root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "extension")
spec = importlib.util.spec_from_file_location("seamblend", os.path.join(root, "__init__.py"),
                                              submodule_search_locations=[root])
sb = importlib.util.module_from_spec(spec); sys.modules["seamblend"] = sb; spec.loader.exec_module(sb)
sb.register()
from seamblend import core

def setin(o, name, val):
    assert core.set_input(o.modifiers[core.MOD_NAME], name, val), name
    o.update_tag()

def getin(o, name):
    return core.get_input(o.modifiers[core.MOD_NAME], name)

fails = []
def check(c, msg):
    print(("PASS " if c else "FAIL ") + msg)
    if not c: fails.append(msg)

bpy.ops.wm.read_homefile(use_empty=True)
bpy.ops.mesh.primitive_grid_add(x_subdivisions=10, y_subdivisions=4, size=0.01)
obj = bpy.context.active_object
def mk(name, col, ramp=False):
    m = bpy.data.materials.new(name); m.use_nodes = True
    nt = m.node_tree; p = nt.nodes["Principled BSDF"]; p.inputs["Base Color"].default_value = col
    if ramp:
        r = nt.nodes.new("ShaderNodeValToRGB"); r.color_ramp.elements.new(0.3).color = (0, 1, 0, 1)
        nz = nt.nodes.new("ShaderNodeTexNoise"); nt.links.new(nz.outputs[0], r.inputs[0])
        nt.links.new(r.outputs[0], p.inputs["Base Color"])
    return m
A = mk("Mat A", (1, 0, 0, 1), ramp=True); B = mk("Mat B", (0, 0, 1, 1)); C = mk("Glass", (1,1,1,1))
C.node_tree.nodes["Principled BSDF"].inputs["Transmission Weight"].default_value = 1.0
for m in (A, B, C): obj.data.materials.append(m)
for p in obj.data.polygons:
    x = p.center.x
    p.material_index = 0 if x < 0 else 1
    if x > 0.004: p.material_index = 2
obj.modifiers.new("Subdivision", "SUBSURF").levels = 2
bpy.ops.object.select_all(action="SELECT"); bpy.context.view_layer.objects.active = obj

bpy.ops.seamblend.blend()
st = obj.seamblend
check(len(st.pairs) == 2, f"two pairs detected ({[(p.slot_a,p.slot_b) for p in st.pairs]})")
glass = [p for p in st.pairs if 2 in (p.slot_a, p.slot_b)]
check(glass and not glass[0].enabled, "glass pair disabled by default")
check(obj.modifiers[-1].name == core.MOD_NAME, "modifier is last")

dg = bpy.context.evaluated_depsgraph_get(); ev = obj.evaluated_get(dg); me = ev.to_mesh()
nAB, nBA = core.attr_name(A, B), core.attr_name(B, A)
ab = me.attributes.get(nAB); ba = me.attributes.get(nBA)
check(ab is not None and ba is not None, "attributes stored")
setin(obj, "Fade Width", 0.001); w = 0.001
dg = bpy.context.evaluated_depsgraph_get(); ev = obj.evaluated_get(dg); me = ev.to_mesh(); ab = me.attributes.get(nAB); ba = me.attributes.get(nBA)
seam = [(v.co.x, ab.data[v.index].value, ba.data[v.index].value) for v in me.vertices]
at0 = [t for x, t, u in seam if abs(x) < 1e-7]
check(at0 and all(abs(t - 0.5) < 0.02 for t in at0), f"0.5 on the seam ({at0[:3]})")
farA = [t for x, t, u in seam if x < -w]
check(all(t < 1e-4 for t in farA), "A side beyond width shows pure A")
nearA = [t for x, t, u in seam if -w/2 + 1e-6 < x < -1e-7]
check(nearA and all(0 < t < 0.5 for t in nearA), "A side inside width partially B")
farB = [u for x, t, u in seam if w < x < 0.004]
check(farB and all(u < 1e-4 for u in farB), "B side beyond width shows pure B")
ev.to_mesh_clear()

def tagged(m): return [n for n in m.node_tree.nodes if n.get(core.TAG)]
check(tagged(A) and tagged(B), "nodes injected into A and B")
check(not tagged(C), "glass untouched")
outA = A.node_tree.nodes["Material Output"].inputs["Surface"].links[0].from_node
check(outA.bl_idname == "ShaderNodeMixShader", "A output via mix")
ramps = [n for g in tagged(B) if g.bl_idname == "ShaderNodeGroup" for n in g.node_tree.nodes if n.bl_idname == "ShaderNodeValToRGB"]
check(ramps and len(ramps[0].color_ramp.elements) == 3, "ramp copied with its stops")

# width edit -> wider fade
setin(obj, "Fade Width", 0.002)
dg = bpy.context.evaluated_depsgraph_get(); me = obj.evaluated_get(dg).to_mesh()
ab = me.attributes[nAB]
check(any(0 < ab.data[v.index].value < 0.5 for v in me.vertices if -0.001 < v.co.x < -0.0006), "width change applies")
obj.evaluated_get(dg).to_mesh_clear()

# re-blend idempotent
bpy.ops.seamblend.blend()
check(len(tagged(A)) == len(set(n.name for n in tagged(A))) and
      sum(1 for n in tagged(A) if n.bl_idname == "ShaderNodeMixShader") == 1, "re-blend doesn't stack")

bpy.ops.seamblend.remove()
check(not tagged(A) and not tagged(B), "remove strips nodes")
check(A.node_tree.nodes["Material Output"].inputs["Surface"].links[0].from_node.name == "Principled BSDF", "A original relinked")
check(core.MOD_NAME not in obj.modifiers, "modifier removed")
print("RESULT", "OK" if not fails else f"{len(fails)} FAIL")

# ---- 0.2: toggles + falloff ----
bpy.ops.object.select_all(action="SELECT"); bpy.context.view_layer.objects.active = obj
bpy.ops.seamblend.blend()
mod = obj.modifiers[core.MOD_NAME]
obj.seamblend.enabled = False
check(not mod.show_viewport and not mod.show_render, "object toggle hides modifier")
dg = bpy.context.evaluated_depsgraph_get(); me = obj.evaluated_get(dg).to_mesh()
check(me.attributes.get(nAB) is None, "off -> no attribute -> original look")
obj.evaluated_get(dg).to_mesh_clear()
obj.seamblend.enabled = True
check(mod.show_viewport, "object toggle shows modifier")
bpy.context.scene.seamblend_enabled = False
check(not mod.show_viewport, "master switch hides")
bpy.context.scene.seamblend_enabled = True
check(mod.show_viewport, "master switch shows")
setin(obj, "Fade Width", 0.001)
obj.seamblend.pairs[0].enabled = False; obj.seamblend.pairs[0].enabled = True
check(abs(getin(obj, "Fade Width") - 0.001) < 1e-9, "values survive rebuild")
setin(obj, "Softness", 0.0)
pl = core.pair_label(A, B)
check(core.mod_input(mod, pl + "/Shift")[0] is not None, "per-seam inputs on modifier")
check(not mod.show_manage_panel and not mod.show_group_selector, "internal panels hidden")
dg = bpy.context.evaluated_depsgraph_get(); me = obj.evaluated_get(dg).to_mesh()
ab = me.attributes[nAB]; w = getin(obj, "Fade Width")
lin = [ab.data[v.index].value for v in me.vertices if abs(v.co.x + w/4) < 1e-6]
check(lin and abs(lin[0] - 0.25) < 0.02, f"linear falloff value ({lin[:1]})")
obj.evaluated_get(dg).to_mesh_clear()
print("RESULT2", "OK" if not fails else f"{len(fails)} FAIL")

setin(obj, pl + "/Width", 0.004)
dg = bpy.context.evaluated_depsgraph_get(); me = obj.evaluated_get(dg).to_mesh()
ab = me.attributes[nAB]
v1 = [ab.data[v.index].value for v in me.vertices if abs(v.co.x + 0.001) < 1e-6]
check(v1 and abs(v1[0] - 0.25) < 0.02, f"own width overrides ({v1[:1]})")
obj.evaluated_get(dg).to_mesh_clear()
print("RESULT3", "OK" if not fails else f"{len(fails)} FAIL")

# existing modifier from an older build keeps working + gets defaults
o2 = obj
mod = o2.modifiers[core.MOD_NAME]
old_ng = bpy.data.node_groups.new("old", "GeometryNodeTree")
old_ng.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
old_ng.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
mod.node_group = old_ng
core.build_modifier(o2)
check(abs(getin(o2, "Fade Width") - 0.0004) < 1e-9 and abs(getin(o2, "Softness") - 0.6) < 1e-6, "defaults applied on upgrade")
print("RESULT4", "OK" if not fails else f"{len(fails)} FAIL")

# nodes copy-pasted from a blended material keep the tag; a duplicated material
# keeps a stale original-surface record. Blending must not crash or delete them.
P = bpy.data.materials.new("Pasted"); P.use_nodes = True
pt = P.node_tree
bs = pt.nodes.get("Principled BSDF")
pt.nodes.remove(bs)
mixp = pt.nodes.new("ShaderNodeMixShader"); mixp[core.TAG] = 1
d1 = pt.nodes.new("ShaderNodeBsdfDiffuse"); d1[core.TAG] = 1
pt.links.new(d1.outputs[0], mixp.inputs[1])
pt.links.new(mixp.outputs[0], pt.nodes["Material Output"].inputs["Surface"])
P[core.MAT_ORIG] = ["Principled BSDF", "BSDF"]
o2.material_slots[1].material = P
o2.seamblend.pairs.clear(); core.sync_pairs(o2)
try:
    core.blend_objects([o2]); crashed = False
except Exception as e:
    crashed = True; print("ERR", repr(e))
check(not crashed, "pasted tagged nodes do not crash blend")
check(P.node_tree.nodes.get(d1.name) is not None and P.node_tree.nodes.get(mixp.name) is not None, "pasted nodes kept")
check(any(n.get(core.TAG) and n.bl_idname == "ShaderNodeAttribute" for n in P.node_tree.nodes), "pasted material now blended")
core.remove_objects([o2])
check(P.node_tree.nodes.get(d1.name) is not None and not P.get(core.MAT_ORIG), "remove keeps pasted nodes")
print("RESULT5", "OK" if not fails else f"{len(fails)} FAIL")

# 0.3.3: looks live in one shared node group per material; deleting the modifier
# by hand returns every material to its own network; repeated blends don't pile up.
bpy.ops.wm.read_homefile(use_empty=True)
bpy.ops.mesh.primitive_grid_add(x_subdivisions=10, y_subdivisions=4, size=0.01)
o3 = bpy.context.active_object
X = mk("Big X", (1, 0, 0, 1), ramp=True); Y = mk("Big Y", (0, 0, 1, 1), ramp=True)
for m in (X, Y): o3.data.materials.append(m)
for p in o3.data.polygons: p.material_index = 0 if p.center.x < 0 else 1
def snap(m):
    nt = m.node_tree; out = nt.nodes["Material Output"]
    return (sorted(n.name for n in nt.nodes), out.inputs["Surface"].links[0].from_node.name)
before = {m.name: snap(m) for m in (X, Y)}
core.blend_objects([o3]); core.blend_objects([o3]); core.blend_objects([o3])
for m in (X, Y):
    tagged = [n for n in m.node_tree.nodes if n.get(core.TAG)]
    check(len(tagged) == 3, f"{m.name}: 3 SeamBlend nodes after 3 blends ({len(tagged)})")
    check(any(n.bl_idname == "ShaderNodeGroup" and n.node_tree for n in tagged), f"{m.name}: look is a node group")
looks = [g for g in bpy.data.node_groups if g.name.startswith(core.LOOK_PREFIX)]
check(len(looks) == 2, f"one look group per material ({len(looks)})")
check(any(n.bl_idname == "ShaderNodeValToRGB" for n in looks[0].nodes), "look group holds the ramp")
check(not core.needs_rebuild(), "in sync after blend")
o3.modifiers.remove(o3.modifiers[core.MOD_NAME])           # user deletes the modifier
check(core.needs_rebuild(), "deleted modifier detected")
sb._apply_rebuild()                                         # what the watcher runs
for m in (X, Y):
    check(snap(m) == before[m.name], f"{m.name}: back to original after modifier delete")
    check(not m.get(core.MAT_ORIG), f"{m.name}: record cleared")
check(not [g for g in bpy.data.node_groups if g.name.startswith(core.LOOK_PREFIX)], "look groups removed")
sig0 = sb._signature(); core.blend_objects([o3]); check(sb._signature() != sig0, "signature tracks modifier")
print("RESULT6", "OK" if not fails else f"{len(fails)} FAIL")
