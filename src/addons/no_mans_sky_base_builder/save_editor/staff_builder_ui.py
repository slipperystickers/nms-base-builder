"""The Staff Builder panel and its in-place component gallery."""
import blf
import bpy
import gpu
from gpu_extras.presets import draw_texture_2d
from mathutils import Color

from .. import menu_surface as surface
from . import equipment_orbit, manager_names, ship_inventory, ship_inventory_art, staff_parts
from . import ship_management as paint

WIDTH, HEIGHT = 760, 493
PREVIEW = (18,133,320,241)
PART_PRODUCTS = {item['name']:item['id'] for item in ship_inventory.CATALOGUE
                 if item['id'].startswith(('STAFF_HEAD','STAFF_CORE','STAFF_POLE','STAFF_PART_'))}


def start(form, context):
    area = context.area
    if not area or area.type != 'VIEW_3D':
        raise ValueError('Open the staff builder in a 3D viewport.')
    region = next(r for r in area.regions if r.type == 'WINDOW')
    view = dict(operator=form,area=area,region=region,window=context.window,camera=equipment_orbit.Camera(.58),
                gallery=None,buttons={},mouse=(-1,-1),colour_popup=False,error='',position=None,drag=None)
    view['handler'] = bpy.types.SpaceView3D.draw_handler_add(draw,(view,),'WINDOW','POST_PIXEL')
    area.tag_redraw()
    return view


def close(view):
    if not view:
        return
    handler = view.pop('handler',None)
    if handler:
        bpy.types.SpaceView3D.draw_handler_remove(handler,'WINDOW')
    try:
        view['area'].tag_redraw()
    except ReferenceError:
        pass


def bounds(view,ctx):
    region = view['region']
    scale = min(max(.75,ctx.preferences.system.ui_scale),(region.width-12)/WIDTH,(region.height-12)/HEIGHT)
    scale = max(.01,scale)
    w,h = WIDTH*scale,HEIGHT*scale
    x,y = view['position'] or ((region.width-w)/2,(region.height-h)/2)
    return (max(0,min(x,region.width-w)),max(0,min(y,region.height-h))),scale


def hit(view,key,box,colour=None,selected=False):
    view['buttons'][key] = box
    hot = paint.inside_box(*view['mouse'],box)
    x,y,w,h = box
    paint.rounded_rect(x,y,w,h,surface.ACCENT if selected else surface.EDGE,6)
    fill = colour or (surface.HOVER if hot or selected else surface.SURFACE)
    paint.rounded_rect(x+1,y+1,w-2,h-2,fill,5)


def label_center(label,box,size,ink):
    x,y,w,h = box
    blf.size(0,size)
    paint.text(x+(w-blf.dimensions(0,label)[0])/2,y+(h-size)/2+1,label,size,ink,w-4)


def icon(label,x,y,size):
    product = PART_PRODUCTS[label]
    key = ship_inventory_art.icon_key('Product',product)
    paint.FRAME['icons'].append((key,'Product',product,x,y,size))


def controls(view, form):
    group = view['gallery']
    if not group:
        paint.text(350,378,'Components',14,surface.TEXT)
        for i,(field,rows) in enumerate(staff_parts.PARTS.items()):
            name = dict(rows)[getattr(form,field)]
            y = 307-i*83
            hit(view,('gallery',field),(350,y,392,66))
            icon(name,357,y+5,56)
            paint.text(427,y+40,field.title(),12,surface.MUTED)
            paint.text(427,y+17,name,16,surface.TEXT,281)
            paint.text(718,y+25,'›',19,surface.MUTED)
        return
    for i,field in enumerate(staff_parts.PARTS):
        box = (350+i*131,365,126,28)
        hit(view,('gallery',field),box,selected=group==field)
        label_center(field.title(),box,12,surface.TEXT)
    for i,(identifier,name) in enumerate(staff_parts.PARTS[group]):
        x,y = 350+(i%2)*197,305-(i//2)*55
        selected = identifier==getattr(form,group)
        hit(view,('choose',identifier),(x,y,191,51),selected=selected)
        icon(name,x+4,y+3,45)
        words = name.split()
        if len(name)>16 and len(words)>1:
            paint.text(x+54,y+29,' '.join(words[:-1]),13,surface.TEXT,134)
            paint.text(x+54,y+11,words[-1],13,surface.TEXT,134)
        else:
            paint.text(x+54,y+20,name,13,surface.TEXT,134)


def draw(view):
    from . import equipment_staff as staff
    ctx = bpy.context
    if (ctx.window!=view['window'] or ctx.area!=view['area'] or ctx.region!=view['region']
            or view is not staff.DIALOG_VIEW):
        return
    form = view['operator']
    origin,scale = bounds(view,ctx)
    view.update(origin=origin,scale=scale,buttons={})
    surface.use_theme(ctx)
    previous = paint.FRAME
    gpu.state.blend_set('ALPHA')
    try:
        paint.FRAME = paint.empty_frame(scale,origin)
        paint.FRAME['atlas_session'] = view
        paint.panel_background(WIDTH,HEIGHT)
        paint.text(26,HEIGHT-36,'Assemble Voltaic Staff' if form.action=='CREATE' else 'Edit Voltaic Staff',20,surface.TEXT)
        paint.rect(16,HEIGHT-52,WIDTH-32,1,surface.EDGE)
        if form.action=='CREATE':
            paint.text(18,409,'Name',13,surface.MUTED)
            if view.get('name_edit'):
                manager_names.draw(None,view,66,398,271,form.name)
            else:
                hit(view,('name',None),(66,398,271,32))
                paint.text(76,409,form.name,14,surface.TEXT,250)
            paint.text(350,409,'Class',13,surface.MUTED)
            for i,grade in enumerate(('C','B','A','S')):
                box = (407+i*84,398,77,32)
                hit(view,('grade',grade),box,selected=form.grade==grade)
                label_center(grade,box,14,surface.TEXT)
        else:
            paint.text(18,409,form.name,16,surface.TEXT,610)
        paint.rounded_rect(*PREVIEW,surface.SURFACE,7)
        controls(view,form)
        paint.text(22,119,'Left-drag to pan · Right-drag to orbit · Scroll to zoom',11,surface.MUTED)
        for i,(field,name) in enumerate(zip(staff.COLOR_FIELDS,staff.COLOR_NAMES)):
            box = (18+i*146,67,139,33)
            hit(view,('colour',field),box)
            x,y,w,h=box
            rgb = Color(getattr(form,field)).from_scene_linear_to_srgb()
            paint.rounded_rect(x+7,y+6,23,21,(*rgb,1),4)
            paint.text(x+36,y+11,name,12,surface.TEXT,w-40)
        paint.rect(18,54,724,1,surface.EDGE)
        paint.text(18,23,view.get('error',''),12,(1,.72,.4,1),442)
        for x,w,label,action in ((474,99,'Cancel','cancel'),(581,161,'Add to draft' if form.action=='CREATE' else 'Apply to draft','accept')):
            box = (x,12,w,32)
            primary,_,ink = surface.primary_button_colors(surface.PRIMARY,surface.TEXT,paint.inside_box(*view['mouse'],box))
            hit(view,(action,None),box,colour=primary if action=='accept' else None)
            label_center(label,box,13,ink if action=='accept' else surface.TEXT)
        paint.flush_frame()
        parts = tuple(getattr(form,f) for f in staff_parts.PARTS)
        key = parts,form._colours()
        x,y,w,h = PREVIEW
        # Staff Builder and the inventory behind it can redraw in the same pass.
        stamp = key,view['camera'].revision,int(w*scale),int(h*scale)
        if view.get('render_stamp')!=stamp:
            view['render_target'] = equipment_orbit.render(key,view['camera'],w*scale,h*scale,'staff_builder',.58)
            view['render_stamp'] = stamp
        target = view['render_target']
        if target:
            gpu.state.blend_set('ALPHA')
            draw_texture_2d(target.texture_color,(origin[0]+x*scale,origin[1]+y*scale),w*scale,h*scale)
    finally:
        paint.FRAME = previous
        gpu.state.blend_set('NONE')


def modal(view,context,event):
    from . import equipment_staff as staff
    if view is not staff.DIALOG_VIEW or view is None:
        return {'CANCELLED'}
    if view['colour_popup']:
        return {'PASS_THROUGH'}
    form = view['operator']
    region = view['region']
    origin,scale = bounds(view,context)
    mx,my = event.mouse_x-region.x, event.mouse_y-region.y
    x,y = (mx-origin[0])/scale,(my-origin[1])/scale
    view['mouse'] = x,y
    pressed_colour = view.get('pressed_colour')
    if pressed_colour is not None:
        if event.type == 'LEFTMOUSE' and event.value == 'RELEASE':
            view.pop('pressed_colour')
            box = view['buttons'].get(('colour', pressed_colour))
            if box and paint.inside_box(x, y, box):
                bpy.ops.bbe.staff_colour('INVOKE_DEFAULT', field=pressed_colour)
        elif event.type in ('ESC', 'WINDOW_DEACTIVATE', 'RIGHTMOUSE'):
            view.pop('pressed_colour')
        view['area'].tag_redraw()
        return {'RUNNING_MODAL'}
    if view.get('name_edit'):
        def update(_session,text):
            form.name = staff.ship_core.clean_equipment_name(text)
            return True
        if manager_names.handle(view,update,context,event,mx,my):
            view['area'].tag_redraw()
            return {'RUNNING_MODAL'}
    if view['drag']:
        if event.type=='MOUSEMOVE':
            dx,dy = view['drag']
            view['position'] = mx-dx,my-dy
        elif event.type in ('LEFTMOUSE','ESC','WINDOW_DEACTIVATE'):
            view['drag']=None
    elif view['camera'].input(event,x,y,PREVIEW):
        pass
    elif event.value=='PRESS' and event.type=='LEFTMOUSE':
        clicked = next((action for action,box in view['buttons'].items() if paint.inside_box(x,y,box)),None)
        if clicked:
            action,value = clicked
            if action=='gallery':
                view['gallery'] = None if value==view['gallery'] else value
            elif action=='choose':
                setattr(form,view['gallery'],value)
                view['gallery'] = None
            elif action=='grade':
                form.grade=value
            elif action=='name':
                manager_names.start(view,form.name)
            elif action=='colour':
                # Open on release so a flipped popup cannot accept this same click.
                view['pressed_colour'] = value
            elif action=='accept':
                return form.execute(context)
            elif action=='cancel':
                form.cancel(context)
                return {'CANCELLED'}
        elif 0<=x<=WIDTH and HEIGHT-52<=y<=HEIGHT:
            view['drag'] = mx-origin[0],my-origin[1]
    elif event.value=='PRESS' and event.type=='ESC':
        if view['gallery']:
            view['gallery'] = None
        else:
            form.cancel(context)
            return {'CANCELLED'}
    elif event.value=='PRESS' and event.type in ('RET','NUMPAD_ENTER'):
        return form.execute(context)
    elif event.type!='MOUSEMOVE':
        return {'RUNNING_MODAL'}
    view['area'].tag_redraw()
    return {'RUNNING_MODAL'}
