"""rack.json of the 9 pocket rack, with places and groups"""
import sys,json,os
from compile import *
import compile as CC
src,out=sys.argv[1:3]
mm=lambda x:V(x,f'{x:g} mm','mm'); ct=lambda x:V(x,f'{x:g}')
CC.FACES['aufnahme_9:root.top']=CC.FACES['aufnahme:root.top']
for k in('arm_root_r','arm_root_l','tips_low','tips_high'): CC.EDGES['aufnahme_9:'+k]=CC.EDGES['aufnahme:'+k]
G=[['pitch','73 mm','mm','Teilung der Plätze'],['anzahl','9','','Anzahl Werkzeuge']]
pit=V(73,'pitch','mm'); st=V(10,'(anzahl + 1)')
P=[73*(i-4.5) for i in range(10)]; AL,AR,DX=-294,332,15; S=[1,1,-1,1,-1,1,-1,1,-1]
var={'profil':[dict(over={'n':st,'pitch':pit,'shift':mm(-6)})],'arm':[dict(mirror=True)],'dachbuerste':[dict(mirror=True)],'aufnahme_9':[dict(mirror=True)],
 'buerste_vorn':[dict(over={'length':mm(690.6),'n':st,'pitch':pit})],'buerste_hinten':[dict(over={'length':mm(687),'arm_x':mm(-AL),'arm_r':mm(AR),'drive_x':mm(DX)})],
 'kanal_rechts':[dict(over={'x0':mm(118.2),'x1':mm(355.5),'up':mm(P[8]),'up_b':mm(P[7]),'drop':mm(270.5),'s1':mm(205),'s2':mm(231),'s3':mm(326),'end_l':ct(0),'end_r':ct(1)})],
 'gummi':[dict(over={'w':mm(4)},suf='_zu',title='Gummipuffer zu'),dict(suf='_offen',title='Gummipuffer offen')],
 'blasduese':[dict(suf='_r',title='Blasdüse, Winkel rechts',over={'side':ct(1)}),dict(suf='_l',title='Blasdüse, Winkel links',over={'side':V(-1,'-1')})]}
I=[[1,0,0],[0,1,0],[0,0,1]]; X=[[0,0,1],[1,0,0],[0,1,0]]; XL=[[0,0,-1],[1,0,0],[0,-1,0]]; FW=[[1,0,0],[0,0,-1],[0,1,0]]
M=lambda x,y,z,R=I:[R[i]+[[x,y,z][i]] for i in range(3)]
hood=lambda x=0,R=I:[M(x,11.5,114,R)]
W=json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)),'..','gen','ref.json'))); old={}
for k,m in W['inst']: old.setdefault(k.split('|')[0],[]).append(m)
pl={}
for f in 'blech_dach blech_vorn blech_hinten_1 blech_hinten_2 blech_hinten_3 blech_hinten_4 leiste_vorn_l leiste_vorn_r leiste_hinten_l leiste_hinten_r endwand_links endwand_rechts buerste_vorn buerste_hinten welle'.split(): pl[f]=hood()
pl.update(arm=hood(DX),dachbuerste=hood(DX),arm_links=hood(AL),arm_rechts=hood(AR),klemmplatte=hood(AL-11.4)+hood(AR+11.4),distanz_links=hood(-290.4,X),distanz_rechts=hood(319,X))
pl.update(fuss_links=[M(-267,20,0)],fuss_a=[M(-156,20,0)],fuss_b=[M(144,20,0)],fuss_rechts=[M(299,20,0)],endkappe=[M(-355.5,0,40,XL),M(355.5,0,40,X)])
pl['kugellager']=[M(x,11.5,114,X) for x in(-286.9,-141.1,158.9,313.9)]
q=P[:9]
pl.update(aufnahme=[M(x,-62,80) for x in q[:8]],aufnahme_9=[M(q[8],-62,80)],tpu_ring=[M(x+d,0,81.6) for x in q for d in(-18,18)],schraube_m6=[M(x+d,0,80) for x in q for d in(-18,18)],
 sensor_m8=[M(x,-38.4,88.3,FW) for x in q],madenschraube=[M(x,-8.8,92.3) for x in q],led5=[M(x+(28.9 if x<q[8] else -28.9),-23,89.8,FW) for x in q],
 nbt30=[M(x,-62,83.4) for x in q],winkel=[M(x+8*s,0,0) for x,s in zip(q,S)],blasduese_r=[M(x,0,0) for x,s in zip(q,S) if s>0],blasduese_l=[M(x,0,0) for x,s in zip(q,S) if s<0])
TOP=json.loads(os.environ.get('SC','9'))      # switching point below the sensor's upper end, assumed
sz=M(-292.1,-46.7,80.5,[[1,0,0],[0,0,1],[0,-1,0]]); so=M(AR,-23.844+11.5,53.973+114,[[1,0,0],[0,-0.093761,0.995595],[0,-0.995595,-0.093761]])
pl['sensor_omron']=[M(-292.1,-43.3,80.5+TOP),M(AR,36.9,62.5+TOP,[[-1,0,0],[0,-1,0],[0,0,1]])]
pl.update(schaltschraube=[sz,so],gummi_zu=[M(-292.3,-16.5,102.6)],gummi_offen=[M(AR,58,55.7)],halter_zu=[M(-292.1,0,0)],halter_offen=[M(AR,20,0)],kanal=[M(0,20,0)],kanal_rechts=[M(0,20,0)])
pl['verschlussblock']=[M(0,0,0)]
names=[f[:-4] for f in sorted(os.listdir(src)) if f.endswith('.txt')]
res=[]
for f in names:
    for o in var.get(f,[{}]):
        o=dict(o); suf=o.pop('suf',''); r=build(f,src,f+suf+'_',**o); r['key']=f+suf
        r['places']=pl.get(f+suf) or old.get(r['name']) or [M(0,0,0)]
        if f+suf not in pl and r['name'] not in old: print('at origin',f+suf)
        res.append(r)
json.dump({'global':G,'parts':res},open(out,'w'),ensure_ascii=False,separators=(',',':'))
print(len(res),sum(len(p['steps']) for p in res),os.path.getsize(out))
