from coll import *
# closing plug for the fork slot, carried by the hood. rack coordinates
def bx3(a,b): return BRepPrimAPI_MakeBox(gp_Pnt(*a),gp_Pnt(*b)).Shape()
try: BRepPrimAPI_MakeBox
except NameError: from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.BRepExtrema import BRepExtrema_DistShapeShape as D
near=[a for a in I if a[4][3]>280]
print(sorted({(a[0],a[2],tuple(round(v,1) for v in a[4])) for a in near}))
for nm,p in {'plug to z 84, y -29..-80, top 130':bx3((306.1,-80,84),(350.9,-29,130)),'top 150':bx3((306.1,-80,84),(350.9,-33,150))}.items():
    print(nm)
    for a in near:
        if a[2]:
            v=common(p,a[3]); d=D(p,a[3]).Value()
            if d<4: print('  hood',a[0],a[1],'overlap',round(v),'gap',round(d,2))
    for g in (0,1,2,3,5,8,12,18,25,35,50,70,90,110,130,150,165,174.62):
        x=rot(p,g); m=sorted((round(D(x,a[3]).Value(),2),a[0]) for a in I if not a[2] and ov(box(x),a[4],12))[:3]; print('  ',g,m)
