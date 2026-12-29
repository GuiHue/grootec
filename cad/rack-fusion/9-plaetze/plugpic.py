from coll import *
import matplotlib; matplotlib.use('Agg'); import matplotlib.pyplot as plt
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.BRepAlgoAPI import BRepAlgoAPI_Section
from OCP.gp import gp_Pln
from OCP.TopExp import TopExp_Explorer
from OCP.TopAbs import TopAbs_EDGE
from OCP.TopoDS import TopoDS
from OCP.BRepAdaptor import BRepAdaptor_Curve
def sec(s,pln):
    q=BRepAlgoAPI_Section(s,pln); r=[]; e=TopExp_Explorer(q.Shape(),TopAbs_EDGE)
    while e.More():
        c=BRepAdaptor_Curve(TopoDS.Edge(e.Current())); a,b=c.FirstParameter(),c.LastParameter()
        r.append([(lambda p:(p.X(),p.Y(),p.Z()))(c.Value(a+(b-a)*i/16)) for i in range(17)]); e.Next()
    return r
plug=BRepPrimAPI_MakeBox(gp_Pnt(306.1,-80,84),gp_Pnt(350.9,-29,130)).Shape()
near=[a for a in I if a[4][3]>240]
fig,ax=plt.subplots(1,3,figsize=(16,6.2),dpi=170)
def draw(x,pln,u,v,**k):
    for l in sec(x,pln): x_=[p[u] for p in l]; ax_.plot(x_,[p[v] for p in l],solid_capstyle='round',**k)
P1=gp_Pln(gp_Pnt(342,0,0),gp_Dir(1,0,0)); P2=gp_Pln(gp_Pnt(0,-75.4,0),gp_Dir(0,1,0))
for ax_,g,t in((ax[0],0,'Haube zu, Schnitt längs durch den Sensor'),(ax[1],174.62,'Haube offen, gleicher Schnitt')):
    for a in near:
        x=rot(a[3],g) if a[2] else a[3]
        draw(x,P1,1,2,color='#c2410c' if a[2] else '#475569',lw=1.0)
    draw(rot(plug,g),P1,1,2,color='#0f766e',lw=2.6); ax_.set_title(t,fontsize=11)
    ax_.set_xlim(-135,150); ax_.set_ylim(-5,245)
ax[1].plot([-75.4],[88],'o',color='#dc2626',ms=5); ax[1].annotate('Laserstrahl frei',(-75.4,88),(-125,125),fontsize=10,arrowprops=dict(arrowstyle='-',color='#dc2626'),color='#dc2626')
ax_=ax[2]
for a in near: draw(a[3],P2,0,2,color='#c2410c' if a[2] else '#475569',lw=1.0)
draw(plug,P2,0,2,color='#0f766e',lw=2.6); ax_.set_xlim(280,370); ax_.set_ylim(74,140); ax_.set_title('Haube zu, Querschnitt am Strahl, von vorn',fontsize=11)
ax_.annotate('Verschluss an der Haube\nliegt vor beiden Fenstern',(328,112),ha='center',color='#0f766e',fontsize=10)
ax_.plot([305,352],[88,88],'--',color='#dc2626',lw=1)
for a in ax: a.set_aspect('equal'); a.tick_params(labelsize=8); [a.spines[s].set_visible(False) for s in('top','right')]; a.set_xlabel('mm',fontsize=8)
fig.suptitle('Verschlussblock für den Messsensor (Vorschlag, nicht gebaut)',fontsize=13); fig.tight_layout()
import os; os.makedirs('/mnt/project-files/fusion-gesamtmodell',exist_ok=True); fig.savefig('/mnt/project-files/fusion-gesamtmodell/sensor-verschlussblock.png')
