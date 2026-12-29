import json,math
from occ import *
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox as BX, BRepPrimAPI_MakeCylinder as CY
from OCP.BRepExtrema import BRepExtrema_DistShapeShape as DS
from OCP.gp import *
R=json.load(open('feil.json'))['parts']; b={p['key']:build(p) for p in R}
bx=lambda x0,y0,z0,x1,y1,z1:BX(gp_Pnt(x0,y0,z0),gp_Pnt(x1,y1,z1)).Shape()
cy=lambda p,d,r,h:CY(gp_Ax2(gp_Pnt(*p),gp_Dir(*d)),r,h).Shape()
cm=lambda a,c:round(vol(CM(a,c).Shape()),2)
S=cy((-330,0,6),(1,0,0),6,660); FILE=bx(-10,-90,11,10,90,16)
for p in R:
    s=b[p['key']]; print(p['key'],round(vol(s)),[round(v,2) for v in box(s)])
    for m in p['places']:
        w=put(s,m); print('  Welle drueckt an mit mm3',cm(w,S),'Feile',cm(w,put(FILE,m)),'Stifte',[cm(w,put(cy((-10,y,8.5),(1,0,0),2.5,20),m)) for y in(10.3,-10.3)],'Welle/Stift',cm(S,put(cy((-10,10.3,8.5),(1,0,0),2.5,20),m)),'Kopf M6',[cm(w,put(cy((x,y,8),(0,0,1),6,1.6),m)) for x in(-19,19) for y in(-20,20)])
    for x in(-19,19): print('  Feile zu Kopf',round(DS(FILE,cy((x,20,8),(0,0,1),6,8)).Value(),2))
for m in R[0]['places']+R[1]['places']:
    F=put(bx(-10.4,-20,11,10.4,20,20),m); c=CM(S,F).Shape(); q=box(c); print('Flaeche von links',round(q[0]+330,1),'bis',round(q[3]+330,1),'Tiefe',round(12-11,2))
