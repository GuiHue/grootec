"""STL of every print, STEP of every made part and of the whole rack, DXF of the flat aluminium parts. export9.py rack.json quellen outdir"""
import sys,os,re,json,math
from occ import *
from OCP.StlAPI import StlAPI_Writer
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.STEPControl import STEPControl_Writer,STEPControl_AsIs
from OCP.TopAbs import TopAbs_FACE,TopAbs_WIRE,TopAbs_EDGE
from OCP.BRepAdaptor import BRepAdaptor_Surface,BRepAdaptor_Curve
from OCP.GeomAbs import *
from OCP.Interface import Interface_Static
import ezdxf
D=json.load(open(sys.argv[1]))['parts']; S,O=sys.argv[2:4]
OPT={'blasduese_r','blasduese_l','verteilerblock','verschlussblock'}
for d in('stl','stl/option','step','dxf'): os.makedirs(f'{O}/{d}',exist_ok=True)
def ex(s,t):
    e=TopExp_Explorer(s,t)
    while e.More(): yield e.Current(); e.Next()
def step(s,f):
    w=STEPControl_Writer(); w.Transfer(s,STEPControl_AsIs); w.Write(f)
def dxf(s,f):
    best=None
    for c in ex(s,TopAbs_FACE):
        c=TopoDS.Face(c) if hasattr(TopoDS,'Face') else TopoDS.Face_s(c); a=BRepAdaptor_Surface(c)
        if a.GetType()!=GeomAbs_Plane: continue
        g=GProp_GProps(); BRepGProp.SurfaceProperties_s(c,g)
        if not best or g.Mass()>best[0]+1e-6: best=(g.Mass(),c,a.Plane())
    pl=best[2]; o=pl.Location(); n=pl.Axis().Direction(); X=gp_Dir(1,0,0) if abs(n.X())<.9 else gp_Dir(0,1,0); Y=n.Crossed(X)
    uv=lambda p:((p.X()-o.X())*X.X()+(p.Y()-o.Y())*X.Y()+(p.Z()-o.Z())*X.Z(),(p.X()-o.X())*Y.X()+(p.Y()-o.Y())*Y.Y()+(p.Z()-o.Z())*Y.Z())
    doc=ezdxf.new('R2010'); doc.units=4; m=doc.modelspace()
    for e in ex(best[1],TopAbs_EDGE):
        c=BRepAdaptor_Curve(TopoDS.Edge(e) if hasattr(TopoDS,'Edge') else TopoDS.Edge_s(e)); a,b=c.FirstParameter(),c.LastParameter()
        if c.GetType()==GeomAbs_Circle and abs(b-a)>6.28: m.add_circle(uv(c.Circle().Location()),c.Circle().Radius())
        elif c.GetType()==GeomAbs_Line: m.add_line(uv(c.Value(a)),uv(c.Value(b)))
        else: m.add_lwpolyline([uv(c.Value(a+(b-a)*i/24)) for i in range(25)])
    doc.saveas(f)
allp=[]; n=0
for p in D:
    k=p['key']; s=build(p) if k!='winkel' else comp(*[build(dict(p,steps=[x])) for x in p['steps']])
    f=[g for g in (k,re.sub(r'_(zu|offen|l|r)$','',k)) if os.path.exists(f'{S}/{g}.txt')][0]; src=open(f'{S}/{f}.txt').read(); made=re.findall(r'made by ([^\n]*)',src)
    if k!='nbt30': allp+=[put(s,m) for m in p['places']]
    if re.search(r'^  bought',src,re.M): continue
    if (made and made[0].startswith('print')) or not made:
        BRepMesh_IncrementalMesh(s,.05,False,.2,True); w=StlAPI_Writer(); w.ASCIIMode=False
        w.Write(s,f"{O}/stl/{'option/' if k in OPT else ''}{k}_{len(p['places'])}x.stl"); n+=1
    else: step(s,f"{O}/step/{k}_{len(p['places'])}x.step")
    if k.startswith('blech') or k in('gabelplatte',): dxf(s,f'{O}/dxf/{k}.dxf')
step(comp(*allp),f'{O}/rack-9.step'); print('stl',n)
