import json,sys
from compile import *
R=[]
I=lambda x,y,z:[[1,0,0,x],[0,1,0,y],[0,0,1,z]]; Z=lambda x:[[-1,0,0,x],[0,-1,0,0],[0,0,1,0]]
for f,pl in(('feil_ende',[Z(-319.6-0.0),I(319.6,0,0)]),('feil_mitte',[I(-330+323,0,0)])):
    r=build(f,'src',f+'_'); r['key']=f; r['places']=pl; R.append(r)
json.dump({'global':[],'parts':R},open('feil.json','w'),ensure_ascii=False)
from occ import build as B,vol,box
xs=[-319.6,-7,319.6]
for f,pl in(('feil_welle',[I(0,0,0)]),('feil_stift',[I(x,y,8.5) for x in xs for y in(-10.3,10.3)])):
    r=build(f,'src',f+'_'); r['key']=f; r['places']=pl; R.append(r)
for p in R: s=B(p); p['soll']=[round(vol(s),1),[round(v,2) for v in box(s)]]; print(p['name'],p['soll'],p['params'])
json.dump({'global':[],'parts':R},open('feil.json','w'),ensure_ascii=False)
