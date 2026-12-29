"""Heads, washers and shanks of the button head screws (ISO 7380) as bodies: what do they touch, closed and over the swing"""
import re,sys
from coll import *
SRC=sys.argv[2] if len(sys.argv)>2 else '../src9'
H={3:(5.7,1.65),4:(7.6,2.2),6:(10.5,3.3)}; W={3:(7,.5),6:(12,1.6)}
def scr(p,d,D,L,w=False):
    n=sum(c*c for c in d)**.5; d=[c/n for c in d]; P=lambda t:gp_Pnt(*[a+b*t for a,b in zip(p,d)]); u=gp_Dir(*d); r=gp_Dir(*[-c for c in d]); k=W[D][1] if w else 0
    # p = face the washer or the head lies on
    head=CY(gp_Ax2(P(-k),r),H[D][0]/2,H[D][1]).Shape()
    if w: head=FU(head,CY(gp_Ax2(P(0),r),W[D][0]/2,k).Shape()).Shape()
    return head,CY(gp_Ax2(P(-k),u),D/2-.05,L).Shape()
S=[]; add=lambda n,p,d,D,L,w=False,h=False:S.append((n,)+scr(p,d,D,L,w)+(h,p))
num=lambda g:[float(x.replace('mm','')) for x in g.split(',')]
def cuts(f,pre):
    for m in re.finditer(r'  ('+pre+r'\w*) = cut\(along: \[\[([^\]]*)\], \[([^\]]*)\]\]',open(f'{SRC}/{f}.txt').read()): yield m[1],num(m[2]),num(m[3])
o=lambda p,x=0:[p[0]+x,p[1]+11.5,p[2]+114]; AL,AR=-294,332; sub=lambda a,b:[i-j for i,j in zip(a,b)]
for f,x,s in(('endwand_links',0,1),('endwand_rechts',0,1),('leiste_hinten_l',0,1),('arm_links',AL,1),('arm_rechts',AR,1),('arm',15,-1)):
    for n,a,b in cuts(f,'ins_' if f!='leiste_hinten_l' else 'ins'):
        a[0]*=s;b[0]*=s; add(f+' '+n+' M3x8',o(a,x),sub(b,a),3,8,h=True)
for f,x in(('arm_links',AL),('arm_rechts',AR),('arm',15)):
    for n,a,b in cuts(f,'way_[1-4]'):
        d=sub(a,b); l=sum(c*c for c in d)**.5; add(f+' '+n+' M3x12',o([c+e/l*.5 for c,e in zip(b,d)],x),d,3,12,h=True)
for x in(AL-11.4,AR+11.4):
    for y in(-9.3,9.3): add('klemm M3x12',o([0,y,-10],x),[0,0,1],3,12,h=True)
for y in(-70,-40): add('block M3x12',[326.8,y,113],[1,0,0],3,12,h=True)
for y in(35,66):
    for z in(11.75,42.75): add('motor M3x8',[-16.5,y,z],[-1,0,0],3,8,True)
for y,z in((28.4,66),(41.3,57.3)): add('riemenkasten M3x8',[10.4,y,z],[-1,0,0],3,8)
add('gabelkappe M3x12',[349,10,92.4],[0,0,-1],3,12)
for x,y,z,n in((-43,25,20,'motorhalter'),(-28,25,20,'motorhalter'),(-25.6,25,60,'motorhalter'),(16.6,25,60,'lagerplatte'),(16.6,25,20,'lagerplatte'),(60,24,20,'kasten'),(92,24,20,'kasten'),(64,24,60,'kasten'),(89,24,60,'kasten'),(347.8,25,20,'halter_offen')): add(n+' M6x16',[x,y,z],[0,-1,0],6,16)
add('halter_zu M6x16',[-292.1,-25,20],[0,1,0],6,16)
for x in(-267,-156,144,299):
    for z in(20,60): add('fuss M6x20',[x-(2.5 if x==-267 and z==60 else 0),27,z],[0,-1,0],6,20,True)
if __name__=='__main__':
    print(len(S),'screws')
    def rep(tag,sh,parts,lim):
        b=box(sh); c=[];g=[]
        for k,i,s,bb in parts:
            if ov(b,bb,lim):
                v=common(sh,s)
                if abs(v)>.3: c.append((k,i,round(v,1)))
                else:
                    d=DS(sh,s).Value()
                    if .02<d<lim: g.append((round(d,2),k))
        return c,sorted(g)[:3]
    A=[(k,i,s,b) for k,i,h,s,b in I]
    for n,h,t,m,p in S:
        c,g=rep(n,h,A,1.2); c2,_=rep(n,t,A,.1); print(n,[round(v,1) for v in p],'HEAD',c,'gaps',g,'SHANK',c2)
    print('--- swing: heads on the hood against the fixed parts, fixed heads against the hood')
    F=[(k,i,s,b) for k,i,h,s,b in I if not h]; Q=[a for a in I if a[2]]; mn={}
    for g in(10,25,45,65,90,115,135,150,160,168,174.62):
        HH=[(k,i,x,box(x)) for k,i,h,s,b in Q for x in[rot(s,g)] if k!='dachbuerste']
        for n,h,t,m,p in S:
            c,q=rep(n,rot(h,g) if m else h,F if m else HH,3)
            if c: print('CLASH',g,n,[round(v) for v in p],c)
            for d,k in q:
                if d<mn.get((n,k),(9,))[0]: mn[n,k]=(d,g)
    print(sorted((v[0],v[1])+k for k,v in mn.items())[:12])
