import sys,json
sys.argv=['x','/root/w/rack.step'] if False else sys.argv
s=open(sys.argv[1]).read().split("def walk")[0].replace('sys.argv[1]','sys.argv[2]')
exec(s)
from OCP.GProp import GProp_GProps
from OCP.BRepGProp import BRepGProp
from OCP.BRepBndLib import BRepBndLib
parts={};inst=[]
def walk(l,loc):
    ref=TDF_Label(); t=l
    if st.IsReference_s(l): st.GetReferredShape_s(l,ref); t=ref
    L=loc.Multiplied(st.GetLocation_s(l))
    if st.IsAssembly_s(t) and not nm(t).startswith(('Rack-Platine','Luftschl','Bürstenleiste hinten')):
        q=TDF_LabelSequence();st.GetComponents_s(t,q)
        for i in range(1,q.Length()+1): walk(q.Value(i),L)
        return
    s=st.GetShape_s(t); e=t.EntryDumpToString() if hasattr(t,'EntryDumpToString') else str(id(t))
    n=nm(t); b=Bnd_Box();BRepBndLib.AddOptimal_s(s,b,False,False);g=GProp_GProps();BRepGProp.VolumeProperties_s(s,g)
    bb=[round(getattr(b.Get(),k),2) for k in('Xmin','Ymin','Zmin','Xmax','Ymax','Zmax')]
    k=n+'|'+','.join('%.1f'%x for x in bb)
    parts[k]=dict(name=n,vol=round(g.Mass(),1),bb=bb)
    T=L.Transformation(); inst.append([k,[[round(T.Value(i,j),6) for j in(1,2,3,4)] for i in(1,2,3)]])
q=TDF_LabelSequence();st.GetFreeShapes(q)
for i in range(1,q.Length()+1): walk(q.Value(i),TopLoc_Location())
json.dump(dict(parts=parts,inst=inst),open(sys.argv[3],'w'),ensure_ascii=False)
for k,p in parts.items(): print(p['vol'],k,sum(1 for a in inst if a[0]==k))
