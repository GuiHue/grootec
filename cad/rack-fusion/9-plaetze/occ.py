"""Builds the parts of rack.json with OCP: volume/box check and collision check without Fusion."""
import json,math
from OCP.gp import *
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge as ME,BRepBuilderAPI_MakeWire as MW,BRepBuilderAPI_MakeFace as MF,BRepBuilderAPI_Transform as TR
from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism as PR,BRepPrimAPI_MakeRevol as RV,BRepPrimAPI_MakeCylinder as CY,BRepPrimAPI_MakeCone as CO,BRepPrimAPI_MakeSphere as SP
from OCP.BRepAlgoAPI import BRepAlgoAPI_Fuse as FU,BRepAlgoAPI_Cut as CT,BRepAlgoAPI_Common as CM
from OCP.BRepFilletAPI import BRepFilletAPI_MakeFillet as FL,BRepFilletAPI_MakeChamfer as CH
from OCP.GC import GC_MakeArcOfCircle as ARC
from OCP.TopExp import TopExp_Explorer
from OCP.TopAbs import *
from OCP.TopoDS import TopoDS
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.GProp import GProp_GProps
from OCP.BRepGProp import BRepGProp
from OCP.Bnd import Bnd_Box
from OCP.BRepBndLib import BRepBndLib
from OCP.ShapeUpgrade import ShapeUpgrade_UnifySameDomain as US
from OCP.BRepOffsetAPI import BRepOffsetAPI_MakePipe as MP
from OCP.BRepExtrema import BRepExtrema_DistShapeShape as DS
def vol(s): g=GProp_GProps();BRepGProp.VolumeProperties_s(s,g);return g.Mass()
def box(s):
    b=Bnd_Box();BRepBndLib.AddOptimal_s(s,b,False,False)
    if b.IsVoid(): return None
    g=b.Get();return [round(getattr(g,k),2) for k in('Xmin','Ymin','Zmin','Xmax','Ymax','Zmax')]
N={'xy':(0,0,1),'xz':(0,-1,0),'yz':(1,0,0)}
def T3(pl,o): return {'xy':lambda u,v:gp_Pnt(u,v,o),'xz':lambda u,v:gp_Pnt(u,-o,v),'yz':lambda u,v:gp_Pnt(o,u,v)}[pl]
def wire(es):
    w=MW()
    for e in es: w.Add(e)
    return w.Wire()
def poly(P): return wire([ME(P[i-1],P[i]).Edge() for i in range(len(P)) if P[i-1].Distance(P[i])>1e-7])
def face(q,pl,o):
    t=T3(pl,o); k=q[0]; c=lambda p:(p[0][0],p[1][0])
    if k=='circle': return MF(MW(ME(gp_Circ(gp_Ax2(t(*c(q[1])),gp_Dir(*N[pl])),q[2][0]/2)).Edge()).Wire()).Face()
    if k=='rect':
        (x,y),w,h=c(q[1]),q[2][0]/2,q[3][0]/2; r=q[4][0] if q[4] else 0
        if not r: return MF(poly([t(x-w,y-h),t(x+w,y-h),t(x+w,y+h),t(x-w,y+h)])).Face()
        es=[];s=r*(1-math.sqrt(.5)); C=[(1,1),(-1,1),(-1,-1),(1,-1)]; pts=[]
        for i,(a,b) in enumerate(C):
            A=(x+a*w,y+b*(h-r));B=(x+a*(w-r),y+b*h)
            if i%2: A,B=B,A
            pts.append((A,(x+a*(w-s),y+b*(h-s)),B))
        for i in range(4):
            es.append(ME(ARC(t(*pts[i][0]),t(*pts[i][1]),t(*pts[i][2])).Value()).Edge()); n=pts[(i+1)%4][0]
            if math.dist(pts[i][2],n)>1e-7: es.append(ME(t(*pts[i][2]),t(*n)).Edge())
        return MF(wire(es)).Face()
    if k=='polygon': return MF(poly([t(*c(p)) for p in q[1]])).Face()
    if k=='slot':
        a,b,r=c(q[1]),c(q[2]),q[3][0]/2; n=math.dist(a,b); d=((b[0]-a[0])/n,(b[1]-a[1])/n); m=(-d[1]*r,d[0]*r)
        A=lambda p,s:(p[0]+s*m[0],p[1]+s*m[1])
        return MF(wire([ME(t(*A(a,1)),t(*A(b,1))).Edge(),ME(ARC(t(*A(b,1)),t(b[0]+d[0]*r,b[1]+d[1]*r),t(*A(b,-1))).Value()).Edge(),ME(t(*A(b,-1)),t(*A(a,-1))).Edge(),ME(ARC(t(*A(a,-1)),t(a[0]-d[0]*r,a[1]-d[1]*r),t(*A(a,1))).Value()).Edge()])).Face()
def solid(q,f):
    if q[0]=='+': return FU(solid(q[1],f),solid(q[2],f)).Shape()
    if q[0]=='-': return CT(solid(q[1],f),solid(q[2],f)).Shape()
    return f(q)
def pipe(st):
    Q=[[x[0] for x in p] for p in st['pts']]; r=st['d'][0]/2; out=None
    if len(Q)==2:
        d=[b-a for a,b in zip(*Q)]; return CY(gp_Ax2(gp_Pnt(*Q[0]),gp_Dir(*d)),r,math.dist(*Q)).Shape()
    es=[];cur=Q[0]
    for i in range(1,len(Q)):
        if i<len(Q)-1 and st['bend']:
            a,b,c=Q[i-1:i+2]; un=lambda p:[(x-y)/math.dist(p,b) for x,y in zip(p,b)]; u,w=un(a),un(c); th=math.acos(max(-1,min(1,sum(x*y for x,y in zip(u,w)))))
            R=st['bend'][0]; t=R/math.tan(th/2); lim=.49*min(math.dist(a,b),math.dist(b,c))
            if t>lim: R*=lim/t; t=lim
            p1=[b[k]+u[k]*t for k in range(3)];p2=[b[k]+w[k]*t for k in range(3)];bi=[u[k]+w[k] for k in range(3)];bl=math.hypot(*bi);dc=R/math.sin(th/2);pm=[b[k]+bi[k]/bl*(dc-R) for k in range(3)]
            es+=[ME(gp_Pnt(*cur),gp_Pnt(*p1)).Edge(),ME(ARC(gp_Pnt(*p1),gp_Pnt(*pm),gp_Pnt(*p2)).Value()).Edge()]; cur=p2
        else: es.append(ME(gp_Pnt(*cur),gp_Pnt(*Q[i])).Edge()); cur=Q[i]
    d=[b-a for a,b in zip(Q[0],Q[1])]
    return MP(wire(es),MF(MW(ME(gp_Circ(gp_Ax2(gp_Pnt(*Q[0]),gp_Dir(*d)),r)).Edge()).Wire()).Face()).Shape()
def edges(s):
    e=TopExp_Explorer(s,TopAbs_EDGE); seen=[]
    while e.More():
        x=TopoDS.Edge(e.Current()) if hasattr(TopoDS,'Edge') else TopoDS.Edge_s(e.Current())
        if not any(x.IsSame(y) for y in seen): seen.append(x)
        e.Next()
    return seen
def pts(e): c=BRepAdaptor_Curve(e);a,b=c.FirstParameter(),c.LastParameter();return [c.Value(a+(b-a)*i/8) for i in range(9)]
def edge(s,st):
    sel=st['sel'];r=st['r'][0]; E=edges(s)
    if sel[0]=='v': q=26.5*(1 if sel=='v+' else -1); L=[e for e in E if all(abs(p.X()-q)<.01 and abs(p.Y()-29)<.01 for p in pts(e))]
    elif sel.startswith('front'): z=0 if sel[-1]=='0' else 6.8; L=[e for e in E if all(abs(p.Z()-z)<.01 and abs(p.Y()+15)<.01 for p in pts(e))]
    else:
        top=max(p.Z() for e in E for p in pts(e)); L=[e for e in E if all(abs(p.Z()-top)<1e-4 for p in pts(e))][:1]
    f=(FL if st['op']=='fillet' else CH)(s)
    for e in L: f.Add(r,e)
    f.Build(); return f.Shape()
def build(p):
    s=None;many=[]
    for st in p['steps']:
        o=st['op']
        if o in('fillet','chamfer'): s=edge(US_(s),st); continue
        if o=='pipe':
            x=pipe(st)
            if len(st['pts'])>2 and not st['cut']: many.append(x); continue
            cut=st['cut']
        else:
            pl,of=st['plane'],st['off'][0]; n=N[pl]; cut=o in('cut','revcut')
            if o in('revcut','revolve'): x=solid(st['shape'],lambda q:RV(face(q,pl,of),gp_Ax1(gp_Pnt(0,0,0),gp_Dir(0,0,1))).Shape())
            else:
                h=st['h'][0] if st['h'] else 900; d=st['dir']
                def ex(q):
                    if st.get('taper'):
                        c=T3(pl,of)(q[1][0][0],q[1][1][0]); return CO(gp_Ax2(c,gp_Dir(*[k*d for k in n])),q[2][0]/2,q[2][0]/2-h,h).Shape()
                    f=face(q,pl,of)
                    if st['h'] is None and st.get('both'):
                        t=gp_Trsf();t.SetTranslation(gp_Vec(*[-k*h for k in n])); return PR(TR(f,t).Shape(),gp_Vec(*[2*k*h for k in n])).Shape()
                    return PR(f,gp_Vec(*[k*h*d for k in n])).Shape()
                x=solid(st['shape'],ex)
        s=x if s is None else (CT if cut else FU)(s,x).Shape()
    for x in many: s=x if s is None else comp(s,x)
    return US_(s)
def comp(*a):
    from OCP.TopoDS import TopoDS_Compound
    from OCP.BRep import BRep_Builder
    c=TopoDS_Compound();b=BRep_Builder();b.MakeCompound(c);[b.Add(c,x) for x in a]; return c
def US_(s): u=US(s,True,True,True);u.Build();return u.Shape()
def trsf(m):
    t=gp_Trsf();t.SetValues(*[v for r in m for v in r]);return t
def put(s,m): return TR(s,trsf(m),True).Shape()
