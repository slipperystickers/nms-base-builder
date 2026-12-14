"""Viewport controls shared by the surface picker and live shell editor."""
import math
import textwrap
import numpy as np
import bpy
import gpu
from bpy_extras import view3d_utils as view
from gpu_extras.batch import batch_for_shader
from mathutils import Vector

from . import curve_widgets as ui, i18n, shape_grid
from .shape_bend_hover import visible_hit

GOLD = (1.,.71,.27,1)
MINT = (.31,.89,.80,1)
DARK = (.055,.075,.12,1)
BRUSHES = ('GRAB','PUSH','PULL','INFLATE','FLATTEN','SMOOTH')


class Card:
    """Place and hit-test the same scaled rectangles, including on small screens."""
    def __init__(self,owner,context):
        from .shape_bend_ui import panel
        self.rows = []
        self.buttons = {}
        self.owner = owner
        self.height = 60
        live = owner.live
        if live:
            self.compose(live)
        elif owner.mode == 'SELECT':
            self.title = 'Choose parts'
            self.note = 'Select a shape, a group or multiple parts in the viewport. Shift adds to the selection.'
            self.row(('USE','Use selection'),active='USE',height=32)
        else:
            self.title = 'Choose a surface'
            self.note = ('Start with the whole shell, or paint the area to change. Done replaces the shape controls with a surface grid.'
                         if owner.shell else 'Click a highlighted flat face, or choose a curved surface above.')
            if not owner.shell:
                self.row(('FACE','Flat face'),active='FACE')
            self.row(('WHOLE','Entire surface'),('PAINT','Paint area'),active='WHOLE' if owner.shell else '',height=32)
            if owner.has_group:
                self.note += ' Done opens the group into editable parts.'
            if owner.has_shape and not owner.shell:
                self.note += ' Binding replaces the shape controls.'
        self.message = textwrap.wrap(i18n.interface(owner.notice or self.note),width=43)
        from . import wasd_navigation
        prefs = wasd_navigation.preferences(context)
        hint = 'MMB orbit · Shift+MMB pan'
        if prefs and prefs.bbe_wasd_enabled:
            hint += ' · RMB + WASD'
        if live:
            hint += ' · F frame'
        self.message.append(i18n.interface(hint))
        self.height += 14*len(self.message)+14
        if not live:
            self.row(('CANCEL','Cancel'))
        elif live.tool=='PAINT':
            self.row(('CANCEL','Cancel'),('ACCEPT','Edit area'),active='ACCEPT')
        else:
            self.row(('CANCEL','Cancel'),('DONE','Done'),active='DONE',height=31)
        self.height += 8
        self.rect = x,y,w,h,s = panel(context,self.height)
        self.buttons['MOVE'] = (x,y+h-51*s,w,51*s)
        for top,height,items,active in self.rows:
            cell = (w-24*s-5*s*(len(items)-1))/len(items)
            for j,(key,label) in enumerate(items):
                self.buttons[key] = (x+12*s+j*(cell+5*s),y+h-(top+height)*s,cell,height*s)

    def row(self,*items,active='',height=26):
        self.rows.append((self.height,height,items,active))
        self.height += height+5

    def compose(self,live):
        state = live.state
        self.title = 'Surface Grid'
        paint = live.tool=='PAINT'
        if paint:
            self.row(('ADD','Paint'),('ERASE','Erase'),('CLEAR','Clear'),active=live.paint)
            self.note = 'Brush to select. Hold Ctrl to erase.' + (' Amber marks the pinned border.' if state.pin else '')
        else:
            self.row(('GRID','Grid'),('SCULPT','Sculpt'),active=live.tool,height=30)
            self.row(('WHOLE','Entire surface'),('PAINT','Paint area'),active='WHOLE' if state.mask.all() else 'PAINT')
            if live.tool=='GRID':
                self.row(('LESS','− Fewer'),('DENSITY',f'{len(live.ids)} points'),('MORE','More +'))
                self.note = 'Drag a dot to reshape. X / Y / Z locks an axis. Ctrl drags along the surface normal.'
            else:
                for trio in (BRUSHES[:3],BRUSHES[3:]):
                    self.row(*[(b,b.title()) for b in trio],active=live.brush)
                self.note = 'Brush the surface. Shift smooths. Ctrl reverses push, pull and inflate.'
                if live.brush=='GRAB':
                    self.note = 'Drag the surface. Ctrl moves along the normal. Shift smooths.'
                self.slider('STRENGTH','Strength',live.strength,f'{live.strength:.0%}')
        target = live.drag[1] if live.drag else live.hover
        radius = live.radius_at(target) if target is not None else live.radius
        label = 'Local radius' if target is not None else 'Radius'
        self.slider('RADIUS',label,live.radius_position(),f'{radius:.2f}')
        if paint:
            self.row(('PIN','Pin border'),active=state.pin)
            self.row(('UNDO','Undo'),('REDO','Redo'))
            return
        self.row(('PIN','Pin border'),active=state.pin)
        self.row(('FILL','Fill gaps'),active=state.fill)
        if state.can_refine:
            self.row(('AUTO','Auto refine'),active=state.auto)
        else:
            label = 'No panels to refine' if not state.eligible.any() else 'Panel limit reached'
            self.row(('FIXED',label))
        self.height += 4
        actions = [('UNDO','Undo'),('REDO','Redo')]
        if state.rig:
            actions.append(('RELEASE','Release'))
        self.row(*actions)

    def slider(self,key,label,fraction,value):
        self.row((key,(label,fraction,value)),height=32)

    def hit(self,mouse):
        return next((key for key,(x,y,w,h) in self.buttons.items()
                     if x<=mouse.x<=x+w and y<=mouse.y<=y+h),None)

    def contains(self,mouse):
        x,y,w,h,_ = self.rect
        return x<=mouse.x<=x+w and y<=mouse.y<=y+h

    def draw(self,shader):
        x,y,w,h,s = self.rect
        top = y+h
        ui.rounded(shader,x+2*s,y-4*s,w,h,15*s,(0,0,0,.24))
        ui.rounded(shader,x,y,w,h,15*s,ui.EDGE)
        ui.rounded(shader,x+s,y+s,w-2*s,h-2*s,14*s,ui.INK)
        ui.rounded(shader,x+7*s,top-51*s,w-14*s,44*s,10*s,ui.HEADER)
        # A miniature curved net doubles as the card's drag handle.
        for r in range(3):
            for c in range(3):
                def pt(i,j):
                    return (x+(18+11*i+2*j)*s,top-(24+8*j-4*abs(i-1)-2*i)*s)
                if c:ui.line(shader,pt(c-1,r),pt(c,r),1.3*s,ui.CYAN)
                if r:ui.line(shader,pt(c,r-1),pt(c,r),1.3*s,ui.CYAN)
                ui.disc(shader,*pt(c,r),1.65*s,MINT)
        ui.text('SHAPE STUDIO',x+57*s,top-23*s,10*s,ui.MUTED)
        ui.text(i18n.interface(self.title),x+57*s,top-41*s,14*s,ui.TEXT)
        live = self.owner.live
        if live:
            st = live.state
            count = int(st.mask.sum()) if live.tool=='PAINT' else st.count
            suffix = 'selected' if live.tool=='PAINT' else 'parts'
            ui.text(f'{count:,} '+suffix,x+w-16*s,top-33*s,10*s,ui.CYAN,align='RIGHT')
        mouse = self.owner.mouse
        hover = self.hit(mouse) if mouse is not None else ''
        for offset,height,items,active in self.rows:
            for key,label in items:
                bx,by,bw,bh = self.buttons[key]
                button = active==key
                color = ui.PURPLE if button else ui.BUTTON
                if hover==key:
                    color = ui.mix(color,ui.TEXT,.12)
                ui.rounded(shader,bx,by,bw,bh,7*s,color)
                if isinstance(label,tuple):
                    title,fraction,value = label
                    ui.text(title,bx+8*s,by+15*s,11*s,ui.TEXT)
                    ui.text(value,bx+bw-8*s,by+15*s,11*s,ui.CYAN,align='RIGHT')
                    filled = (bw-20*s)*fraction
                    ui.rounded(shader,bx+10*s,by+6*s,bw-20*s,3*s,1.5*s,ui.TRACK)
                    ui.rounded(shader,bx+10*s,by+6*s,max(1.,filled),3*s,1.5*s,ui.PURPLE)
                    ui.disc(shader,bx+10*s+filled,by+7.5*s,4*s,ui.CYAN)
                elif isinstance(active, bool):
                    ui.text(i18n.interface(label),bx+9*s,by+9*s,11*s,ui.TEXT)
                    if key=='AUTO':
                        added = live.state.count-len(live.state.parts)
                        if added>0:
                            ui.text(f'+{added} parts',bx+bw-92*s,by+9*s,10*s,ui.CYAN,align='RIGHT')
                    ui.text('On' if active else 'Off',bx+bw-53*s,by+9*s,10*s,ui.TEXT,align='RIGHT')
                    ui.rounded(shader,bx+bw-44*s,by+5*s,35*s,16*s,8*s,ui.PURPLE if active else ui.TRACK)
                    ui.disc(shader,bx+bw-(17 if active else 36)*s,by+13*s,6*s,ui.TEXT if active else ui.MUTED)
                else:
                    ui.text(i18n.interface(label),bx+bw*.5,by+bh*.5-4*s,11*s,
                            ui.SELECTED if button else ui.TEXT,align='CENTER')
        base = self.buttons['CANCEL'][1]+self.buttons['CANCEL'][3]
        for i,line in enumerate(reversed(self.message)):
            color = ui.CYAN if i==0 else GOLD if self.owner.notice else ui.MUTED
            ui.text(line,x+13*s,base+(10+14*i)*s,(10 if i==0 else 11)*s,color)


def dots(shader,xy,radius,color):
    if not len(xy):
        return
    theta = np.linspace(0,2*math.pi,11)
    rim = np.stack((np.cos(theta),np.sin(theta)),axis=1)*radius
    fan = np.stack((np.zeros_like(rim[:-1]),rim[:-1],rim[1:]),axis=1).reshape(-1,2)
    coords = (xy[:,None,:]+fan[None,:,:]).reshape(-1,2)
    shader.bind()
    shader.uniform_float('color',color)
    batch_for_shader(shader,'TRIS',{'pos':coords.astype('f')}).draw(shader)


class Live:
    def __init__(self,state,paint=False):
        self.state = state
        self.tool = 'PAINT' if paint else 'GRID'
        self.brush = 'GRAB'
        self.paint = 'ADD'
        self.radius = state.grid.radius
        self.strength = .4
        self.history,self.future = [],[]
        self.drag = None
        self.hover = None
        self.axis = None
        self.slider = None
        if paint:
            state.mask[:] = False
            state.pin = True
        self.refresh()

    def radius_at(self,index):
        distance = 0.
        if self.drag and self.drag[3]=='GRAB':
            distance = np.linalg.norm(self.state.points[index]-self.drag[0][0][index])
        elif self.tool=='SCULPT' and self.brush!='GRAB':
            distance = np.linalg.norm(self.state.points[index]-self.state.grid.centers[index])
        return self.state.grid.influence(index,self.radius,distance)

    def radius_position(self):
        return float(np.clip(math.log(self.radius/self.state.grid.spacing*2,32),0.,1.))

    def refresh(self):
        st = self.state
        self.ids,self.links = st.grid.controls(st.density,st.mask)
        self.paths = st.grid.paths(st.density,st.mask)
        self.pinned = st.grid.pins(st.mask) if st.pin else np.zeros(len(st.parts),bool)
        # On a narrow patch a coarse net may hit only the pinned rim.
        movable = st.mask & ~self.pinned
        if movable.any() and not movable[self.ids].any():
            center = st.points[movable].mean(axis=0)
            closest = np.argmin(np.linalg.norm(st.points[movable]-center,axis=1))
            self.ids = np.append(self.ids,np.flatnonzero(movable)[closest])
        self.hover = None

    def remember(self,state):
        self.history.append(state)
        del self.history[:-24]
        self.future.clear()

    def undo(self,context,back=True):
        source,dest = (self.history,self.future) if back else (self.future,self.history)
        if source:
            dest.append(self.state.snapshot())
            self.state.restore(context,source.pop())
            if not self.state.mask.any():
                self.tool = 'PAINT'
            self.refresh()

    def project(self,context):
        st = self.state
        rv = context.region_data
        matrix = np.asarray(rv.perspective_matrix)
        clip = st.points@matrix[:,:3].T+matrix[:,3]
        visible = clip[:,3]>1.e-6
        screen = (.5+.5*clip[:,:2]/np.maximum(1.e-6,clip[:,3:]))*[context.region.width,context.region.height]
        camera = rv.view_matrix.inverted()
        direction = np.asarray(camera.translation)-st.points if rv.is_perspective else np.asarray(camera.col[2][:3])
        facing = np.sum(st.normals*direction,axis=1)
        # A one-sided panel sheet is editable from either side.
        if (facing>0).any() and (facing<0).any():
            visible &= facing>0
        return screen,visible

    def draw(self,context,shader,mouse,s):
        st = self.state
        screen,visible = self.project(context)
        if self.tool=='GRID' and self.drag:
            # Keep dense nets out of the way while inspecting the live fit.
            grip = screen[[self.drag[1]]]
            dots(shader,grip,6*s,DARK)
            dots(shader,grip,4*s,MINT)
            return
        if self.tool=='GRID':
            lines = self.paths[visible[self.paths].all(axis=1)]
            if len(lines):
                shader.bind()
                shader.uniform_float('color',(.19,.74,.82,.7))
                batch_for_shader(shader,'LINES',{'pos':screen[lines.ravel()].astype('f')}).draw(shader)
            ids = self.ids[visible[self.ids]]
            dots(shader,screen[ids],5.3*s,DARK)
            dots(shader,screen[ids],3.6*s,MINT)
            if self.hover is not None:
                dots(shader,screen[[self.hover]],6*s,ui.CYAN)
        elif self.tool=='PAINT':
            dots(shader,screen[visible&st.mask],5.5*s,DARK)
            dots(shader,screen[visible&st.mask],4*s,MINT)
        if st.pin:
            dots(shader,screen[visible&self.pinned],3.3*s,GOLD)
        if self.tool!='GRID' and mouse is not None and self.hover is not None:
            center = Vector(st.points[self.hover])
            right = context.region_data.view_rotation @ Vector((self.radius_at(self.hover),0,0))
            a,b = [view.location_3d_to_region_2d(context.region,context.region_data,p) for p in (center,center+right)]
            if a is not None and b is not None:
                radius = (a-b).length
                t = np.linspace(0,2*math.pi,65)
                ring = np.stack((np.cos(t),np.sin(t)),axis=1)*radius+np.asarray(mouse)
                shader.bind()
                shader.uniform_float('color',GOLD if self.tool=='PAINT' and self.paint=='ERASE' else MINT)
                batch_for_shader(shader,'LINE_STRIP',{'pos':ring.astype('f')}).draw(shader)

    def index_at(self,context,mouse):
        st = self.state
        if self.tool=='GRID':
            screen,visible = self.project(context)
            ids = self.ids[visible[self.ids]]
            if len(ids):
                dist = np.linalg.norm(screen[ids]-np.asarray(mouse),axis=1)
                if dist.min()<12*context.preferences.system.ui_scale:
                    return int(ids[dist.argmin()])
            return None
        hit,_,_,_,obj,_ = visible_hit(context,mouse)
        if hit:
            obj = obj.original
            while obj:
                if obj in st.lookup:
                    return st.lookup[obj]
                obj = obj.parent
        return None

    def action(self,context,key):
        st = self.state
        if key in ('GRID','SCULPT'):
            self.tool = key
        elif key in BRUSHES:
            self.brush = key
        elif key in ('ADD','ERASE'):
            self.paint = key
        elif key in ('UNDO','REDO'):
            self.undo(context,key=='UNDO')
            return
        elif key=='ACCEPT':
            if not st.mask.any():
                raise ValueError('Paint some panels first.')
            if self.pinned.sum()==st.mask.sum():
                raise ValueError('All selected parts are pinned. Paint a wider area or turn Pin border off.')
            self.tool = 'GRID'
        elif key=='DONE':
            st.commit(context)
            return {'FINISHED'}
        elif key=='RELEASE':
            st.commit(context)
            shape_grid.release(context,st.rig)
            return {'FINISHED'}
        elif key in ('LESS','MORE','WHOLE','PAINT','CLEAR','PIN','AUTO','FILL'):
            self.remember(st.snapshot())
            if key in ('LESS','MORE'):
                st.density = min(15,max(2,st.density+(1 if key=='MORE' else -1)))
            elif key=='PAINT':
                self.tool = 'PAINT'
                if st.mask.all():
                    st.mask[:] = False
                self.paint = 'ADD'
                st.pin = True
            elif key=='CLEAR':
                st.mask[:] = False
            elif key=='WHOLE':
                st.mask[:] = True
                st.pin = False
            elif key=='PIN':
                st.pin = not st.pin
            elif key=='AUTO':
                st.auto = not st.auto
                st.refresh_preview(context)
            elif key=='FILL':
                st.fill = not st.fill
                st.apply(context,st.points.copy())
        self.refresh()

    def dab(self,context,event,mouse):
        st = self.state
        start,index,origin,mode = self.drag
        if mode=='GRAB':
            point = Vector(start[0][index])
            if event.ctrl:
                v = context.region_data.view_rotation @ Vector((1,0,0))
                a,b = [view.location_3d_to_region_2d(context.region,context.region_data,p) for p in (point,point+v)]
                if a is None or b is None:
                    return
                delta = Vector(start[1][index])*(mouse.y-origin.y)/max(.001,(a-b).length)
            else:
                def world(xy):
                    return view.region_2d_to_location_3d(context.region,context.region_data,xy,point)
                delta = world(mouse)-world(origin)
                if self.axis:
                    axis = Vector((0,0,0))
                    axis['XYZ'.index(self.axis)] = 1.
                    delta = axis*delta.dot(axis)
            if event.shift and self.tool=='GRID':
                delta *= .1
            points = st.grid.move(start[0],index,np.asarray(delta),self.radius,mask=st.mask,pin=st.pin)
            st.apply(context,points)
            return
        index = self.index_at(context,mouse)
        self.hover = index
        if index is None:
            return
        if mode=='PAINT':
            value = (self.paint=='ADD') != event.ctrl
            st.mask[st.grid.distances(index)<=st.grid.influence(index,self.radius)] = value
            self.pinned = st.grid.pins(st.mask) if st.pin else np.zeros_like(st.mask)
            return
        if st.mask[index] and not self.pinned[index]:
            if event.ctrl:
                mode = {'PUSH':'PULL','PULL':'PUSH','INFLATE':'DEFLATE'}.get(mode,mode)
            points = st.grid.brush(st.points,index,mode,self.radius,self.strength,mask=st.mask,pin=st.pin)
            st.apply(context,points)

    def end_stroke(self):
        if self.drag:
            self.remember(self.drag[0])
            self.drag = None
            self.refresh()

    def frame(self,context):
        # Blender's normal Frame Selected has no selection during live preview.
        from . import import_view
        st = self.state
        mask = st.mask if st.mask.any() else None
        objects = (obj for obj,i in st.lookup.items()
                   if not obj.hide_viewport and (mask is None or mask[i]))
        bounds = import_view.object_bounds(objects,context.evaluated_depsgraph_get())
        if bounds:
            import_view.frame_region(context.space_data,context.region,bounds)

    def handle(self,owner,context,event,mouse):
        card = Card(owner,context)
        if self.slider:
            x,y,w,h = card.buttons[self.slider]
            f = max(0.,min(1.,(mouse.x-x)/w))
            if self.slider=='RADIUS':
                self.radius = self.state.grid.spacing*.5*32**f
            else:
                self.strength = max(.01,f)
            if event.type=='LEFTMOUSE' and event.value=='RELEASE':
                self.slider = None
            return None
        if self.drag:
            if event.type=='LEFTMOUSE' and event.value=='RELEASE':
                self.end_stroke()
            elif event.type in {'X','Y','Z'} and event.value=='PRESS':
                self.axis = None if self.axis==event.type else event.type
                self.dab(context,event,mouse)
            elif event.type=='MOUSEMOVE':
                if self.drag[3]=='GRAB' or (mouse-self.last).length>=5:
                    self.last = mouse.copy()
                    self.dab(context,event,mouse)
            return None
        if event.type=='MOUSEMOVE':
            self.hover = None if card.contains(mouse) else self.index_at(context,mouse)
            return {'PASS_THROUGH'}
        if event.value=='PRESS' and event.ctrl and event.type=='Z':
            self.undo(context,not event.shift)
            return None
        if event.value=='PRESS' and event.type in {'LEFT_BRACKET','RIGHT_BRACKET'}:
            self.radius = self.state.grid.spacing*.5*32**np.clip(
                self.radius_position()+(.055 if event.type=='RIGHT_BRACKET' else -.055),0.,1.)
            return None
        if event.type!='LEFTMOUSE' or event.value!='PRESS':
            return None
        owner.notice = ''
        if card.contains(mouse):
            key = card.hit(mouse)
            if key=='MOVE':
                x,y,w,h,s = card.rect
                owner.move_start = mouse,Vector((x,y+h))
            elif key=='CANCEL':
                owner.finish()
                return {'CANCELLED'}
            elif key in {'RADIUS','STRENGTH'}:
                self.slider = key
                return self.handle(owner,context,event,mouse)
            elif key=='FIXED':
                owner.notice = ('Only flat building panels can be split. Other parts stay intact.'
                                if not self.state.eligible.any() else 'No room for a panel split within the grid limit.')
            elif key:
                return self.action(context,key)
            return None
        index = self.index_at(context,mouse)
        if index is None:
            raise ValueError('Drag a visible dot on the grid.' if self.tool=='GRID' else 'Brush over a selected part.')
        if self.tool!='PAINT' and (not self.state.mask[index] or self.pinned[index]):
            raise ValueError('That part is outside the editable area or pinned.')
        mode = self.tool if self.tool=='PAINT' else ('GRAB' if self.tool=='GRID' else 'SMOOTH' if event.shift else self.brush)
        self.axis = None
        self.last = mouse.copy()
        self.drag = (self.state.snapshot(),index,mouse.copy(),mode)
        if mode!='GRAB':
            self.dab(context,event,mouse)
        return None