# collisions of the version 6 parts, closed and over the swing. Blow-off parts (option) are reported apart
import sys
OPT={'blasduese_r','blasduese_l','winkel','verteilerblock','luftschlaeuche'}
from coll import *
K={'platinenkasten','platinendeckel','platine_liegend','stecker_hinten','luftschlaeuche','rueckhaube_links','rueckhaube_mitte_l','rueckhaube_mitte_r','rueckhaube_rechts'}
for i,a in enumerate(I):
    for b in I[i+1:]:
        if (a[0] in K or b[0] in K) and ov(a[4],b[4],-.02):
            v=common(a[3],b[3])
            if abs(v)>.3: print('OPT ' if {a[0],b[0]}&OPT else 'CLASH',a[0],a[1],b[0],b[1],round(v,1))
L=[a for a in I if a[0]=='platinendeckel'][0]
for n in('rueckhaube_mitte_r','luftschlaeuche','platine_liegend'): print('lid gap',n,round(DS(L[3],[a for a in I if a[0]==n][0][3]).Value(),2))
F=[a for a in I if a[0] in K-{'luftschlaeuche'}]
for g in (150,165,174.62):
    r=[]
    for h in [x for x in I if x[2] and x[0]!='welle']:
        x=rot(h[3],g); bx=box(x)
        for f in F:
            if ov(bx,f[4],8): r.append((round(DS(x,f[3]).Value(),2),h[0],f[0]))
    print(g,sorted(r)[:4])
