"""Hood switches: gap from the steel head to the sensing face over the swing, for the ends of the assumed switching point"""
import sys
from coll import *
B=[a for a in I if a[0]=='schaltschraube']; O=[a for a in I if a[0]=='sensor_omron']
D=lambda a,b:round(DS(a,b).Value(),2)
print('closed'); [print(' ',g,'deg open: gap',D(rot(B[0][3],g),O[0][3])) for g in(0,1,2,3,4,6,10)]
print('open'); [print(' ',g,'deg before the stop: gap',D(rot(B[1][3],174.62-g),O[1][3])) for g in(0,1,2,3,4,6,10)]
def cyl(x,y,z,d,h): return CY(gp_Ax2(gp_Pnt(x,y,z),gp_Dir(0,0,1)),d/2,h).Shape()
sp=lambda x:FU(cyl(x,-62,97,92,12),cyl(x,-62,109,110,100)).Shape()
print('spindle at pockets 1, 2 to sensor and holder',[(D(sp(73*(i-4.5)),O[0][3]),D(sp(73*(i-4.5)),[a for a in I if a[0]=='halter_zu'][0][3])) for i in(0,1)])
for a in O+[a for a in I if a[0] in('halter_zu','halter_offen')]+B:
    n=sorted((D(a[3],b[3]),b[0]) for b in I if b[0]!=a[0] and ov(a[4],b[4],3))[:6]; print(a[0],a[1],n)
A=rot([a for a in I if a[0]=='arm_rechts'][0][3],174.62); print('open arm to',[(k,D(A,[a for a in I if a[0]==k][0][3])) for k in('sensor_omron','halter_offen','rueckhaube_rechts')], D(A,O[1][3]))
