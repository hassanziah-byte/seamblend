# SPDX-License-Identifier: GPL-3.0-or-later
"""SeamBlend core: soft cross-fade across the seams between materials.

How it works
------------
1. Geometry Nodes ("SeamBlend" modifier, always last in the stack) finds, on the
   final evaluated mesh, the edges where material A meets material B and measures
   every point's distance to that line (Geometry Proximity). From the signed
   distance it stores two point attributes per pair:
       sb_<hash(A|B)> = how much of B to show on A's faces
       sb_<hash(B|A)> = how much of A to show on B's faces
   Both are 0.5 on the seam itself, so the two sides meet with the same colour.
   Because the distance is measured after Subdivision/Mirror/Curve, the fade
   width is in real millimetres and does not depend on the cage topology.
2. In each material's node tree the original surface network is kept untouched.
   A copy of the neighbour material's surface network is added next to it and a
   Mix Shader (factor = that attribute) is placed before the Material Output.
   Every node SeamBlend adds is tagged, so Remove restores the original exactly.
   Objects without the attribute read 0 -> they render the original material.
"""

import hashlib

import bpy

TAG = "seamblend"                 # custom property on every node we add
MAT_ORIG = "seamblend_orig"       # material prop: [node name, output identifier]
MOD_NAME = "SeamBlend"
PAIR_GROUP = "SeamBlend Pair"
COPY_OFFSET_Y = -900.0


def _h(text):
    return hashlib.md5(text.encode("utf-8")).hexdigest()[:8]


def attr_name(mat_self, mat_other):
    """Point attribute = weight of mat_other shown on mat_self's faces."""
    return "sb_" + _h(mat_self.name + "|" + mat_other.name)


# --------------------------------------------------------------------------- #
# Pair detection
# --------------------------------------------------------------------------- #
def detect_pairs(obj):
    """Slot index pairs (i, j), i < j, whose faces share an edge in the base mesh
    and whose materials differ. Returns sorted list of (i, j)."""
    me = obj.data
    slots = obj.material_slots
    edge_faces = {}
    for p in me.polygons:
        for ek in p.edge_keys:
            edge_faces.setdefault(ek, []).append(p.material_index)
    pairs = set()
    for mats in edge_faces.values():
        if len(mats) < 2:
            continue
        for a in mats:
            for b in mats:
                if a < b and a < len(slots) and b < len(slots):
                    ma, mb = slots[a].material, slots[b].material
                    if ma and mb and ma != mb:
                        pairs.add((a, b))
    # Mirror modifier with merge can join faces across the mirror plane; those
    # pairs normally also exist inside the half mesh, so the base mesh is enough.
    return sorted(pairs)


def sync_pairs(obj):
    """Refresh obj.seamblend.pairs from the mesh, keeping existing enable flags."""
    st = obj.seamblend
    old = {(p.slot_a, p.slot_b): p.enabled for p in st.pairs}
    st.pairs.clear()
    for a, b in detect_pairs(obj):
        it = st.pairs.add()
        it.slot_a, it.slot_b = a, b
        it.enabled = old.get((a, b), default_enabled(obj, a, b))


def _is_see_through(mat):
    if not mat or not mat.use_nodes:
        return False
    for n in mat.node_tree.nodes:
        if n.bl_idname in {"ShaderNodeBsdfTransparent", "ShaderNodeBsdfGlass",
                           "ShaderNodeBsdfRefraction"}:
            return True
        if n.bl_idname == "ShaderNodeBsdfPrincipled":
            tw = n.inputs.get("Transmission Weight")
            if tw is not None and (tw.is_linked or tw.default_value > 0.0):
                return True
    return False


def default_enabled(obj, a, b):
    """Glass/clear-coat style materials are layers, not paint: skip by default."""
    s = obj.material_slots
    return not (_is_see_through(s[a].material) or _is_see_through(s[b].material))


# --------------------------------------------------------------------------- #
# Geometry Nodes
# --------------------------------------------------------------------------- #
def _sock(sockets, *names):
    for n in names:
        s = sockets.get(n)
        if s is not None:
            return s
    raise KeyError(names)


PAIR_VERSION = 2


def _ensure_pair_group():
    ng = bpy.data.node_groups.get(PAIR_GROUP)
    if ng is not None and ng.get("seamblend_version") == PAIR_VERSION:
        return ng
    if ng is None:
        ng = bpy.data.node_groups.new(PAIR_GROUP, "GeometryNodeTree")
    ng.nodes.clear()
    ng.interface.clear()
    ng["seamblend_version"] = PAIR_VERSION
    I = ng.interface
    I.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    I.new_socket("Slot A", in_out="INPUT", socket_type="NodeSocketInt")
    I.new_socket("Slot B", in_out="INPUT", socket_type="NodeSocketInt")
    I.new_socket("Width", in_out="INPUT", socket_type="NodeSocketFloat")
    I.new_socket("Offset", in_out="INPUT", socket_type="NodeSocketFloat")
    I.new_socket("Softness", in_out="INPUT", socket_type="NodeSocketFloat")
    I.new_socket("Name A", in_out="INPUT", socket_type="NodeSocketString")
    I.new_socket("Name B", in_out="INPUT", socket_type="NodeSocketString")
    I.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    N, L = ng.nodes, ng.links
    gi = N.new("NodeGroupInput"); gi.location = (-1400, 0)
    go = N.new("NodeGroupOutput"); go.location = (900, 0)
    mi = N.new("GeometryNodeInputMaterialIndex"); mi.location = (-1200, -300)

    def on_face(slot_out, y):
        cmp = N.new("FunctionNodeCompare"); cmp.location = (-1000, y)
        cmp.data_type = "INT"; cmp.operation = "EQUAL"
        ins = [s for s in cmp.inputs if s.type == "INT" and s.enabled]
        L.new(mi.outputs[0], ins[0]); L.new(slot_out, ins[1])
        ev = N.new("GeometryNodeFieldOnDomain"); ev.location = (-800, y)
        ev.domain = "FACE"; ev.data_type = "FLOAT"
        L.new(cmp.outputs[0], ev.inputs[0])
        return ev.outputs[0]

    fa = on_face(gi.outputs["Slot A"], -250)
    fb = on_face(gi.outputs["Slot B"], -450)

    def gt(x, y):
        c = N.new("FunctionNodeCompare"); c.location = (-600, y)
        c.data_type = "FLOAT"; c.operation = "GREATER_THAN"
        fins = [s for s in c.inputs if s.type == "VALUE" and s.enabled]
        L.new(x, fins[0]); fins[1].default_value = 0.001
        return c.outputs[0]

    band = N.new("FunctionNodeBooleanMath"); band.location = (-400, -300)
    band.operation = "AND"
    L.new(gt(fa, -250), band.inputs[0]); L.new(gt(fb, -450), band.inputs[1])

    sep = N.new("GeometryNodeSeparateGeometry"); sep.location = (-200, -100)
    sep.domain = "EDGE"
    L.new(gi.outputs["Geometry"], sep.inputs[0]); L.new(band.outputs[0], sep.inputs[1])

    prox = N.new("GeometryNodeProximity"); prox.location = (0, -100)
    prox.target_element = "EDGES"
    L.new(sep.outputs[0], prox.inputs[0])
    dist = _sock(prox.outputs, "Distance")

    # side sign: +1 on B's side, -1 on A's side (point-interpolated face masks)
    sub = N.new("ShaderNodeMath"); sub.operation = "SUBTRACT"; sub.location = (-400, -600)
    L.new(fb, sub.inputs[0]); L.new(fa, sub.inputs[1])
    sgn = N.new("ShaderNodeMath"); sgn.operation = "SIGN"; sgn.location = (-200, -600)
    L.new(sub.outputs[0], sgn.inputs[0])
    sd = N.new("ShaderNodeMath"); sd.operation = "MULTIPLY"; sd.location = (200, -300)
    L.new(dist, sd.inputs[0]); L.new(sgn.outputs[0], sd.inputs[1])

    # from = offset -/+ width/2  (width clamped > 0)
    wc = N.new("ShaderNodeMath"); wc.operation = "MAXIMUM"; wc.location = (-400, 300)
    L.new(gi.outputs["Width"], wc.inputs[0]); wc.inputs[1].default_value = 1e-6
    hw = N.new("ShaderNodeMath"); hw.operation = "MULTIPLY"; hw.location = (-200, 300)
    L.new(wc.outputs[0], hw.inputs[0]); hw.inputs[1].default_value = 0.5
    lo = N.new("ShaderNodeMath"); lo.operation = "SUBTRACT"; lo.location = (0, 400)
    L.new(gi.outputs["Offset"], lo.inputs[0]); L.new(hw.outputs[0], lo.inputs[1])
    hi = N.new("ShaderNodeMath"); hi.operation = "ADD"; hi.location = (0, 250)
    L.new(gi.outputs["Offset"], hi.inputs[0]); L.new(hw.outputs[0], hi.inputs[1])

    def mrange(kind, y):
        mr = N.new("ShaderNodeMapRange"); mr.location = (400, y)
        mr.data_type = "FLOAT"; mr.interpolation_type = kind; mr.clamp = True
        L.new(sd.outputs[0], mr.inputs["Value"])
        L.new(lo.outputs[0], mr.inputs["From Min"]); L.new(hi.outputs[0], mr.inputs["From Max"])
        mr.inputs["To Min"].default_value = 0.0; mr.inputs["To Max"].default_value = 1.0
        return mr.outputs[0]

    # Softness 0 = even (linear) fade, 1 = very soft ends (smootherstep)
    lin = mrange("LINEAR", 100)
    smo = mrange("SMOOTHERSTEP", -100)
    mix = N.new("ShaderNodeMix"); mix.location = (550, 0)
    mix.data_type = "FLOAT"; mix.clamp_factor = True
    fl = [x for x in mix.inputs if x.type == "VALUE" and x.enabled]
    L.new(gi.outputs["Softness"], fl[0])
    L.new(lin, fl[1]); L.new(smo, fl[2])
    t = next(o for o in mix.outputs if o.type == "VALUE" and o.enabled)
    inv = N.new("ShaderNodeMath"); inv.operation = "SUBTRACT"; inv.location = (600, -250)
    inv.inputs[0].default_value = 1.0; L.new(t, inv.inputs[1])

    sa = N.new("GeometryNodeStoreNamedAttribute"); sa.location = (600, 100)
    sa.data_type = "FLOAT"; sa.domain = "POINT"
    L.new(gi.outputs["Geometry"], sa.inputs["Geometry"])
    L.new(gi.outputs["Name A"], sa.inputs["Name"]); L.new(t, sa.inputs["Value"])
    sb = N.new("GeometryNodeStoreNamedAttribute"); sb.location = (750, 0)
    sb.data_type = "FLOAT"; sb.domain = "POINT"
    L.new(sa.outputs[0], sb.inputs["Geometry"])
    L.new(gi.outputs["Name B"], sb.inputs["Name"]); L.new(inv.outputs[0], sb.inputs["Value"])
    L.new(sb.outputs[0], go.inputs[0])
    return ng


def pair_label(ma, mb):
    return f"{ma.name} \u2194 {mb.name}"


def _path(it):
    par = getattr(it, "parent", None)
    if par is not None and getattr(par, "name", ""):
        return f"{par.name}/{it.name}"
    return it.name


def mod_input(mod, name):
    """(owner, prop name) for a modifier input by its display name, for
    reading/writing and for layout.prop(). Blender 5.3+: properties.inputs.<id>.value;
    older builds: mod["<id>"]."""
    ng = mod.node_group if mod else None
    if ng is None:
        return None, None
    for it in ng.interface.items_tree:
        if getattr(it, "in_out", "") == "INPUT" and _path(it) == name:
            props = getattr(mod, "properties", None)
            if props is not None:
                sock = getattr(props.inputs, it.identifier, None)
                if sock is not None:
                    return sock, "value"
            return mod, f'["{it.identifier}"]'
    return None, None


def get_input(mod, name):
    owner, prop = mod_input(mod, name)
    if owner is None:
        return None
    if prop.startswith('["'):
        return owner[prop[2:-2]]
    return getattr(owner, prop)


def set_input(mod, name, value):
    owner, prop = mod_input(mod, name)
    if owner is None:
        return False
    if prop.startswith('["'):
        owner[prop[2:-2]] = value
    else:
        setattr(owner, prop, value)
    return True


def _mod_values(mod):
    """{input name: value} of the current modifier, to survive rebuilds."""
    vals = {}
    if mod is None or mod.node_group is None:
        return vals
    for it in mod.node_group.interface.items_tree:
        if getattr(it, "in_out", "") == "INPUT" and it.socket_type != "NodeSocketGeometry":
            try:
                v = get_input(mod, _path(it))
            except Exception:
                v = None
            if v is not None:
                vals[_path(it)] = v
    return vals


def _float_input(I, name, default, subtype="DISTANCE", lo=0.0, hi=1.0, desc="", parent=None):
    it = I.new_socket(name, in_out="INPUT", socket_type="NodeSocketFloat", parent=parent)
    it.subtype = subtype
    it.default_value = default
    it.min_value, it.max_value = lo, hi
    it.description = desc
    try:
        it.force_non_field = True
    except Exception:
        pass
    return it


def _gi_out(gi, ng, path):
    """Group Input output socket for an interface item addressed by path."""
    for it in ng.interface.items_tree:
        if getattr(it, "in_out", "") == "INPUT" and _path(it) == path:
            return next(o for o in gi.outputs if o.identifier == it.identifier)
    raise KeyError(path)


def build_modifier(obj):
    """(Re)build the per-object GN tree for the enabled pairs and keep the
    modifier last in the stack. Every tweakable setting is a modifier input,
    so it shows in the Modifier panel and in the SeamBlend sidebar.
    Returns number of active pairs."""
    st = obj.seamblend
    pg = _ensure_pair_group()
    mod = obj.modifiers.get(MOD_NAME)
    keep = _mod_values(mod)
    name = "SeamBlend \u00b7 " + obj.name
    ng = bpy.data.node_groups.get(name)
    if ng is None:
        ng = bpy.data.node_groups.new(name, "GeometryNodeTree")
    ng.nodes.clear()
    ng.interface.clear()
    I = ng.interface
    I.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    I.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    _float_input(I, "Fade Width", 0.0004, lo=0.0, hi=0.05,
                 desc="Total width of the soft transition, centred on the seam")
    _float_input(I, "Softness", 0.6, subtype="FACTOR",
                 desc="0 = even fade, 1 = very soft start and end")

    slots = obj.material_slots
    active = []
    for p in st.pairs:
        if not p.enabled:
            continue
        ma, mb = slots[p.slot_a].material, slots[p.slot_b].material
        if not (ma and mb) or ma == mb:
            continue
        active.append((p, ma, mb))
        pl = pair_label(ma, mb)
        pan = I.new_panel(pl, default_closed=False)
        _float_input(I, "Width", 0.0, lo=0.0, hi=0.05, parent=pan,
                     desc="Own fade width for this seam (0 = use Fade Width)")
        _float_input(I, "Shift", 0.0, lo=-0.05, hi=0.05, parent=pan,
                     desc=f"Move the fade toward {mb.name} (+) or {ma.name} (-)")

    N, L = ng.nodes, ng.links
    gi = N.new("NodeGroupInput"); gi.location = (-700, 0)
    go = N.new("NodeGroupOutput")
    # distances are measured in object space: convert real-world sizes
    sc = obj.matrix_world.to_scale()
    k = 1.0 / max(1e-9, (abs(sc.x) + abs(sc.y) + abs(sc.z)) / 3.0)

    def scaled(sock, y):
        m = N.new("ShaderNodeMath"); m.operation = "MULTIPLY"; m.location = (-450, y)
        L.new(sock, m.inputs[0]); m.inputs[1].default_value = k
        return m.outputs[0]

    gw = scaled(gi.outputs["Fade Width"], 300)
    cur = gi.outputs[0]
    x = 0
    for i, (p, ma, mb) in enumerate(active):
        pl = pair_label(ma, mb)
        y = -250 * i
        own = scaled(_gi_out(gi, ng, f"{pl}/Width"), y - 100)
        use = N.new("ShaderNodeMath"); use.operation = "GREATER_THAN"; use.location = (-250, y)
        L.new(own, use.inputs[0]); use.inputs[1].default_value = 0.0
        sw = N.new("GeometryNodeSwitch"); sw.input_type = "FLOAT"; sw.location = (-100, y)
        L.new(use.outputs[0], sw.inputs[0]); L.new(gw, sw.inputs[1]); L.new(own, sw.inputs[2])
        g = N.new("GeometryNodeGroup"); g.node_tree = pg; g.location = (x + 100, 0)
        g.label = pl
        g.inputs["Slot A"].default_value = p.slot_a
        g.inputs["Slot B"].default_value = p.slot_b
        L.new(sw.outputs[0], g.inputs["Width"])
        L.new(scaled(_gi_out(gi, ng, f"{pl}/Shift"), y - 150), g.inputs["Offset"])
        L.new(gi.outputs["Softness"], g.inputs["Softness"])
        g.inputs["Name A"].default_value = attr_name(ma, mb)
        g.inputs["Name B"].default_value = attr_name(mb, ma)
        L.new(cur, g.inputs[0]); cur = g.outputs[0]
        x += 250
    go.location = (x + 200, 0)
    L.new(cur, go.inputs[0])
    n = len(active)

    mod = obj.modifiers.get(MOD_NAME)
    if mod is None:
        mod = obj.modifiers.new(MOD_NAME, "NODES")
    mod.node_group = ng
    # restore the user's values by input name; new inputs get their default
    # explicitly (an existing modifier does not pick up interface defaults)
    for it in ng.interface.items_tree:
        if getattr(it, "in_out", "") != "INPUT" or it.socket_type == "NodeSocketGeometry":
            continue
        try:
            set_input(mod, _path(it), keep.get(_path(it), it.default_value))
        except Exception:
            pass
    # show only the settings: hide node-group picker, Manage/Bake and the
    # internal Named Attributes list
    for a in ("show_manage_panel", "show_group_selector"):
        if hasattr(mod, a):
            setattr(mod, a, False)
    # keep last so distances are measured on the final shape
    if hasattr(mod, "use_pin_to_last"):
        mod.use_pin_to_last = True
    idx = list(obj.modifiers).index(mod)
    last = len(obj.modifiers) - 1
    if idx != last:
        with bpy.context.temp_override(object=obj):
            bpy.ops.object.modifier_move_to_index(modifier=mod.name, index=last)
    apply_visibility(obj)
    obj.update_tag()
    return n


def apply_visibility(obj, scene=None):
    """Hiding the modifier is a full 'off': without the attribute every
    material renders exactly as the original."""
    mod = obj.modifiers.get(MOD_NAME)
    if mod is None:
        return
    scene = scene or bpy.context.scene
    on = obj.seamblend.enabled and scene.seamblend_enabled
    if mod.show_viewport != on:
        mod.show_viewport = on
    if mod.show_render != on:
        mod.show_render = on


def blended_objects(scene):
    return [o for o in scene.objects if o.type == "MESH" and o.modifiers.get(MOD_NAME)]


def remove_modifier(obj):
    mod = obj.modifiers.get(MOD_NAME)
    if mod is not None:
        ng = mod.node_group
        obj.modifiers.remove(mod)
        if ng and ng.users == 0:
            bpy.data.node_groups.remove(ng)


# --------------------------------------------------------------------------- #
# Shader injection
# --------------------------------------------------------------------------- #
_SKIP_PROPS = {
    "rna_type", "name", "label", "location", "location_absolute", "width", "height",
    "dimensions", "parent", "select", "show_options", "show_preview", "show_texture",
    "hide", "mute", "type", "bl_idname", "bl_label", "bl_description", "bl_icon",
    "bl_static_type", "bl_width_default", "bl_width_min", "bl_width_max",
    "bl_height_default", "bl_height_min", "bl_height_max", "inputs", "outputs",
    "internal_links", "color", "use_custom_color", "is_active_output", "warning_propagation",
    "color_tag",
}


def _copy_ramp(src, dst):
    dst.color_mode = src.color_mode
    dst.interpolation = src.interpolation
    dst.hue_interpolation = src.hue_interpolation
    de = dst.elements
    while len(de) > 1:
        de.remove(de[-1])
    de[0].position = src.elements[0].position
    de[0].color = src.elements[0].color
    for e in src.elements[1:]:
        ne = de.new(e.position)
        ne.color = e.color


def _copy_curves(src, dst):
    for sc, dc in zip(src.curves, dst.curves):
        while len(dc.points) > len(sc.points):
            dc.points.remove(dc.points[-1])
        while len(dc.points) < len(sc.points):
            dc.points.new(0.0, 0.0)
        for sp, dp in zip(sc.points, dc.points):
            dp.location = sp.location
            dp.handle_type = sp.handle_type
    for a in ("use_clip", "clip_min_x", "clip_min_y", "clip_max_x", "clip_max_y",
              "black_level", "white_level", "extend"):
        try:
            setattr(dst, a, getattr(src, a))
        except Exception:
            pass
    dst.update()


def _copy_node(src, tree):
    dst = tree.nodes.new(src.bl_idname)
    for p in src.bl_rna.properties:
        if p.is_readonly or p.identifier in _SKIP_PROPS:
            continue
        try:
            setattr(dst, p.identifier, getattr(src, p.identifier))
        except Exception:
            pass
    if getattr(src, "color_ramp", None) is not None:
        _copy_ramp(src.color_ramp, dst.color_ramp)
    if getattr(src, "mapping", None) is not None and hasattr(src.mapping, "curves"):
        _copy_curves(src.mapping, dst.mapping)
    for coll_s, coll_d in ((src.inputs, dst.inputs), (src.outputs, dst.outputs)):
        for s in coll_s:
            d = next((x for x in coll_d if x.identifier == s.identifier), None)
            if d is None or not hasattr(s, "default_value"):
                continue
            try:
                d.default_value = s.default_value
            except Exception:
                try:
                    d.default_value = tuple(s.default_value)
                except Exception:
                    pass
    dst.label = src.label or src.name
    dst.location = (src.location.x, src.location.y)
    dst[TAG] = 1
    return dst


def _active_output(nt):
    outs = [n for n in nt.nodes if n.bl_idname == "ShaderNodeOutputMaterial"]
    for n in outs:
        if n.is_active_output:
            return n
    return outs[0] if outs else None


def original_surface(mat):
    """(node, output socket) of the material's own surface shader."""
    nt = mat.node_tree
    rec = mat.get(MAT_ORIG)
    if rec:
        n = nt.nodes.get(rec[0])
        if n is not None:
            s = next((o for o in n.outputs if o.identifier == rec[1]), None)
            if s is not None:
                return n, s
    out = _active_output(nt)
    if out is None or not out.inputs["Surface"].links:
        return None, None
    l = out.inputs["Surface"].links[0]
    return l.from_node, l.from_socket


def sanitize_material(mat):
    """Repair stale SeamBlend marks without deleting anything.

    Nodes copy-pasted from a blended material keep the SeamBlend tag, and a
    duplicated material keeps the original-surface record. If the record does
    not point at a live, untagged node, or there are no tagged nodes at all,
    the material's nodes are the user's own: untag them and drop the record.
    Returns True if something was repaired."""
    if not mat or not mat.use_nodes or mat.node_tree is None:
        return False
    nt = mat.node_tree
    tagged = [n for n in nt.nodes if n.get(TAG)]
    rec = mat.get(MAT_ORIG)
    if not rec and not tagged:
        return False
    orig_ok = False
    if rec:
        n = nt.nodes.get(rec[0])
        orig_ok = (n is not None and not n.get(TAG)
                   and any(o.identifier == rec[1] for o in n.outputs))
    if orig_ok and tagged:
        return False
    for n in tagged:
        del n[TAG]
    if MAT_ORIG in mat:
        del mat[MAT_ORIG]
    return True


def strip_material(mat):
    """Remove every SeamBlend node and relink the original surface."""
    if not mat or not mat.use_nodes:
        return
    sanitize_material(mat)
    nt = mat.node_tree
    node, sock = original_surface(mat)
    for n in [n for n in nt.nodes if n.get(TAG)]:
        nt.nodes.remove(n)
    out = _active_output(nt)
    if out is not None and sock is not None:
        nt.links.new(sock, out.inputs["Surface"])
    if MAT_ORIG in mat:
        del mat[MAT_ORIG]


LOOK_PREFIX = "SeamBlend Look \u00b7 "


def _look_group(src_mat):
    """Node group holding a copy of src_mat's own surface network, output = Shader.
    One group per material, shared by every material that fades into it, so a
    blended material only gains a group node + attribute + mix per seam."""
    s_node, s_sock = original_surface(src_mat)
    if s_sock is None:
        return None
    nodes = [n for n in _upstream_from_node(s_node) if n.bl_idname != "NodeFrame"]
    name = LOOK_PREFIX + src_mat.name
    old = bpy.data.node_groups.get(name)
    if old is not None:
        bpy.data.node_groups.remove(old)
    ng = bpy.data.node_groups.new(name, "ShaderNodeTree")
    ng[TAG] = 1
    ng.interface.new_socket("Shader", in_out="OUTPUT", socket_type="NodeSocketShader")
    m = {}
    for n in nodes:
        c = _copy_node(n, ng)
        c.location = (n.location.x, n.location.y)
        c.label = n.label or n.name
        m[n] = c
    for n in nodes:
        for i in n.inputs:
            for l in i.links:
                if l.from_node in m:
                    fs = next((o for o in m[l.from_node].outputs if o.identifier == l.from_socket.identifier), None)
                    ts = next((x for x in m[n].inputs if x.identifier == i.identifier), None)
                    if fs is not None and ts is not None:
                        ng.links.new(fs, ts)
    src = m.get(s_node)
    out_sock = src and next((o for o in src.outputs if o.identifier == s_sock.identifier), None)
    if out_sock is None:
        bpy.data.node_groups.remove(ng)
        return None
    go = ng.nodes.new("NodeGroupOutput")
    go.location = (max(n.location.x for n in nodes) + 300, s_node.location.y)
    ng.links.new(out_sock, go.inputs[0])
    return ng


def _remove_look_groups():
    for ng in [g for g in bpy.data.node_groups if g.get(TAG) and g.name.startswith(LOOK_PREFIX)]:
        bpy.data.node_groups.remove(ng)


def _upstream_from_node(node):
    seen, stack = [], [node]
    while stack:
        n = stack.pop()
        if n in seen or n.get(TAG):
            continue
        seen.append(n)
        for i in n.inputs:
            for l in i.links:
                stack.append(l.from_node)
    return seen


def inject_material(mat, neighbours, looks=None):
    """neighbours: ordered list of materials whose look fades into `mat`.
    looks: {material: node group} built from the neighbours' clean networks."""
    strip_material(mat)
    if not neighbours or not mat.use_nodes:
        return 0
    node, sock = original_surface(mat)
    if sock is None:
        return 0
    if looks is None:
        looks = {nb: _look_group(nb) for nb in neighbours}
    mat[MAT_ORIG] = [node.name, sock.identifier]
    nt = mat.node_tree
    out = _active_output(nt)
    cur = sock
    x = out.location.x
    out.location.x += 250 * len(neighbours)
    done = 0
    for row, nb in enumerate(neighbours):
        ng = looks.get(nb)
        if ng is None:
            continue
        gn = nt.nodes.new("ShaderNodeGroup"); gn[TAG] = 1
        gn.node_tree = ng
        gn.label = f"SeamBlend look: {nb.name}"
        gn.location = (x - 50 + 250 * row, out.location.y - 450)
        at = nt.nodes.new("ShaderNodeAttribute"); at[TAG] = 1
        at.attribute_type = "GEOMETRY"
        at.attribute_name = attr_name(mat, nb)
        at.label = f"SeamBlend \u2190 {nb.name}"
        at.location = (x - 50 + 250 * row, out.location.y - 250)
        mx = nt.nodes.new("ShaderNodeMixShader"); mx[TAG] = 1
        mx.label = f"SeamBlend \u2190 {nb.name}"
        mx.location = (x + 250 * row, out.location.y)
        nt.links.new(_sock(at.outputs, "Fac"), mx.inputs[0])
        nt.links.new(cur, mx.inputs[1])
        nt.links.new(gn.outputs[0], mx.inputs[2])
        cur = mx.outputs[0]
        done += 1
    nt.links.new(cur, out.inputs["Surface"])
    return done


def neighbour_map():
    """{material: sorted unique neighbour materials} over every object that has
    a SeamBlend modifier. Objects whose modifier was deleted do not count."""
    neigh = {}
    for obj in bpy.data.objects:
        if obj.type != "MESH" or obj.modifiers.get(MOD_NAME) is None:
            continue
        s = obj.material_slots
        for p in obj.seamblend.pairs:
            if not p.enabled or p.slot_a >= len(s) or p.slot_b >= len(s):
                continue
            ma, mb = s[p.slot_a].material, s[p.slot_b].material
            if not (ma and mb) or ma == mb:
                continue
            neigh.setdefault(ma, set()).add(mb)
            neigh.setdefault(mb, set()).add(ma)
    return {m: sorted(v, key=lambda x: x.name) for m, v in neigh.items()}


def _injected(mat):
    return bool(mat.use_nodes and mat.node_tree
                and (mat.get(MAT_ORIG) or any(n.get(TAG) for n in mat.node_tree.nodes)))


def needs_rebuild():
    """True if any material's SeamBlend nodes do not match the current seams
    (e.g. the modifier or the object was deleted, a slot material changed)."""
    neigh = neighbour_map()
    for mat in bpy.data.materials:
        want = {attr_name(mat, nb) for nb in neigh.get(mat, ())}
        have = set()
        if mat.use_nodes and mat.node_tree:
            have = {n.attribute_name for n in mat.node_tree.nodes
                    if n.get(TAG) and n.bl_idname == "ShaderNodeAttribute"}
        if want != have:
            return True
        if not want and _injected(mat):
            return True
    return False


def rebuild_all_materials():
    """Neighbour sets are the union over every object with a SeamBlend modifier,
    so a material shared by several objects fades into each of its neighbours.
    Every material is first returned to its own network, then re-blended."""
    for mat in bpy.data.materials:
        sanitize_material(mat)
    for mat in bpy.data.materials:
        if _injected(mat):
            strip_material(mat)
    _remove_look_groups()
    neigh = neighbour_map()
    looks = {}
    for nbs in neigh.values():
        for nb in nbs:
            if nb not in looks:
                looks[nb] = _look_group(nb)
    count = 0
    for mat, nbs in neigh.items():
        count += inject_material(mat, nbs, looks)
    return count


def blend_objects(objs):
    total = 0
    for obj in objs:
        if obj.type != "MESH":
            continue
        if not obj.seamblend.pairs:
            sync_pairs(obj)
        total += build_modifier(obj)
    rebuild_all_materials()
    return total


def remove_objects(objs):
    for obj in objs:
        if obj.type == "MESH":
            remove_modifier(obj)
    rebuild_all_materials()


# --------------------------------------------------------------------------- #
# Subdivision UV check
# --------------------------------------------------------------------------- #
def uv_smooth_issues(obj):
    """Subdivision UV Smooth = 'All' bends UVs at island borders -> arcs in
    brushed textures near seams. 'Keep Boundaries' avoids it."""
    return [m for m in obj.modifiers
            if m.type == "SUBSURF" and getattr(m, "uv_smooth", "") == "SMOOTH_ALL"]
