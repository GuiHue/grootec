import sys;sys.path.insert(0,'.');from occ import *
HO='arm arm_links arm_rechts blech_ buerste_ dachbuerste leiste_ endwand_ klemmplatte welle schaltschraube'.split()
ish=lambda k:any(k==x or(x.endswith('_') and k.startswith(x)) for x in HO)
rho=lambda k:2.66e-6 if k.startswith(('blech','klemm')) else 7.85e-6 if k in('welle','schaltschraube') else .6e-6 if 'buerste' in k else 1.27e-6
for f in('old.json','rack.json'):
    m=0;S=[0,0,0];Ixx=0;tab={}
    for p in json.load(open(f))['parts']:
        if not ish(p['key']): continue
        s=build(p)
        for q in p['places']:
            g=GProp_GProps();BRepGProp.VolumeProperties_s(put(s,q),g);d=rho(p['key']);w=g.Mass()*d;c=g.CentreOfMass()
            tab[p['key']]=tab.get(p['key'],0)+w*1000
            y,z=c.Y()-11.5,c.Z()-114; m+=w;S=[S[0]+w*c.X(),S[1]+w*y,S[2]+w*z]
            Ixx+=w*(y*y+z*z)+d*(g.MatrixOfInertia().Value(1,1)*1)
    y,z=S[1]/m,S[2]/m; r=math.hypot(y,z)
    print(f,'mass kg',round(m,3),'com',round(S[0]/m,1),round(y,1),round(z,1),'r',round(r,1),'M closed Nm',round(m*9.81*abs(y)/1000,3),'Mmax',round(m*9.81*r/1000,3),'I kgm2',round(Ixx*1e-6,4))
    print({k:round(v) for k,v in tab.items()})
