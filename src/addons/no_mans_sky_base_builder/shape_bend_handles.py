"""Face-relative controls for the editable bend grid."""
from mathutils import Vector


AXES = (
    ('LENGTH', 'Length', (.38, .85, .95, 1)),
    ('WIDTH', 'Width', (.94, .68, .25, 1)),
    ('LIFT', 'Lift', (.72, .56, 1., 1)),
)


def frame(points, row, side, columns=2):
    """Use both local grid tangents, including at interior controls."""
    col = max(0,side)
    def at(r):
        a = r*columns
        return (points[a]+points[a+columns-1])*.5 if side==-1 else points[a+col]
    a = row*columns
    width = (points[a+min(columns-1,col+1)]-points[a+max(0,col-1)])
    length = (at(min(len(points)//columns-1,row+1))-at(max(0,row-1))).normalized()
    normal = length.cross(width).normalized()
    return at(row), (length, normal.cross(length), normal)


def view_pixel_vectors(context, origin):
    """World-space right/up vectors for one pixel of free drag at the grip depth."""
    region, rv = context.region, context.region_data
    depth = (rv.perspective_matrix @ Vector((*origin, 1))).w
    if depth < 1e-8:
        return None
    window = rv.window_matrix
    right = 2*depth / (region.width * window[0][0])
    up = 2*depth / (region.height * window[1][1])
    return rv.view_rotation @ Vector((right, 0, 0)), rv.view_rotation @ Vector((0, up, 0))


def screen_axes(context, origin, axes):
    """Project local directions at the active grip, including a face-on depth control.

    Values are (direction displayed, drag direction, world units per pixel, end-on).
    A depth knob sits beside the point and responds to a vertical mouse drag.
    """
    region, rv3d = context.region, context.region_data
    projection = rv3d.perspective_matrix
    clip = projection @ Vector((*origin, 1))
    if clip.w < 1e-8:
        return []
    # Differentiate the projection at this grip. In orthographic views the
    # far clip plane can be kilometers away, making ray unprojection too
    # imprecise to measure a single pixel by subtracting world locations.
    def pixels_per_unit(axis):
        step = projection @ Vector((*axis, 0))
        return Vector(((step.x - clip.x/clip.w * step.w) * region.width,
                       (step.y - clip.y/clip.w * step.w) * region.height)) / (2*clip.w)

    right = rv3d.view_rotation @ Vector((1, 0, 0))
    density = pixels_per_unit(right).length
    if density < 1e-8:
        return []
    unit = 1 / density
    projected = [pixels_per_unit(axis) * unit for axis in axes]
    handles = []
    for i, delta in enumerate(projected):
        # Very short projected axes amplify a few pixels into a deep fold.
        # A vertical drag gives the end-on handle the same sensitivity as a face-on one.
        if delta.length < .35:
            others = sum((v.normalized() for j, v in enumerate(projected) if j != i), Vector((0, 0)))
            offset = -others.normalized() if others.length > .2 else Vector((.707, .707))
            handles.append((offset, Vector((0, 1)), unit, True))
        else:
            direction = delta.normalized()
            # Edge-on views can superimpose two axis arrows. Show the other end
            # of the second axis, preserving physical motion along either shaft.
            display = direction
            if any(display.dot(existing[0]) > .95 for existing in handles):
                display = -direction
            handles.append((display, direction, unit/max(.5, delta.length), False))
    return handles
