from pathlib import Path
import sys, json
import numpy as np
import bpy
from mathutils import Matrix, Vector

sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_support import module
geo = module('shape_bend_geometry')


def quad(x0,x1,y0,y1,z=0):
    return [(x0,y0,z),(x1,y0,z),(x1,y1,z),(x0,y1,z)]


def make_surface(rects):
    return geo.fit([[polygon] for polygon in rects],(0,0,0),(0,0,1),(1,0,0))


def act(matrix, pt):
    return matrix@Vector(pt)


def move_grid(surface):
    cage = [Vector(v) for v in surface['grid']]
    for i,pt in enumerate(cage):
        pt.z += (i//2)**2*.12
    return cage


# Grips sit on the chosen broad faces, including at the stepped end of a strip.
stepped = make_surface([quad(0,1,-1,1), quad(1,2,-1,1,.1), quad(2,3,-1,1,.1)])
assert all(abs(p[2]) < 1e-7 for p in stepped['grid'][:2])
assert all(abs(p[2]-.1) < 1e-7 for p in stepped['grid'][-2:])
assert abs(stepped['centers'][-1][2] - .1) < 1e-7

# A slanted, tapered strip follows its own edges. A global rigid edit of this
# nonrectangular rest surface must move every tile by exactly that transform.
def limits(x):
    return .15*x-.3, .32*x+.7

def trapezoid(a,b):
    left0,right0=limits(a)
    left1,right1=limits(b)
    return [(a,left0,0),(b,left1,0),(b,right1,0),(a,right0,0)]
slope=Matrix.Rotation(.7,4,'X') @ Matrix.Rotation(.31,4,'Y')
origin=Vector((2,-8,11))
polys=[[[slope @ Vector(p)+origin for p in trapezoid(k,k+1)]] for k in range(4)]
taper=geo.fit(polys,origin,slope@Vector((0,0,1)),slope@Vector((1,0,0)))
for k,(a,b) in enumerate(zip(taper['grid'][::2],taper['grid'][1::2])):
    p,q=[slope.inverted() @ (Vector(v)-origin) for v in (a,b)]
    assert (p-Vector((k,limits(k)[0],0))).length<1e-5
    assert (q-Vector((k,limits(k)[1],0))).length<1e-5
pose=Matrix.Translation((14.,-5.,11.)) @ Matrix.Rotation(.81,4,'Y')
for shape in (taper,stepped):
    for pin in ('START','END','NONE'):
        solved=geo.solve(shape,[pose@Vector(p) for p in shape['grid']],pin)
        assert all(max(abs(a-b) for r,s in zip(m,pose) for a,b in zip(r,s))<1e-4 for m in solved)
straight=make_surface([quad(0,4,-1,1)])
assert straight['grid']==[list(p) for x in range(5) for p in ((x,-1,0),(x,1,0))]
print('PASS face edges, tilted taper, stepped face depths and rigid transformations')

# Three panels with mixed widths and a deliberate overlap at the center seam.
sheet = make_surface([quad(0,1,-1,1),quad(1,2.05,-1.1,1.1),quad(2,3,-.7,.7)])
assert len(sheet['seams'])==2
assert abs(sum((Vector(b)-Vector(a)).length for a,b in sheet['outline'])-10.4) < .15
rest = geo.solve(json.loads(json.dumps(sheet)),sheet['grid'])
for m,p in zip(rest,sheet['centers']): assert (act(m,p)-Vector(p)).length < 1e-6
for pin in ('START','END','NONE'):
    grid = move_grid(sheet)
    if pin in ('START','END'):
        endpoints = slice(0,2) if pin=='START' else slice(-2,None)
        grid[endpoints] = list(map(Vector,sheet['grid'][endpoints]))
    transforms = geo.solve(sheet,grid,pin)
    for (i,j),(a,b) in zip(sheet['pairs'],sheet['seams']):
        # Both endpoints of a true crosswise hinge remain together for a simple fold.
        for pt in (a,b): assert (act(transforms[i],pt)-act(transforms[j],pt)).length<1e-5
    if pin in ('START','END'):
        n=0 if pin=='START' else -1
        pinned=sheet['polygons'][n]
        x=pinned[0][0] if pin=='START' else 3
        for pt in pinned:
            if abs(pt[0]-x)<1e-5: assert (act(transforms[n],pt)-Vector(pt)).length<1e-5
# Twist the two rails independently. Panel normals and bank should change.
cage = move_grid(sheet)
for i in range(1,len(cage),2):
    cage[i].z += i/len(cage)
twisted = geo.solve(sheet,cage)
assert abs((twisted[-1].to_3x3()@Vector((0,1,0))).z)>.05
# A fork is a cut in the union of three rectangles, with two inward vertical
# edges and a horizontal lip. The outline must not bridge the cut.
fork=make_surface([quad(0,2,-1,1),quad(2,3,-1,-.3),quad(2,3,.3,1)])
assert not any((p[0]>2.9 and q[0]>2.9 and p[1]*q[1]<0) for p,q in fork['outline'])
assert any((abs(p[0]-2)<1e-5 and abs(q[0]-2)<1e-5 and p[1]*q[1]<0) for p,q in fork['outline'])
# The center grip of the fork must land on one of its prongs.
end=fork['grid'][-2:]
assert abs(sum(p[1] for p in end)*.5)>=.3-1e-6
# Overlapping front/back triangles cross away from every input X coordinate.
# The shell silhouette has a V notch and covers 6.75 of its 9 square units.
left=[(0,0,0),(3,0,0),(0,3,0)]
right=[(3,3,.01),(3,0,.01),(0,0,.01)]
basis=np.asarray(((1.,0.),(0.,1.),(0.,0.)))
hull,tiles,convex=geo._project_region([left,right,left[::-1],right[::-1]],np.zeros(3),basis)
assert not convex and abs(sum(geo._area2(t) for t in tiles)*.5-6.75)<1e-5
# Reference preserves cage coordinates across subdivision.
refit=geo.fit([[quad(0,.5,-1,1)],[quad(.5,1,-1,1)]],(9,9,9),(1,0,0),reference=sheet)
assert refit['grid']==sheet['grid']
try:
    geo.points_plane([(0,0,0),(1,0,0),(2,0,0)])
    assert False
except ValueError: pass
print("PASS ribbon footprint, fork, both hinge endpoints, banked faces, both pinned ends and reference cage")

# A notch in a single native face and a hole in a triangulated panel must stay empty.
notched=[(0,0,0),(3,0,0),(3,1,0),(2,1,0),(2,.4,0),(1,.4,0),(1,1,0),(0,1,0)]
region = make_surface([notched])
assert region['convex'] == [False]
assert abs(sum((Vector(a)-Vector(b)).length for a,b in region['outline'])-9.2)<.0001
hole=geo.fit([[quad(0,3,0,1),quad(0,3,2,3),quad(0,1,1,2),quad(2,3,1,2)]],
             (0,0,0),(0,0,1),(1,0,0))
assert hole['convex'] == [False]
assert abs(sum((Vector(a)-Vector(b)).length for a,b in hole['outline'])-16)<.0001
# Pinning the end of an already translated cage must preserve that endpoint.
shift=Vector((8,-2,4))
for m,pt in zip(geo.solve(sheet,[Vector(p)+shift for p in sheet['grid']],pin='END'),sheet['centers']):
    assert (act(m,pt)-Vector(pt)-shift).length<1e-5
print("PASS concave face, inner rim and pin at edited pose")

try:
    make_surface([quad(0,1,-1,1),quad(0,1,-1,1,5)])
    assert False
except ValueError as error:
    assert "different depths" in str(error)
print("PASS stacked sheets rejected")

# A single panel across each row must still respond to the outermost controls.
sheet = geo.fit([[quad(i,i+1,-1,1)] for i in range(5)],(0,0,0),(0,0,1),(1,0,0),columns=5)
for col in (0,4):
    cage = [Vector(p) for p in sheet['grid']]
    cage[10+col].z += .4
    delta = geo.solve(sheet,cage,'NONE')[2]
    assert act(delta,cage[10+col]).z > act(delta,cage[14-col]).z
print('PASS wide panels respond to both fabric edges')

# A rotated, nearly square patch with hairline gaps still gets one full grid.
rotation = Matrix.Rotation(.53,4,'Z')
patch = [[[rotation @ Vector(pt) for pt in quad(i,i+.99,j,j+.99)]] for i in range(4) for j in range(4)]
surface = geo.fit(patch,(0,0,0),(0,0,1),columns=5)
grid = np.array(surface['grid']).reshape(5,5,3)
assert np.linalg.norm(grid[:,-1]-grid[:,0],axis=1).min()>3.95
assert np.linalg.norm(grid[-1,2]-grid[0,2])>3.95
print('PASS rotated multi-row fabric grid with small seams')
