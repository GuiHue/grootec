import sys;from coll import *
def cyl(x,y,z,d,h): return CY(gp_Ax2(gp_Pnt(x,y,z),gp_Dir(0,0,1)),d/2,h).Shape()
def dist(a,b): d=DS(a,b);d.Perform();return d.Value()
A=[(k,i,rot(s,174.62) if h else s) for k,i,h,s,b in I if k!='nbt30']; A=[(k,i,s,box(s)) for k,i,s in A]
def near(s,lim,skip=()):
    b=box(s);o=[]
    for k,i,q,c in A:
        if (k,i) in skip or k in skip or not ov(b,c,lim): continue
        d=dist(s,q)
        if d<lim: o.append((round(d,2),k,i))
    return sorted(o)[:5]
P=[73*(i-4.5) for i in range(10)]
sp=lambda x,y,z:FU(cyl(x,y,z,92,12),cyl(x,y,z+12,110,100)).Shape()
print('spindle in pocket (nose 97)')
for i in range(9): print(i+1,near(sp(P[i],-62,97),8))
print('at sensor nose 133', near(sp(328.5,-75.4,133),30), 'nose 115',near(sp(328.5,-75.4,115),12))
print('tool leaving: d62 cutter to 57, holder flange 46')
for i in (0,3,4,5,8):
    for dy in(0,12,24,36,48):
        t=comp(cyl(P[i],-62-dy,0,62,57),cyl(P[i],-62-dy,61.6,42,18),cyl(P[i],-62-dy,87.4,46,7.6),sp(P[i],-62-dy,97))
        print(i+1,dy,near(t,2.6,(('aufnahme',i),('aufnahme_9',0))) )
print('neighbours: forks', [round(dist(put(build(K),m1),put(build(K2),m2)),2) for K,m1,K2,m2 in [(next(p for p in R['parts'] if p['key']=='aufnahme'),R['parts'][[p['key'] for p in R['parts']].index('aufnahme')]['places'][7],next(p for p in R['parts'] if p['key']=='aufnahme_9'),next(p for p in R['parts'] if p['key']=='aufnahme_9')['places'][0])]])
g=[a for a in A if a[0] in('gabelkappe','gabelstecker','gabel')]
for k,i,s,b in g: print(k,near(s,3,('gabelkappe','gabelstecker','gabel','gabelplatte')))
# closed hood gaps
Hc=[(k,s,b) for k,i,h,s,b in I if h]; 
for n in('gabelkappe','gabelstecker','aufnahme','halter_zu','nbt30','blasduese_r'):
    o=[]
    for k,i,h,s,b in I:
        if k==n:
            for kk,q,c in Hc:
                if ov(b,c,3):
                    d=dist(s,q)
                    if d<3:o.append((round(d,2),kk,i))
    print('closed',n,sorted(o)[:6])
