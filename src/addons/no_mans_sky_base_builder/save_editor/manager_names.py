"""Inline name fields shared by the ship and multi-tool panels."""
import blf

from .. import menu_surface as surface, string_field


def start(session, value):
    session['name_edit'] = dict(original=value, text=value, anchor=0, caret=len(value))
    session['error'] = ''


def pending(session):
    edit = session.get('name_edit')
    return bool(edit and edit['text'] != edit['original'])


def draw(ui, session, x, y, width, title):
    from . import ship_management as paint
    frame = paint.FRAME
    edit = session.get('name_edit')
    if edit is None:
        blf.size(0, 18)
        text_width = min(width-33, blf.dimensions(0,title)[0]+2)
        paint.text(x,y+9,title,18,surface.TEXT,text_width)
        px = x+text_width+5
        paint.rounded_rect(px,y+1,26,27,surface.HOVER,5)
        # Three triangles make a pen and nib at every viewport scale.
        points = ((7,7),(8,12),(12,8), (8,13),(16,21),(20,17), (20,17),(12,9),(8,13))
        frame['pos'].extend((px+a,y+b) for a,b in points)
        frame['colour'].extend([surface.TEXT]*len(points))
        ui._buttons.append((x,y,px+26-x,30,('rename',None)))
        return
    paint.rounded_rect(x,y,width,30,surface.ACCENT,5)
    paint.rounded_rect(x+1,y+1,width-2,28,surface.INK,4)
    scale = frame['scale']
    ox,oy = frame['origin']
    first,visible,left,anchor,caret = string_field.text_geometry(edit,scale,x*scale,width*scale)
    lo,hi = sorted((anchor/scale,caret/scale))
    if hi>lo:
        paint.rounded_rect(lo,y+4,hi-lo,22,surface.HOVER,2)
    paint.text(left/scale,y+9,visible,13,surface.TEXT,width-12)
    paint.rect(caret/scale,y+6,1.3,18,surface.ACCENT)
    edit['geometry'] = (ox+x*scale,oy+y*scale,width*scale,30*scale,first,visible,ox+left,scale)


def commit(session, setter):
    edit = session.get('name_edit')
    if not edit:
        return True
    try:
        if edit['text'] != edit['original'] and setter(session,edit['text']):
            session['dirty'] = True
    except ValueError as exc:
        session['error'] = str(exc)
        return False
    session.pop('name_edit')
    session['error'] = ''
    return True


def handle(session, setter, context, event, mx, my):
    edit = session.get('name_edit')
    if not edit:
        return False
    if event.value != 'PRESS':
        return True
    if event.type in ('ESC','RIGHTMOUSE'):
        session.pop('name_edit')
        session['error'] = ''
    elif event.type == 'LEFTMOUSE':
        if 'geometry' in edit:
            x,y,w,h,first,visible,left,scale = edit['geometry']
            if x<=mx<=x+w and y<=my<=y+h:
                blf.size(0,round(13*scale))
                caret = first+min(range(len(visible)+1), key=lambda i: abs(left+blf.dimensions(0,visible[:i])[0]-mx))
                edit['caret'] = caret
                if not event.shift:
                    edit['anchor'] = caret
                return True
        return not commit(session,setter)
    elif event.type in ('RET','NUMPAD_ENTER','TAB'):
        commit(session,setter)
    else:
        string_field.handle_key(edit,context,event)
    return True
