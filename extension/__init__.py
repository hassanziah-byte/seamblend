# SPDX-License-Identifier: GPL-3.0-or-later
"""SeamBlend - one-click soft fade across the seams between materials."""

import bpy
from bpy.app.handlers import persistent
from bpy.props import (BoolProperty, CollectionProperty, IntProperty,
                       PointerProperty)

from . import core


def _visibility(self, context):
    obj = self.id_data
    if isinstance(obj, bpy.types.Object):
        core.apply_visibility(obj, context.scene)


def _scene_visibility(self, context):
    for o in core.blended_objects(context.scene):
        core.apply_visibility(o, context.scene)


def _rebuild_all(self, context):
    obj = self.id_data
    if isinstance(obj, bpy.types.Object) and obj.modifiers.get(core.MOD_NAME):
        core.build_modifier(obj)
        core.rebuild_all_materials()


class SEAMBLEND_PG_pair(bpy.types.PropertyGroup):
    slot_a: IntProperty()
    slot_b: IntProperty()
    enabled: BoolProperty(name="Blend", default=True, update=_rebuild_all,
                          description="Fade this seam")


class SEAMBLEND_PG_object(bpy.types.PropertyGroup):
    pairs: CollectionProperty(type=SEAMBLEND_PG_pair)
    enabled: BoolProperty(name="On", default=True, update=_visibility,
                          description="Show the seam fade on this object")
    expanded: BoolProperty(name="Show Settings", default=True)


def _mesh_objs(context):
    return [o for o in context.selected_objects if o.type == "MESH"]


class SEAMBLEND_OT_blend(bpy.types.Operator):
    bl_idname = "seamblend.blend"
    bl_label = "Blend Seams"
    bl_description = ("Fade every material seam of the selected objects. The "
                      "original materials stay untouched; Remove undoes it")
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return bool(_mesh_objs(context))

    def execute(self, context):
        objs = _mesh_objs(context)
        for o in objs:
            core.sync_pairs(o)
        n = core.blend_objects(objs)
        if n == 0:
            self.report({"WARNING"}, "No material seams found on the selection")
            return {"CANCELLED"}
        self.report({"INFO"}, f"SeamBlend: {n} seam pair(s) on {len(objs)} object(s)")
        return {"FINISHED"}


class SEAMBLEND_OT_remove(bpy.types.Operator):
    bl_idname = "seamblend.remove"
    bl_label = "Remove"
    bl_description = "Remove SeamBlend from the selected objects and restore their materials"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return any(o.modifiers.get(core.MOD_NAME) for o in _mesh_objs(context))

    def execute(self, context):
        core.remove_objects(_mesh_objs(context))
        return {"FINISHED"}


class SEAMBLEND_OT_fix_uv_smooth(bpy.types.Operator):
    bl_idname = "seamblend.fix_uv_smooth"
    bl_label = "Keep UV Boundaries"
    bl_description = ("Set Subdivision UV Smooth to 'Keep Boundaries' so brushed "
                      "textures do not bend into arcs near UV seams")
    bl_options = {"REGISTER", "UNDO"}
    name: bpy.props.StringProperty()

    def execute(self, context):
        n = 0
        objs = [context.scene.objects[self.name]] if self.name in context.scene.objects else _mesh_objs(context)
        for o in objs:
            for m in core.uv_smooth_issues(o):
                m.uv_smooth = "PRESERVE_BOUNDARIES"; n += 1
        self.report({"INFO"}, f"Updated {n} Subdivision modifier(s)")
        return {"FINISHED"}


class SEAMBLEND_OT_select(bpy.types.Operator):
    bl_idname = "seamblend.select"
    bl_label = "Select"
    bl_description = "Select this object and make it active"
    bl_options = {"REGISTER", "UNDO"}
    name: bpy.props.StringProperty()

    def execute(self, context):
        o = context.scene.objects.get(self.name)
        if o is None:
            return {"CANCELLED"}
        for x in context.selected_objects:
            x.select_set(False)
        o.select_set(True)
        context.view_layer.objects.active = o
        return {"FINISHED"}


def _mod_input(lay, mod, name, text=None):
    owner, prop = core.mod_input(mod, name)
    if owner is not None:
        lay.prop(owner, prop, text=text if text is not None else name)


def _draw_object(lay, obj, active):
    st = obj.seamblend
    mod = obj.modifiers.get(core.MOD_NAME)
    box = lay.box()
    head = box.row(align=True)
    head.prop(st, "expanded", text="", emboss=False,
              icon="TRIA_DOWN" if st.expanded else "TRIA_RIGHT")
    head.prop(st, "enabled", text="")
    op = head.operator("seamblend.select", text=obj.name, emboss=False,
                       icon="RESTRICT_SELECT_OFF" if obj == active else "OBJECT_DATA")
    op.name = obj.name
    if not st.expanded or mod is None:
        return
    col = box.column()
    col.active = st.enabled
    _mod_input(col, mod, "Fade Width")
    _mod_input(col, mod, "Softness")
    slots = obj.material_slots
    for p in st.pairs:
        ma = slots[p.slot_a].material if p.slot_a < len(slots) else None
        mb = slots[p.slot_b].material if p.slot_b < len(slots) else None
        sub = col.column(align=True)
        r = sub.row(align=True)
        r.prop(p, "enabled", text="")
        r.label(text=f"{ma.name if ma else '?'}  ↔  {mb.name if mb else '?'}")
        if p.enabled and ma and mb:
            pl = core.pair_label(ma, mb)
            r2 = sub.row(align=True)
            _mod_input(r2, mod, f"{pl}/Width", "Own Width")
            _mod_input(r2, mod, f"{pl}/Shift", "Shift")
    bad = core.uv_smooth_issues(obj)
    if bad:
        b = col.box()
        b.label(text="Subdivision UV Smooth = All", icon="ERROR")
        b.label(text="can bend brushing near seams")
        b.operator("seamblend.fix_uv_smooth").name = obj.name


class SEAMBLEND_PT_main(bpy.types.Panel):
    bl_label = "SeamBlend"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "SeamBlend"

    def draw_header(self, context):
        self.layout.prop(context.scene, "seamblend_enabled", text="")

    def draw(self, context):
        lay = self.layout
        row = lay.row(align=True)
        row.scale_y = 1.4
        row.operator("seamblend.blend", icon="MOD_SMOOTH")
        row.operator("seamblend.remove", text="", icon="X")
        if not _mesh_objs(context):
            lay.label(text="Select objects to blend", icon="INFO")
        objs = core.blended_objects(context.scene)
        if not objs:
            return
        body = lay.column()
        body.active = context.scene.seamblend_enabled
        active = context.active_object
        objs.sort(key=lambda o: (o != active, o.name))
        for o in objs:
            _draw_object(body, o, active)


# --------------------------------------------------------------------------- #
# Watcher: deleting the SeamBlend modifier (or the object, or changing a slot's
# material) by hand puts the materials back / re-blends them automatically.
# --------------------------------------------------------------------------- #
_state = {"sig": None, "pending": False}


def _signature():
    sig = []
    for o in bpy.data.objects:
        if o.type != "MESH" or o.modifiers.get(core.MOD_NAME) is None:
            continue
        s = o.material_slots
        mats = tuple(x.material.name if x.material else "" for x in s)
        pairs = tuple((p.slot_a, p.slot_b) for p in o.seamblend.pairs if p.enabled)
        sig.append((o.name, mats, pairs))
    return tuple(sorted(sig))


def _apply_rebuild():
    _state["pending"] = False
    try:
        if core.needs_rebuild():
            core.rebuild_all_materials()
    finally:
        _state["sig"] = _signature()
    return None


def _schedule():
    if not _state["pending"]:
        _state["pending"] = True
        bpy.app.timers.register(_apply_rebuild, first_interval=0.05)


@persistent
def _on_depsgraph(scene, depsgraph):
    sig = _signature()
    if sig != _state["sig"]:
        _state["sig"] = sig
        _schedule()


@persistent
def _on_load(*_):
    _state["sig"] = None
    _schedule()


classes = (SEAMBLEND_PG_pair, SEAMBLEND_PG_object, SEAMBLEND_OT_blend,
           SEAMBLEND_OT_remove, SEAMBLEND_OT_fix_uv_smooth, SEAMBLEND_OT_select,
           SEAMBLEND_PT_main)


def register():
    for c in classes:
        bpy.utils.register_class(c)
    bpy.types.Object.seamblend = PointerProperty(type=SEAMBLEND_PG_object)
    bpy.types.Scene.seamblend_enabled = BoolProperty(
        name="SeamBlend", default=True, update=_scene_visibility,
        description="Master switch: show or hide every seam fade in the scene")
    bpy.app.handlers.depsgraph_update_post.append(_on_depsgraph)
    bpy.app.handlers.load_post.append(_on_load)
    _state["sig"] = None
    _schedule()


def unregister():
    for h, f in ((bpy.app.handlers.depsgraph_update_post, _on_depsgraph),
                 (bpy.app.handlers.load_post, _on_load)):
        if f in h:
            h.remove(f)
    if bpy.app.timers.is_registered(_apply_rebuild):
        bpy.app.timers.unregister(_apply_rebuild)
    _state["pending"] = False
    del bpy.types.Scene.seamblend_enabled
    del bpy.types.Object.seamblend
    for c in reversed(classes):
        bpy.utils.unregister_class(c)
