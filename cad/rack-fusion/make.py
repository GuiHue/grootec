import sys,json,re,os
sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
from compile import *
src=sys.argv[1]
mm=lambda x:V(x,f'{x:g} mm','mm'); ct=lambda x:V(x,f'{x:g}')
G=[['pitch','77 mm','mm','Teilung der Plätze'],['anzahl','8','','Anzahl Werkzeuge']]
pit=V(77,'pitch','mm'); n=V(8,'anzahl')
names=[f[:-4] for f in sorted(os.listdir(src)) if f.endswith('.txt') and not f.endswith('.asm.txt') and f!='spindel.txt']
var={'profil':[dict(over={'n':n,'pitch':pit,'shift':mm(-6)})],
 'arm':[dict(mirror=True)],'dachbuerste':[dict(mirror=True)],
 'buerste_vorn':[dict(over={'length':mm(572.6),'n':n,'pitch':pit})],
 'buerste_hinten':[dict(over={'length':mm(569),'arm_x':mm(233),'drive_x':mm(15)})],
 'kanal_rechts':[dict(over={'x0':mm(118.2),'x1':mm(302),'up':mm(269.5),'up_b':mm(269.5),'drop':mm(188.6),'s1':mm(236),'s2':mm(286),'s3':mm(286),'end_l':ct(0),'end_r':ct(1)})],
 'gummi':[dict(over={'w':mm(4.8)},suf='_zu',title='Gummipuffer zu'),dict(suf='_offen',title='Gummipuffer offen')],
 'blasduese':[dict(suf='_r',title='Blasdüse, Winkel rechts',over={'side':ct(1)}),dict(suf='_l',title='Blasdüse, Winkel links',over={'side':V(-1,'-1')})]}
out=[]
for f in names:
    for o in var.get(f,[{}]):
        o=dict(o); suf=o.pop('suf',''); r=build(f,src,f+suf+'_',**o); r['key']=f+suf; out.append(r)
json.dump({'global':G,'parts':out},open(sys.argv[2],'w'),ensure_ascii=False,separators=(',',':'))
print(len(out),sum(len(p['steps']) for p in out),os.path.getsize(sys.argv[2]))
