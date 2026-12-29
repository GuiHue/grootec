import sys,json,time;sys.path.insert(0,'.');from occ import *
R=json.load(open(sys.argv[1] if len(sys.argv)>1 else 'rack.json'))
HO='arm arm_links arm_rechts blech_ buerste_ dachbuerste leiste_ endwand_ klemmplatte welle distanz_ schaltschraube verschlussblock'.split()
ish=lambda k:any(k==x or(x.endswith('_') and k.startswith(x)) for x in HO)
I=[]
for p in R['parts']:
    s=build(p) if p['key']!='winkel' else None
    if s is None:
        q=[build(dict(p,steps=[x])) for x in p['steps']]; s=comp(*q)
    print(p['key'],round(vol(s)),box(s)) if '-v' in sys.argv else 0
    for i,m in enumerate(p['places']): x=put(s,m); I.append([p['key'],i,ish(p['key']),x,box(x)])
def ov(a,b,e=0): return all(a[i]<b[i+3]+e and b[i]<a[i+3]+e for i in range(3))
def rot(s,deg):
    t=gp_Trsf();t.SetRotation(gp_Ax1(gp_Pnt(0,11.5,114),gp_Dir(-1,0,0)),math.radians(deg));return TR(s,t,True).Shape()
def common(a,b):
    try: return vol(CM(a,b).Shape())
    except Exception as e: return -1
if __name__=='__main__':
    t=time.time(); print('--- closed, all pairs')
    for i,a in enumerate(I):
        for b in I[i+1:]:
            if ov(a[4],b[4],-.02):
                v=common(a[3],b[3])
                if abs(v)>.5: print(a[0],a[1],b[0],b[1],round(v,1))
    print(round(time.time()-t),'s --- swing')
    F=[a for a in I if not a[2]]; H=[a for a in I if a[2] and a[0] not in('welle','klemmplatte','distanz_links','distanz_rechts')]
    for g in (10,25,45,65,90,115,135,150,160,168,174.62):
        for h in H:
            x=rot(h[3],g); bx=box(x)
            for f in F:
                if f[0]!='kugellager' and ov(bx,f[4],-.02):
                    v=common(x,f[3])
                    if abs(v)>.5: print(g,h[0],f[0],f[1],round(v,1))
    print(round(time.time()-t),'s')
