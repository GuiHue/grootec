"""Linear FE model of the rack hood (gmsh + CalculiX). args: rack.json, name, strips tied to sheets 1/0, E of PETG"""
import sys;sys.path.insert(0,'.');from occ import *
import gmsh,numpy as np,subprocess,os
from OCP.STEPControl import STEPControl_Writer,STEPControl_AsIs
f,name,glue,Ep=sys.argv[1],sys.argv[2],int(sys.argv[3]),float(sys.argv[4])
P={p['key']:p for p in json.load(open(f))['parts']}
xof=lambda k,i=0:P[k]['places'][i][0][3]
os.makedirs('/tmp/fea',exist_ok=True); base=f'/tmp/fea/{name}'
nodes=[];elems={};psets={};nid=0;eid=0;faces={}
def tet(key,size):
    global nid,eid
    p=dict(P[key]); keep=('notch_front','notch_back','n1','n2','shaft_bore')
    p['steps']=[s for s in p['steps'] if not((s['op']=='cut' or s.get('cut')) and s['name'] not in keep) and s['name'] not in('rim','flange_1','flange_2','flag_zu','flag_offen','b')]
    s=build(p) if key!='welle' else CY(gp_Ax2(gp_Pnt(box(build(P['welle']))[0],0,0),gp_Dir(1,0,0)),6,box(build(P['welle']))[3]-box(build(P['welle']))[0]).Shape()
    m=[list(r) for r in P[key]['places'][0]]; m[1][3]=m[2][3]=0; s=put(s,m)
    w=STEPControl_Writer(); w.Transfer(s,STEPControl_AsIs); w.Write(f'{base}.step')
    gmsh.initialize(); gmsh.option.setNumber('General.Terminal',0); gmsh.model.add(key); gmsh.model.occ.importShapes(f'{base}.step'); gmsh.model.occ.synchronize()
    gmsh.option.setNumber('Mesh.MeshSizeMax',size); gmsh.option.setNumber('Mesh.MeshSizeMin',size*.4); gmsh.option.setNumber('Mesh.ElementOrder',2); gmsh.option.setNumber('Mesh.Algorithm3D',1); gmsh.option.setNumber('Mesh.SecondOrderLinear',1)
    gmsh.model.mesh.generate(3); gmsh.model.mesh.optimize(''); gmsh.model.mesh.optimize('Netgen')
    t,c,_=gmsh.model.mesh.getNodes(); mp={}
    for a,b in zip(t,np.array(c).reshape(-1,3)): nid+=1; mp[a]=nid; nodes.append(b)
    E=[]
    for ty,tg,nn in zip(*gmsh.model.mesh.getElements(3)):
        assert ty==11
        for q in np.array(nn).reshape(-1,10):
            q=[mp[z] for z in q]; v=[nodes[z-1] for z in q[:4]]; J=np.dot(np.cross(v[1]-v[0],v[2]-v[0]),v[3]-v[0])
            if abs(J)<1e-3: continue
            if J<0: raise SystemExit('neg')
            eid+=1; q[8],q[9]=q[9],q[8]; E.append((eid,q))
    gmsh.finalize(); elems[key]=('C3D10',E); psets[key]=sorted({z for _,q in E for z in q})
    cnt={}
    for e,q in E:
        for i,t3 in enumerate(((0,1,2),(0,3,1),(1,3,2),(2,3,0)),1): cnt.setdefault(tuple(sorted(q[z] for z in t3)),[]).append((e,i))
    faces[key]=[v[0] for v in cnt.values() if len(v)==1]
def sheet(key,h=8):
    global nid,eid
    st=P[key]['steps'][0]; q=[(a[0],b[0]) for a,b in st['shape'][1]] if 0 else [(a[0],b[0]) for a,b in st['shape'][1]]
    q=[np.array(z) for z in q]; L=[np.linalg.norm(q[(i+1)%4]-q[i]) for i in range(4)]
    if L[0]<2: q=q[1:]+q[:1]
    a,b,c,d=q; w=max(2,round(np.linalg.norm(b-a)/h)); x0=st['off'][0]; X=st['h'][0]; n=max(2,round(X/h)); idx={}
    for i in range(n+1):
        for j in range(w+1):
            for k in(0,1):
                y=(a+(b-a)*j/w)*(1-k)+(d+(c-d)*j/w)*k; nid+=1; idx[i,j,k]=nid; nodes.append((x0+X*i/n,*y))
    E=[]
    for i in range(n):
        for j in range(w):
            r=[idx[i,j,0],idx[i+1,j,0],idx[i+1,j+1,0],idx[i,j+1,0],idx[i,j,1],idx[i+1,j,1],idx[i+1,j+1,1],idx[i,j+1,1]]
            p=[np.array(nodes[z-1]) for z in r]
            if np.dot(np.cross(p[1]-p[0],p[3]-p[0]),p[4]-p[0])<0: r=r[4:]+r[:4]
            eid+=1; E.append((eid,r))
    elems[key]=('C3D8I',E); psets[key]=list(idx.values()); faces[key]=[(e,s) for e,_ in E for s in(1,2)]
A=['arm','arm_links','arm_rechts']; W=['endwand_links','endwand_rechts']; S=['blech_dach','blech_vorn']+[f'blech_hinten_{i}' for i in(1,2,3,4)]; L=['leiste_vorn_l','leiste_vorn_r','leiste_hinten_l','leiste_hinten_r']
tet('welle',5)
for k in A+W: tet(k,6)
for k in S: sheet(k)
for k in L: tet(k,5)
N=np.array(nodes)
mass=lambda k:{'blech_vorn':2.66e-9*1.12,'blech_hinten_2':2.66e-9*1.5,'blech_hinten_3':2.66e-9*1.5}.get(k,2.66e-9)
o=open(base+'.inp','w'); pr=lambda *a:print(*a,file=o)
pr('*NODE,NSET=NALL'); [pr(f'{i},{p[0]:.5f},{p[1]:.5f},{p[2]:.5f}') for i,p in enumerate(nodes,1)]
for k,(t,E) in elems.items():
    pr(f'*ELEMENT,TYPE={t},ELSET=E{k}'.upper()); [pr(','.join(map(str,[e]+q))) for e,q in E]
pr('*ELSET,ELSET=EALL'); [pr(f'E{k}'.upper()) for k in elems]
def nset(n,l): pr(f'*NSET,NSET={n}'); [pr(','.join(map(str,l[i:i+12]))) for i in range(0,len(l),12)]
def surf(n,ks): pr(f'*SURFACE,NAME={n}'); [pr(f'{e},S{s}') for k in ks for e,s in faces[k]]
def pick(ks,masters,tol):
    from scipy.spatial import cKDTree
    return None
gr={'SH':['welle'],'AW':A+W,'BL':S,'LE':L}
surf('MSH',['welle']); surf('MAW',A+W); surf('MBL',S)
bore=[i for k in A for i in psets[k] if abs(math.hypot(N[i-1][1],N[i-1][2])-6.05)<.02]
def bbnear(ks,ms,tol):  # slave candidates: nodes inside the slightly grown boxes of the masters
    r=[]
    for k in ks:
        for i in psets[k]:
            p=N[i-1]
            if any((p>=N[np.array(psets[m])-1].min(0)-tol).all() and (p<=N[np.array(psets[m])-1].max(0)+tol).all() for m in ms): r.append(i)
    return r
bx={m:(N[np.array(psets[m])-1].min(0)-.3,N[np.array(psets[m])-1].max(0)+.3) for m in A+W+S}
near=lambda ks,ms:[i for k in ks for i in psets[k] if any((N[i-1]>=bx[m][0]).all() and (N[i-1]<=bx[m][1]).all() for m in ms)]
nset('NBORE',bore); pr('*SURFACE,NAME=SBORE,TYPE=NODE\nNBORE,'); pr('*TIE,ADJUST=NO,NAME=T1,POSITION TOLERANCE=0.15\nSBORE,MSH')
sl=near(S,A+W); nset('NBL',sl); pr('*SURFACE,NAME=SBL,TYPE=NODE\nNBL,'); pr('*TIE,ADJUST=NO,NAME=T2,POSITION TOLERANCE=0.3\nSBL,MAW')
ls=near(L,A+W); nset('NLA',ls); pr('*SURFACE,NAME=SLA,TYPE=NODE\nNLA,'); pr('*TIE,ADJUST=NO,NAME=T3,POSITION TOLERANCE=0.25\nSLA,MAW')
if glue:
    s0=set(ls); l2=[i for k in L for i in psets[k] if i not in s0]; nset('NLB',l2); pr('*SURFACE,NAME=SLB,TYPE=NODE\nNLB,'); pr('*TIE,ADJUST=NO,NAME=T4,POSITION TOLERANCE=0.25\nSLB,MBL')
for n,E,nu in(('PETG',Ep,.38),('ALU',70000,.33),('STEEL',200000,.3)): 
    pr(f'*MATERIAL,NAME={n}\n*ELASTIC\n{E},{nu}\n*DENSITY\n{dict(PETG=1.27e-9,ALU=2.66e-9,STEEL=7.85e-9)[n]:.4e}')
for k in S: pr(f'*MATERIAL,NAME=M{k}\n*ELASTIC\n70000,0.33\n*DENSITY\n{mass(k):.4e}'.upper())
for k in elems: pr(f'*SOLID SECTION,ELSET=E{k},MATERIAL={"STEEL" if k=="welle" else "M"+k if k in S else "PETG"}'.upper())
xs=[m[0][3]+2.5*np.sign(m[0][0] or m[0][2]) for m in P['kugellager']['places']]
brg=[i for i in psets['welle'] if min(abs(N[i-1][0]-x) for x in xs)<2.2 and abs(math.hypot(*N[i-1][1:])-6)<.02]
hub=[i for i in psets['arm'] if abs(math.hypot(*N[i-1][1:])-16)<.05 and N[i-1][0]<xof('arm')-4]
nset('NBRG',brg); nset('NHUB',hub); nset('NX',brg[:1])
pr('*TRANSFORM,NSET=NHUB,TYPE=C\n0,0,0,1,0,0'); pr('*BOUNDARY\nNBRG,2,3\nNX,1,1\nNHUB,2,2')
fr=np.array(psets['blech_vorn']); q=N[fr-1]; xr=q[:,0].max(); zb=q[:,2].min(); cor=int(fr[np.argmin((q[:,0]-xr)**2+(q[:,2]-zb)**2)]); corl=int(fr[np.argmin((q[:,0]+xr)**2+(q[:,2]-zb)**2)])
nset('NOUT',[i for k in S for i in psets[k]])
steps=[('g closed',[('G',0,0,-1)]),('g at 90',[('G',0,1,0)]),('g open',[('G',0,.0937,.9956)]),('10 N corner',[('F',cor,3,10)])]
for t,l in steps:
    pr('*STEP\n*STATIC,SOLVER=SPOOLES')
    pr('*DLOAD,OP=NEW'); 
    for q in l:
        if q[0]=='G': pr(f'EALL,GRAV,9810,{q[1]},{q[2]},{q[3]}')
    pr('*CLOAD,OP=NEW'); 
    for q in l:
        if q[0]=='F': pr(f'{q[1]},{q[2]},{q[3]}')
    pr('*NODE PRINT,NSET=NOUT\nU\n*NODE PRINT,NSET=NHUB,TOTALS=ONLY\nRF\n*NODE PRINT,NSET=NBRG,TOTALS=ONLY\nRF\n*END STEP')
pr('*STEP\n*FREQUENCY,SOLVER=ARPACK\n4\n*END STEP'); o.close()
print(name,'nodes',len(nodes),'elements',eid,'bore',len(bore),'brg',len(brg),'hub',len(hub),'ties',len(sl),len(ls),'cor',N[cor-1])
r=subprocess.run(['ccx','-i',base],capture_output=True,text=True,env=dict(os.environ,OMP_NUM_THREADS='1')); 
if 'Job finished' not in r.stdout: print(r.stdout[-1500:]); sys.exit(1)
d=open(base+'.dat').read(); import re
blk=re.split(r'\n displacements .*?\n',d)[1:]
own={i:k for k in S for i in psets[k]}
for (t,_),b in zip(steps,blk):
    U={}
    for l in b.split('\n'):
        w=l.split()
        if len(w)==4 and w[0].isdigit(): U[int(w[0])]=np.array(list(map(float,w[1:])))
        elif U and w and not w[0].isdigit(): break
    i=max(U,key=lambda i:np.linalg.norm(U[i])); mx={k:0 for k in S}
    for j,u in U.items(): mx[own[j]]=max(mx[own[j]],np.linalg.norm(u))
    print(f'{t:12s} max {np.linalg.norm(U[i]):.3f} mm at {np.round(N[i-1])} {own[i]} | corner R {np.round(U[cor],3)} L {np.round(U[corl],3)} |',{k[6:]:round(float(v),2) for k,v in mx.items()})
m=re.search(r'E I G E N V A L U E   O U T P U T(.*?)P A R',d,re.S); print('Hz',[l.split()[3] for l in m[1].split('\n') if len(l.split())==5 and l.split()[0].isdigit()])
