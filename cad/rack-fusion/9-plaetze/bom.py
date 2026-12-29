"""Parts list of the 9 pocket rack from rack.json: bom.py rack.json out.csv [quellen]"""
import json,re,os,sys,csv,collections
D=json.load(open(sys.argv[1]))['parts']; S=sys.argv[3]
OPT={'blasduese_r':'Abblasung','blasduese_l':'Abblasung','winkel':'Abblasung','verteilerblock':'Abblasung','luftschlaeuche':'Abblasung','verschlussblock':'Verschlussblock'}
def circ(q): return circ(q[1])+circ(q[2]) if q[0] in '+-' else [q[2][0]] if q[0]=='circle' else []
rho={'PETG':1.27,'TPU':1.2,'TPU 95A':1.2,'Aluminium AlMg3':2.66,'EN AW-6060 T66':2.7,'6061-T6':2.7}
R=[];ins=collections.Counter()
for p in D:
    k=p['key']; f=[g for g in (k,re.sub(r'_(zu|offen|l|r)$','',k)) if os.path.exists(f'{S}/{g}.txt')][0]; s=open(f'{S}/{f}.txt').read()
    if k=='nbt30': continue
    n=len(p['places']); m=re.findall(r'made by ([^\n]*)',s); art='Kauf' if re.search(r'^  bought',s,re.M) else 'Druck' if (m and m[0].startswith('print')) or p['material'] in('PETG','TPU','TPU 95A') else 'Fertigung'
    b=p['soll'][1]; dim=' x '.join(f'{b[i+3]-b[i]:.1f}' for i in range(3)); v=p['soll'][0]/1000
    pr=re.search(r'walls: (\d+), infill: (\d+)',m[0]) if m else None
    R.append([art,p['name'],k,n,p['material'] if art!='Kauf' else '',dim,round(v,1),round(v*rho.get(p['material'],0),1) if art!='Kauf' else '',f'{pr[1]} Wände, {pr[2]} % Füllung' if pr else '',OPT.get(k,'')])
    if art!='Kauf':
        for st in p['steps']:
            if st['op']=='cut' or st.get('cut'):
                for d in ([st['d'][0]] if st['op']=='pipe' else circ(st['shape'])):
                    if ('ins' in st['name'] or st['name'][:2]=='si') and d in(4.0,5.6,6.4): ins[({4.0:'M3',5.6:'M4',6.4:'M5'}[d],OPT.get(k,''))]+=n
R.sort(key=lambda r:({'Druck':0,'Fertigung':1,'Kauf':2}[r[0]],r[9],r[1]))
for (t,o),c in sorted(ins.items()): R.append(['Normteil',f'Messing-Einpressmutter {t}','',c,'Messing','','','','aus den Bohrungen im Modell gezählt',o])
for r in [['Linsenschraube M3x6, Kopf höchstens 2 mm hoch',14,'Haubenbleche an Endwände und hinten',''],['Linsenschraube M3x12, Kopf höchstens 2 mm hoch',12,'Haubenbleche Dach und Front in die drei Arme',''],['Linsenschraube M3x8',8,'Rückhauben an Füße und Wangen',''],['Senkschraube M3x12',4,'Klemmplatten der Welle',''],['Senkschraube M3x10',2,'Riemenkasten an Lagerplatte',''],
 ['Linsenschraube M3x8',2,'Deckel des Platinenkastens',''],['Linsenschraube M3x6',3,'Platine',''],['Linsenschraube M3x10 mit Scheibe',4,'Motor NEMA 17 an Motorhalter',''],['Zylinderschraube M3x16',2,'Verschlussblock','Verschlussblock'],['Linsenschraube M3x14',1,'Kappe der Gabellichtschranke',''],
 ['Madenschraube M3x6',2,'Sensoren in den Haltern Haube auf und zu',''],['Madenschraube M4x8',1,'Arm mit Riemenscheibe auf der Welle',''],['Zylinderschraube M4x12',2,'Gabellichtschranke auf Unterlage',''],['Senkschraube M4x10',2,'Unterlage auf Profil',''],['Nutenstein Nut 8, M4',2,'Unterlage auf Profil',''],
 ['Zylinderschraube M6x16 mit Scheibe',8,'Kabelkanäle auf Profil',''],['Senkschraube M6x16',4,'Platinenkasten auf Profil',''],['Zylinderschraube M6x16 mit Scheibe',7,'Lagerplatte 2, Motorhalter 3, Sensorhalter 2',''],['Nutenstein Nut 8, M6',39,'18 Greifer, 8 Kanäle, 4 Kasten, 7 Halter und Lager, 2 Wangen',''],
 ['Zylinderschraube M8x25 mit Scheibe',8,'Füße an Profil',''],['Nutenstein Nut 8, M8',8,'Füße an Profil',''],['Zylinderschraube M6x20 mit Scheibe',4,'Füße auf den Tisch, Langloch',''],['Zylinderschraube M6x16 mit Scheibe',2,'Wangen an Profil',''],['Doppelseitiges Klebeband oder Kontaktkleber',1,'Eckleisten vollflächig an die Haubenbleche','']]:
    R.append(['Normteil',r[0],'',r[1],'','','','',r[2],r[3]])
w=csv.writer(open(sys.argv[2],'w',encoding='utf-8-sig',newline=''),delimiter=';'); w.writerow(['Art','Teil','Schlüssel im Modell','Stück','Material im Modell','Maße mm','Volumen cm3','Masse massiv g','Druck / Verwendung','Option']); w.writerows(R)
c=collections.Counter(r[0] for r in R); print(c, sum(r[3] for r in R if r[0]=='Druck'),dict(ins))
