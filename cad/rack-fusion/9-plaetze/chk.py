# collisions and gaps of the changed parts, closed and over the swing
from coll import *
K=('verschlussblock','gabelplatte','arm_rechts')
for i,a in enumerate(I):
    for b in I[i+1:]:
        if (a[0] in K or b[0] in K) and ov(a[4],b[4],-.02):
            v=common(a[3],b[3])
            if abs(v)>.3: print('closed',a[0],b[0],round(v,1))
D=lambda a,b:round(DS(a,b).Value(),2)
vb=[a for a in I if a[0]=='verschlussblock'][0]; gp=[a for a in I if a[0]=='gabelplatte'][0]
print('plug gaps',sorted((D(vb[3],a[3]),a[0]) for a in I if a is not vb and ov(vb[4],a[4],8))[:9])
print('plate gaps',sorted((D(gp[3],a[3]),a[0]) for a in I if a is not gp and ov(gp[4],a[4],8))[:12])
F=[a for a in I if not a[2]]
for g in (1,2,4,6,9,12,16,20,30,45,60,80,100,120,140,155,165,170,174.62):
    r=[]
    for h in [x for x in I if x[2] and x[0] in('verschlussblock','buerste_vorn','arm_rechts','endwand_rechts','blech_vorn')]:
        x=rot(h[3],g); bx=box(x)
        for f in F:
            if ov(bx,f[4],4):
                d=D(x,f[3])
                if d<3 and (h[0]=='verschlussblock' or f[0]=='gabelplatte'): r.append((d,h[0],f[0]))
    print(g,sorted(r)[:4])
