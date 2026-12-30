"""Derives the sources of the 9 pocket rack with lying sensor (src9) from the 8 pocket sources."""
import os,re,shutil,sys
A,B=sys.argv[1:3]
if os.path.isdir(B): shutil.rmtree(B)
os.makedirs(B)
T={f[:-4]:open(f'{A}/{f}').read() for f in os.listdir(A) if f.endswith('.txt') and not f.endswith('.asm.txt') and f!='spindel.txt'}
def r(f,a,b,n=1):
    c=T[f].count(a); assert c==n,(f,a,c); T[f]=T[f].replace(a,b)
def shx(f,fn):
    """moves every absolute x in point lists and planes: fn(x)->x"""
    s=T[f]; g=lambda x:f'{x:.2f}'
    s=re.sub(r'(on yz\()(-?[\d.]+)( mm\))',lambda m:m[1]+g(fn(float(m[2])))+m[3],s)
    s=re.sub(r'(\[)(-?[\d.]+)( mm, -?[\d.]+ mm, -?[\d.]+ mm(?=\]))',lambda m:m[1]+g(fn(float(m[2])))+m[3],s)
    T[f]=s
P=[73*(i-4.5) for i in range(10)]            # pocket 1..9, station 10 = sensor
HL,HR=-357.5,357.5; AL,AR=-294.,332.; E=59.; W=358.5
# ---- profile, shaft, feet
r('profil','(n - 1) * pitch + 65 mm','(n - 1) * pitch + 54 mm')
r('welle','on yz(-length / 2)','on yz(-311 mm)'); r('welle','param length = 500 mm in 300..600 mm','param length = 660 mm in 300..700 mm')
r('welle','yz(-236.2 mm)','yz(-297.2 mm)'); r('welle','yz(250 mm)','yz(349 mm)')
r('fuss_links','rect(15 mm, 23 mm, center: [13.5 mm, 59.5 mm])','rect(16.5 mm, 23 mm, center: [12.75 mm, 59.5 mm])')
r('fuss_links','center: [13.5 mm, 75.5 mm]','center: [11.5 mm, 75.5 mm]')
r('fuss_rechts','[[0, 20 mm], [6.5 mm, 60 mm]]','[[0, 20 mm], [0, 60 mm]]')
T['fuss_rechts']=re.sub(r'  sketch drop_plan.*\n.*\n  sketch inlet_plan.*\n.*\n','',T['fuss_rechts']); assert 'drop' not in T['fuss_rechts'].split('sketch tunnel')[1]
T['distanz_rechts']=T['distanz_rechts'].replace('15.3 mm','9.5 mm')
# ---- forks: front corners of the root cut back for the hood switch, mirrored one for pocket 9
r('aufnahme','  root = extrude(root_plan, root_t)\n','''  root = extrude(root_plan, root_t)
  sketch corner_plan on xy(-1 mm) { corners = rect(3 mm, 13 mm, center: [width / 2 - 0.5 mm, 31.5 mm]) + rect(3 mm, 13 mm, center: [-width / 2 + 0.5 mm, 31.5 mm]) }
  corners = cut(corner_plan, depth: -12 mm)
''')
T['aufnahme']=T['aufnahme'].replace('cut(corner_plan, depth: -12 mm)','cut(corner_plan)')
n=T['aufnahme'].replace('part "Aufnahme (Greifer)"','part "Greifer Platz 9 (Sensorstecker)"')
i=n.index('  float_holes'); n=n[:i]+'''  // Room for the angled plug of the lying sensor and its cable (mirrored part: here on the left)
  sketch plug_plan on xy { plug = rect(12 mm, 14 mm, center: [-31 mm, 77.3 mm]) + rect(24 mm, 8 mm, center: [-22 mm, 79.8 mm]) }
  plug_room = cut(plug_plan)
'''+n[i:]
T['aufnahme_9']=n
# ---- hood
def hood(x):
    if abs(x)<200: return x
    if x<0:
        if x<-270: return x-E
        return x+(AL+233)
    if x>270: return x+E
    return x+(AR-233)
for f in ['blech_dach','blech_vorn']+['blech_hinten_%d'%i for i in(1,2,3,4)]+['leiste_vorn_l','leiste_vorn_r','leiste_hinten_l','leiste_hinten_r','endwand_links','endwand_rechts']: shx(f,hood)
r('blech_dach','591.40 mm','709.40 mm'); r('blech_vorn','591.40 mm','709.40 mm')
ln=lambda f,a,b:r(f,f', {a} mm)',f', {b:.2f} mm)')
ln('blech_hinten_1','59.10',(AL-3.6)-(HL+2.8)); ln('blech_hinten_2','199.40',-30-(AL+3.6)); ln('blech_hinten_3','210.80',(AR-3.6)-18.6); ln('blech_hinten_4','59.10',(HR-2.8)-(AR+3.6))
ln('leiste_vorn_l','310.60',369.6); ln('leiste_vorn_r','280.60',339.6); ln('leiste_hinten_l','265.70',324.7); ln('leiste_hinten_r','283.10',342.1)
r('buerste_vorn','in 77..100','in 70..100'); r('profil','in 77..100','in 70..100'); 
r('buerste_vorn','to: [(n - 1) * pitch / 2, -73.5 mm], count: n','to: [(n - 3) * pitch / 2, -73.5 mm], count: n - 1')
r('buerste_hinten','rect(21 mm, 60 mm, center: [arm_x, 0])','rect(21 mm, 60 mm, center: [arm_r, 0])'); r('buerste_hinten','  param drive_x','  param arm_r = 332 mm in 150..350 mm "Arm rechts"\n  param drive_x')
# ---- belt box 150 high (as in Fusion v3), nose corners broken for the closer pockets
for a,b in [('[-3.5 mm, 163 mm], [-1.5 mm, 165 mm], [41.5 mm, 165 mm], [53.5 mm, 153 mm]','[-3.5 mm, 148 mm], [-1.5 mm, 150 mm], [41.5 mm, 150 mm], [53.5 mm, 138 mm]'),
 ('[-1.9 mm, 162.4 mm], [-0.9 mm, 163.4 mm], [40.8 mm, 163.4 mm], [51.9 mm, 152.3 mm]','[-1.9 mm, 147.4 mm], [-0.9 mm, 148.4 mm], [40.8 mm, 148.4 mm], [51.9 mm, 137.3 mm]'),('0, 0, 165 mm','0, 0, 150 mm'),
 ('[7.2 mm, -12.7 mm], [-7.2 mm, -12.7 mm]','[7.2 mm, -11.4 mm], [5.9 mm, -12.7 mm], [-5.9 mm, -12.7 mm], [-7.2 mm, -11.4 mm]')]: r('riemenkasten',a,b)
r('dachbuerste','[-43.6 mm, 55.5 mm], [-15.5 mm, 49 mm], [-15.5 mm, 47.5 mm]','[-43.6 mm, 55.5 mm], [-15.5 mm, 34 mm], [-15.5 mm, 32.5 mm]')
# ---- switches
r('halter_zu','yz(-4.5 mm)','yz(-2.7 mm)'); r('halter_zu','extrude(bridge_plan, 9 mm)','extrude(bridge_plan, 5.4 mm)')
r('halter_zu','way_plan on yz(3 mm)','way_plan on yz(1.9 mm)'); r('halter_zu','cut(way_plan, depth: 6 mm)','cut(way_plan, depth: 3.8 mm)')
r('halter_zu','rect(5 mm, 11 mm, center: [-1 mm, -16.5 mm])','rect(4.2 mm, 11 mm, center: [-0.2 mm, -16.5 mm])'); r('halter_zu','[-1 mm, -16.5 mm, 102.6 mm]','[-0.2 mm, -16.5 mm, 102.6 mm]')
r('halter_offen','rect(39 mm, 23 mm, center: [10.5 mm, 17.5 mm]','rect(31.5 mm, 23 mm, center: [6.75 mm, 17.5 mm]'); r('halter_offen','[[19 mm, 5 mm, 20 mm]]','[[15.8 mm, 5 mm, 20 mm]]')
# ---- ducts
s=T['kanal']
for a,b in [('x0 = -302 mm in -302','x0 = -355.5 mm in -360'),('up = -269.5','up = -328.5'),('up_b = -115.5','up_b = -109.5'),('up_c = -38.5','up_c = -36.5'),('drop = -192.5','drop = -255.5'),('s1 = -248','s1 = -309'),('s2 = -286','s2 = -345'),
 ('  param drop','  param up_d = -182.5 mm in -300..300 mm "Mitte vierter Platz"\n  param s5 = -220 mm in -300..300 mm "Schraube 5"\n  param drop'),
 (' + rect(7 mm, 10 mm, center: [drop, 51 mm])',' + rect(7.4 mm, 10 mm, center: [up_d, 51 mm]) + rect(7 mm, 10 mm, center: [drop, 51 mm])'),
 ('center: [s4, 57 mm], corner: 2 mm)','center: [s4, 57 mm], corner: 2 mm) + rect(12 mm, 22 mm, center: [s5, 57 mm], corner: 2 mm)'),
 ('center: [s4, 60 mm])','center: [s4, 60 mm]) + circle(d: 6.6 mm, center: [s5, 60 mm])'),('center: [-231.1 mm, 49.5 mm]','center: [-292.1 mm, 49.5 mm]')]:
    assert s.count(a)==1,a; s=s.replace(a,b)
T['kanal']=s
r('kanal_rechts','center: [233 mm, 39 mm]','center: [332 mm, 39 mm]')
r('platinenkasten','center: [112.9 mm, 59.5 mm]','center: [112.4 mm, 59.5 mm]')
# ---- end cheeks: outer faces at +-358.5
for f,sg in(('wange_links',-1),('wange_rechts',1)):
    shx(f,lambda x:x+sg*(W-305))
r('wange_rechts','[[20.20 mm, 12.00 mm], [24.60 mm, 12.00 mm], [24.60 mm, 28.00 mm], [20.20 mm, 28.00 mm]]','[[20.20 mm, 52.00 mm], [24.60 mm, 52.00 mm], [24.60 mm, 68.00 mm], [20.20 mm, 68.00 mm]]')
r('wange_rechts','mm, 30 mm, 20 mm]','mm, 30 mm, 60 mm]'); r('wange_rechts','mm, 15 mm, 20 mm]','mm, 15 mm, 60 mm]')
r('wange_rechts','yz(333.50 mm)','yz(341.00 mm)'); r('wange_rechts','22.50 mm','15.00 mm'); T['wange_rechts']=T['wange_rechts'].replace('339.50 mm','348.00 mm')
# ---- rear covers
def rect(f,nm,x0,x1):
    s,c=re.subn(r'(sketch '+nm+r'_s on xy\([^)]*\) \{ r = polygon\(\[\[)(-?[\d.]+)( mm, [^\]]*\], \[)(-?[\d.]+)( mm, [^\]]*\], \[)(-?[\d.]+)( mm, [^\]]*\], \[)(-?[\d.]+)',lambda m:f'{m[1]}{x0:.2f}{m[3]}{x1:.2f}{m[5]}{x1:.2f}{m[7]}{x0:.2f}',T[f]); assert c==1,(f,nm,c); T[f]=s
def el(f,i,x): rect(f,f'el_{i}',x-5.25,x+5.25)
f='rueckhaube_links'; r(f,'yz(-302.00 mm)','yz(-355.50 mm)'); r(f,'126.00 mm','179.50 mm'); T[f]=T[f].replace('-297.00 mm','-350.50 mm')
rect(f,'ear_l',-287.6,-279.4); rect(f,'arm_way',-301,-287); el(f,0,P[0]+8); el(f,1,P[1]+8)
r(f,'  s0_0 = cut',f'''  sketch el_2_s on xy(110 mm) {{ r = polygon([[{P[2]-13.25} mm, 10 mm], [{P[2]-2.75} mm, 10 mm], [{P[2]-2.75} mm, 34 mm], [{P[2]-13.25} mm, 34 mm]]) }}
  el_2 = cut(el_2_s, depth: 40 mm)
  s0_0 = cut''')
el('rueckhaube_mitte_l',0,P[3]+8); el('rueckhaube_mitte_l',1,P[4]-8); el('rueckhaube_mitte_r',2,P[5]+8); el('rueckhaube_mitte_r',3,P[6]-8)
f='rueckhaube_rechts'; r(f,'138.00 mm','191.50 mm'); T[f]=T[f].replace('297.00 mm','350.50 mm')
rect(f,'ear_r',310.8,319.0); rect(f,'arm_way',325,339); rect(f,'pad_way',326.5,337.5); el(f,0,P[7]+8); el(f,1,P[8]-8)
T['rueckhaube_rechts']=T['rueckhaube_rechts'].replace('origin: [302 mm','origin: [355.5 mm')
# ---- blow-off hoses
h=T['luftschlaeuche']; i=h.index('  h1 ='); j=h.index('  h5 ='); k=h.index('  h7 ='); l=h.index('  main =')
x=lambda i,s:P[i]+s
left=f'''  h1 = tube(along: [[-120 mm, 37 mm, 27 mm], [-120 mm, 37 mm, 58 mm], [-124 mm, 31.2 mm, 78 mm], [-289 mm, 31.2 mm, 78 mm], [-296 mm, 27.5 mm, 69 mm], [{x(0,8)} mm, 27 mm, 70 mm], [{x(0,8)} mm, 27 mm, 86 mm]], d: 4 mm, bend: 7 mm)
  h2 = tube(along: [[-108 mm, 37 mm, 27 mm], [-108 mm, 37 mm, 58 mm], [-114 mm, 27 mm, 78 mm], [{x(1,8)} mm, 27 mm, 78 mm], [{x(1,8)} mm, 27 mm, 86 mm]], d: 4 mm, bend: 7 mm)
  h2b = tube(along: [[{x(2,-8)} mm, 27 mm, 78 mm], [{x(2,-8)} mm, 27 mm, 86 mm]], d: 4 mm)
  h3 = tube(along: [[-96 mm, 37 mm, 27 mm], [-96 mm, 37 mm, 54 mm], [{x(3,8)} mm, 28 mm, 70 mm], [{x(3,8)} mm, 27 mm, 86 mm]], d: 4 mm, bend: 7 mm)
  h4 = tube(along: [[-84 mm, 37 mm, 27 mm], [-84 mm, 37 mm, 54 mm], [-72 mm, 28 mm, 70 mm], [{x(4,-8)} mm, 27 mm, 70 mm], [{x(4,-8)} mm, 27 mm, 86 mm]], d: 4 mm, bend: 7 mm)
'''
right=h[j:k]
for a,b in(('46.5 mm',f'{x(5,8)} mm'),('107.5 mm, 27',f'{x(6,-8)} mm, 27')): assert a in right; right=right.replace(a,b)
r7=h[k:l].replace('200.5 mm',f'{x(7,8)} mm')
r7=r7.replace('[216 mm, 31.2 mm, 78 mm], [225 mm, 27.5 mm, 69 mm], [277.5 mm, 27 mm, 70 mm], [277.5 mm, 27 mm, 86 mm]',f'[{x(8,-20)} mm, 31.2 mm, 78 mm], [{x(8,-8)} mm, 27 mm, 78 mm], [{x(8,-8)} mm, 27 mm, 86 mm]')
T['luftschlaeuche']=h[:i]+left+right+r7+h[l:]
# ---- the lying sensor
r('buerste_vorn','    comb = all - ways','    sensor = rect(80 mm, 5 mm, center: [328.5 mm, -90.5 mm])\n    comb = all - ways - sensor')
T['gabel']='''partdown 3
part "Gabellichtschranke BGL 50A-003-S49, liegend" {
  material "Zinc" (density: 6600 kg/m3)
  color "#c96f2b"
  bought
  // Outline measured from the maker's model in the tool sensor document: 70 wide, 10 thick, beam 4 behind the tips
  sketch plan on xy(83 mm) { fork = polygon([[293.5 mm, -0.4 mm], [363.5 mm, -0.4 mm], [363.5 mm, -79.4 mm], [353.5 mm, -79.4 mm], [353.5 mm, -25.4 mm], [303.5 mm, -25.4 mm], [303.5 mm, -79.4 mm], [293.5 mm, -79.4 mm]]) }
  fork = extrude(plan, 10 mm)
  sketch holes_plan on xy(83 mm) { holes = circle(d: 4.4 mm, center: [298 mm, -3 mm]) + circle(d: 4.4 mm, center: [359 mm, -3 mm]) }
  holes = cut(holes_plan)
  stub = tube(along: [[305.5 mm, -1 mm, 88 mm], [305.5 mm, 8.6 mm, 88 mm]], d: 8 mm)
}
'''
T['gabelstecker']='''partdown 3
part "Winkelstecker M8 BCC M323 mit Kabel" {
  material "PUR" (density: 1200 kg/m3)
  color "#2b3036"
  bought
  nut = tube(along: [[305.5 mm, 2.9 mm, 88 mm], [305.5 mm, 9.9 mm, 88 mm]], d: 10 mm)
  head = tube(along: [[283 mm, 16.6 mm, 88 mm], [310.4 mm, 16.6 mm, 88 mm]], d: 15.2 mm)
  cable = tube(along: [[284 mm, 16.6 mm, 88 mm], [272 mm, 20 mm, 87 mm], [270.5 mm, 22.6 mm, 78 mm], [270.5 mm, 22.6 mm, 53 mm]], d: 4.6 mm, bend: 6 mm)
}
'''
T['gabelplatte']='''partdown 3
part "Unterlage Gabel 3 mm" {
  material "Aluminium AlMg3" (density: 2660 kg/m3)
  color "#c3c8cd"
  made by machine then grind
  // M4 threads for the fork, countersunk M4 to T-nuts in the profile, M3 thread for the cap
  sketch plan on xy(80 mm) { plate = polygon([[293.5 mm, -20 mm], [363.5 mm, -20 mm], [363.5 mm, 3.5 mm], [355.5 mm, 3.5 mm], [355.5 mm, 16 mm], [342 mm, 16 mm], [342 mm, 3.5 mm], [293.5 mm, 3.5 mm]]) }
  plate = extrude(plan, 3 mm)
  sketch taps_plan on xy(80 mm) { taps = circle(d: 3.3 mm, center: [298 mm, -3 mm]) + circle(d: 3.3 mm, center: [359 mm, -3 mm]) + circle(d: 2.5 mm, center: [349 mm, 10 mm]) + circle(d: 4.5 mm, center: [313 mm, 0]) + circle(d: 4.5 mm, center: [340 mm, 0]) }
  taps = cut(taps_plan)
  sink_1 = cut(along: [[313 mm, 0, 83 mm], [313 mm, 0, 80.7 mm]], d: 8.6 mm)
  sink_2 = cut(along: [[340 mm, 0, 83 mm], [340 mm, 0, 80.7 mm]], d: 8.6 mm)
}
'''
T['gabelkappe']='''partdown 3
part "Kappe der Gabellichtschranke" {
  material "PETG"
  color "#e07b39"
  made by print(walls: 3, infill: 100)
  sketch outer_plan on xy(81.9 mm) { outer = polygon([[291.9 mm, 0.6 mm], [365.1 mm, 0.6 mm], [365.1 mm, -81 mm], [351.9 mm, -81 mm], [351.9 mm, -27 mm], [305.1 mm, -27 mm], [305.1 mm, -81 mm], [291.9 mm, -81 mm]]) }
  outer = extrude(outer_plan, 12.7 mm)
  sketch room_plan on xy(82.7 mm) { room = polygon([[293.3 mm, 1 mm], [363.7 mm, 1 mm], [363.7 mm, -79.6 mm], [353.3 mm, -79.6 mm], [353.3 mm, -25.6 mm], [303.7 mm, -25.6 mm], [303.7 mm, -79.6 mm], [293.3 mm, -79.6 mm]]) }
  room = cut(room_plan, depth: -10.5 mm)
  sketch mouth_plan on xy(81.9 mm) { mouth = polygon([[293.3 mm, 1 mm], [363.7 mm, 1 mm], [363.7 mm, -20.5 mm], [363.1 mm, -20.5 mm], [363.1 mm, -79 mm], [353.3 mm, -79 mm], [353.3 mm, -25.6 mm], [303.7 mm, -25.6 mm], [303.7 mm, -79 mm], [293.9 mm, -79 mm], [293.9 mm, -20.5 mm], [293.3 mm, -20.5 mm]]) }
  mouth = cut(mouth_plan, depth: -0.8 mm)
  sketch rear_plan on xy(93.2 mm) { rear = polygon([[340 mm, 0], [358 mm, 0], [358 mm, 15 mm], [340 mm, 15 mm]]) }
  rear = extrude(rear_plan, 1.4 mm)
  sketch post_plan on xy(83 mm) { post = circle(d: 9 mm, center: [349 mm, 10 mm]) }
  post = extrude(post_plan, 10.2 mm)
  sketch holes_plan on xy(94.6 mm) { holes = circle(d: 9 mm, center: [298 mm, -3 mm]) + circle(d: 9 mm, center: [359 mm, -3 mm]) }
  holes = cut(holes_plan, depth: 1.5 mm)
  screw = cut(along: [[349 mm, 10 mm, 95 mm], [349 mm, 10 mm, 82 mm]], d: 3.4 mm)
  // Light passes through both inner walls
  window_l = cut(along: [[303 mm, -75.4 mm, 88 mm], [306 mm, -75.4 mm, 88 mm]], d: 5 mm)
  window_r = cut(along: [[351 mm, -75.4 mm, 88 mm], [354 mm, -75.4 mm, 88 mm]], d: 5 mm)
}
'''
# ---- plug that closes the laser windows, carried by the right arm; U-shaped plate closes the cap from below
i=T['arm_rechts'].rindex('}')
T['arm_rechts']=T['arm_rechts'][:i]+'''  // Two M3 screws across the web carry the plug of the lying sensor
  plug_1 = cut(along: [[-5 mm, -81.5 mm, -1 mm], [5 mm, -81.5 mm, -1 mm]], d: 3.4 mm)
  plug_2 = cut(along: [[-5 mm, -51.5 mm, -1 mm], [5 mm, -51.5 mm, -1 mm]], d: 3.4 mm)
}
'''
i=T['gabelplatte'].rindex('}')
T['gabelplatte']=T['gabelplatte'][:i]+'''  // Floor of the cap: runs under both prongs of the fork, 0.2 mm inside the mouth of the cap
  sketch floor_plan on xy(80 mm) { floor = polygon([[294.1 mm, -19 mm], [362.9 mm, -19 mm], [362.9 mm, -78.8 mm], [353.5 mm, -78.8 mm], [353.5 mm, -25.4 mm], [303.5 mm, -25.4 mm], [303.5 mm, -78.8 mm], [294.1 mm, -78.8 mm]]) }
  floor = extrude(floor_plan, 3 mm)
}
'''
T['verschlussblock']='''partdown 3
part "Verschlussblock Messsensor" {
  material "PETG"
  color "#e07b39"
  made by print(walls: 3, infill: 15)
  // Sits in the slot of the fork when the hood is closed and covers both laser windows. Drawn in rack coordinates, hood closed
  sketch foot_plan on xy(84 mm) { foot = polygon([[307.1 mm, -79 mm], [349.9 mm, -79 mm], [349.9 mm, -30 mm], [307.1 mm, -30 mm]]) }
  foot = extrude(foot_plan, 1.2 mm)
  sketch body_plan on xy(85.2 mm) { body = polygon([[306.1 mm, -80 mm], [350.9 mm, -80 mm], [350.9 mm, -29 mm], [306.1 mm, -29 mm]]) }
  body = extrude(body_plan, 19.6 mm)
  // Two cheeks beside the web of the arm, brass inserts M3 pressed in from the right
  sketch cheek_plan on xy(104.8 mm) { cheeks = polygon([[324.8 mm, -76 mm], [328.3 mm, -76 mm], [328.3 mm, -33 mm], [324.8 mm, -33 mm]]) + polygon([[335.7 mm, -76 mm], [342.5 mm, -76 mm], [342.5 mm, -33 mm], [335.7 mm, -33 mm]]) }
  cheeks = extrude(cheek_plan, 14 mm)
  way_1 = cut(along: [[324 mm, -70 mm, 113 mm], [343 mm, -70 mm, 113 mm]], d: 3.4 mm)
  way_2 = cut(along: [[324 mm, -40 mm, 113 mm], [343 mm, -40 mm, 113 mm]], d: 3.4 mm)
  insert_1 = cut(along: [[343 mm, -70 mm, 113 mm], [336.5 mm, -70 mm, 113 mm]], d: 4 mm)
  insert_2 = cut(along: [[343 mm, -40 mm, 113 mm], [336.5 mm, -40 mm, 113 mm]], d: 4 mm)
}
'''
# ---- version 6: more room for board and wires, blow-off closed until it is fitted
PCB=dict(w=94,d=82,holes=[(3.6,51.2),(90.4,31.7),(46.6,77.4)],dx=20.9,dz=6.3)   # x from the left edge, y from the front edge
BX,BY=26.0,26.5; HO=[(BX+a,BY+b) for a,b in PCB['holes']]; DX,DZ=BX+PCB['dx'],10.1+PCB['dz']
pts=lambda q:'['+', '.join(f'[{a:g} mm, {b:g} mm]' for a,b in q)+']'
side='[[20 mm, 2 mm], [111 mm, 2 mm], [111 mm, 38.6 mm], [77.8 mm, 38.6 mm], [49.6 mm, 44.64 mm], [42.8 mm, 46.1 mm], [33 mm, 53.7 mm], [20 mm, 53.7 mm]]'
T['platinenkasten']=f'''partdown 3
part "Platinenkasten, liegend" {{
  material "PETG"
  color "#3f4a54"
  made by print(walls: 4, infill: 30)
  // x runs along the rack, y = 20 is the profile's back, z = 0 the table
  // why: board lies flat, up to 94 x 82. The first 20 mm of the board and everything above belong to the wires, D-Sub through the rear wall
  sketch back_plan on xz(-24 mm) {{ back = rect(96 mm, 62 mm, center: [73 mm, 35 mm], corner: 2 mm) }}
  back = extrude(back_plan, 4 mm)
  // Wire room behind the profile: ducts come in from both sides and from above
  sketch ring_plan on xz(-33 mm) {{ ring = rect(96 mm, 62 mm, center: [73 mm, 35 mm], corner: 2 mm) - rect(94.8 mm, 57.2 mm, center: [73 mm, 35 mm]) }}
  ring = extrude(ring_plan, 13 mm)
  sketch floor_plan on xy(2 mm) {{ floor = rect(97.7 mm, 91 mm, center: [73.15 mm, 65.5 mm]) }}
  floor = extrude(floor_plan, 3 mm)
  sketch rear_plan on xy(2 mm) {{ rear = rect(97.7 mm, 2 mm, center: [73.15 mm, 110 mm]) }}
  rear = extrude(rear_plan, 36.6 mm)
  sketch side_l_plan on yz(24.3 mm) {{ side = polygon({side}) }}
  side_l = extrude(side_l_plan, 1.3 mm)
  sketch side_r_plan on yz(120.4 mm) {{ side = polygon({side}) }}
  side_r = extrude(side_r_plan, 1.6 mm)
  // Board on posts with M3 inserts, 3.5 mm above the floor for the solder pins
  sketch post_plan on xy(2 mm) {{ posts = repeat(circle(d: 7 mm), at: {pts(HO)}) }}
  posts = extrude(post_plan, 6.5 mm)
  // Two bosses for the lid's screws
  sketch boss_plan on xz(-33 mm) {{ bosses = circle(d: 8 mm, center: [30.5 mm, 59.5 mm]) + circle(d: 8 mm, center: [115.5 mm, 59.5 mm]) }}
  bosses = extrude(boss_plan, 9 mm)
  sketch way_plan on xz(-20 mm) {{
    band = rect(100 mm, 16.8 mm, center: [73 mm, 40 mm])
    drops = rect(10.8 mm, 19 mm, center: [38.5 mm, 59.5 mm]) + rect(10.8 mm, 19 mm, center: [112.4 mm, 59.5 mm])
    all = band + drops
  }}
  ways = cut(way_plan, depth: 7.4 mm)
  // The ducts reach into both side walls
  sketch duct_plan on xz(-20 mm) {{ ducts = rect(4.2 mm, 21 mm, center: [26.1 mm, 40 mm]) + rect(4.2 mm, 21 mm, center: [119.9 mm, 40 mm]) + rect(2 mm, 21 mm, center: [24.5 mm, 40 mm]) + rect(2 mm, 21 mm, center: [121.5 mm, 40 mm]) }}
  ducts = cut(duct_plan, depth: 9.8 mm)
  // M6 countersunk into both rear grooves. Lower pair: ball-end key over the rear wall, before the board goes in
  sketch m6_plan on xz(-20 mm) {{ m6 = repeat(circle(d: 6.6 mm), at: [[60 mm, 20 mm], [92 mm, 20 mm], [64 mm, 60 mm], [89 mm, 60 mm]]) }}
  screws = cut(m6_plan, depth: 5 mm)
  sketch insert_plan on xy(8.5 mm) {{ pcb = repeat(circle(d: 4 mm), at: {pts(HO)}) }}
  pcb_inserts = cut(insert_plan, depth: 6 mm)
  sketch lid_insert_plan on xz(-26 mm) {{ lid = circle(d: 4 mm, center: [30.5 mm, 59.5 mm]) + circle(d: 4 mm, center: [115.5 mm, 59.5 mm]) }}
  lid_inserts = cut(lid_insert_plan, depth: 7 mm)
  // D-Sub 15: shell and both screw locks pass the rear wall
  // rough: height of the plug's middle above the board, measure the bought one
  sketch dsub_plan on xz(-108 mm) {{ dsub = rect(27 mm, 11.6 mm, center: [{DX:g} mm, {DZ:g} mm], corner: 2 mm) + rect(3.4 mm, 5.4 mm, center: [{DX-16.65:g} mm, {DZ:g} mm], corner: 1.6 mm) + rect(3.4 mm, 5.4 mm, center: [{DX+16.65:g} mm, {DZ:g} mm], corner: 1.6 mm) }}
  dsub = cut(dsub_plan, depth: 4 mm)
  // Cable of the lying sensor leaves here, the lid holds it down. It does not go through the board
  sketch laser_plan on xz(-108 mm) {{ laser = rect(5.4 mm, 10 mm, center: [86 mm, 34.6 mm]) }}
  laser_way = cut(laser_plan, depth: 4 mm)
  // Motor cable comes straight from the motor's side, not through the duct
  sketch motor_plan on yz(24 mm) {{ motor = rect(8 mm, 8 mm, center: [58 mm, 32 mm], corner: 2 mm) }}
  motor_way = cut(motor_plan, depth: -2 mm)
  // Room for the hoses of places 5 to 8 over the top edge
  sketch edge_plan on yz(121 mm) {{ edge = polygon([[33.1 mm, 63.9 mm], [33.1 mm, 66.1 mm], [30.9 mm, 66.1 mm]]) }}
  edge = cut(edge_plan, depth: 96 mm)
}}
'''
T['platinendeckel']='''partdown 3
part "Deckel des Platinenkastens" {
  material "PETG"
  color "#55626e"
  made by print(walls: 4, infill: 100)
  // Closes board and wire room. Follows the rear cover, so there is 30 mm of air above the front terminals. Two M3, then it lifts off
  sketch lid_plan on yz(24 mm) { lid = polygon([[33 mm, 63.8 mm], [34.5 mm, 63.8 mm], [34.5 mm, 55 mm], [43.5 mm, 48 mm], [50 mm, 46.6 mm], [78 mm, 40.6 mm], [112.6 mm, 40.6 mm], [112.6 mm, 36.6 mm], [111.2 mm, 36.6 mm], [111.2 mm, 38.6 mm], [77.8 mm, 38.6 mm], [49.6 mm, 44.64 mm], [42.8 mm, 46.1 mm], [33 mm, 53.7 mm]]) }
  lid = extrude(lid_plan, 98 mm)
  sketch hole_plan on xz(-32 mm) { holes = circle(d: 3.4 mm, center: [30.5 mm, 59.5 mm]) + circle(d: 3.4 mm, center: [115.5 mm, 59.5 mm]) }
  holes = cut(hole_plan, depth: 3 mm)
}
'''
f='rueckhaube_mitte_r'; i=T[f].index('  // The plug to the cabinet'); j=T[f].index('  s1_0 = cut')
T[f]=T[f][:i]+'''  // The board box stands out here, 10 mm behind the cover. Its lid ends under this edge
  sketch box_way_s on xy(42.8 mm) { r = polygon([[23.4 mm, 92 mm], [122.9 mm, 92 mm], [122.9 mm, 104 mm], [23.4 mm, 104 mm]]) }
  box_way = cut(box_way_s, depth: 42.8 mm)
'''+T[f][j:]
# elbow slots stay closed by a 0.6 mm skin: cut it out only where the blow-off is fitted
SKIN='[[20.6 mm, 98 mm], [30 mm, 92 mm], [34 mm, 84.4 mm], [33.47 mm, 84.12 mm], [29.55 mm, 91.58 mm], [20.28 mm, 97.49 mm]]'
for f in('rueckhaube_links','rueckhaube_mitte_l','rueckhaube_mitte_r','rueckhaube_rechts'):
    T[f],c=re.subn(r'(  sketch (el_\d)_s on xy\(110 mm\) \{ r = polygon\(\[\[)(-?[\d.]+)( mm.*\n  el_\d = cut\(el_\d_s, depth: 40 mm\)\n)',lambda m:m[0]+f'  sketch {m[2]}_skin_s on yz({float(m[3]):.2f} mm) {{ p = polygon({SKIN}) }}\n  {m[2]}_skin = extrude({m[2]}_skin_s, 10.50 mm)\n',T[f]); assert c in(2,3),(f,c)
r('rueckhaube_mitte_l','air_in = cut(along: [[-71 mm, 104 mm, 30 mm], [-71 mm, 94 mm, 30 mm]], d: 9 mm)','air_in = cut(along: [[-71 mm, 94 mm, 30 mm], [-71 mm, 98.4 mm, 30 mm]], d: 9 mm)')
# hoses of places 5 to 9 follow the new lid
h=T['luftschlaeuche']
for y,z in((65.5,46.3),(69.7,45.6),(73.9,44.7),(78.1,44.0)):
    assert h.count(f'{y} mm, 43.4 mm]')==2,y; h=h.replace(f'{y} mm, 43.4 mm]',f'{y} mm, {z} mm]')
assert h.count('48 mm, 48 mm]')==4; T['luftschlaeuche']=h.replace('48 mm, 48 mm]','45.5 mm, 50.6 mm]')
T['platine_liegend']=f'''partdown 3
part "Rack-Platine, 9 Plätze, liegend" {{
  material "PETG"
  color "#2f7d4f"
  bought
  // rough: outline and terminals of the 9 place board, parts on top
  sketch board_plan on xy(8.5 mm) {{ board = rect({PCB['w']} mm, {PCB['d']} mm, center: [{BX+PCB['w']/2:g} mm, {BY+PCB['d']/2:g} mm], corner: 1 mm) - {' - '.join(f'circle(d: 3.2 mm, center: [{a:g} mm, {b:g} mm])' for a,b in HO)} }}
  board = extrude(board_plan, 1.6 mm)
  sketch term_plan on xy(10.1 mm) {{ rows = rect(90.2 mm, 7.3 mm, center: [73 mm, 50.2 mm]) + rect(85 mm, 7.3 mm, center: [75.4 mm, 66.2 mm]) }}
  terminals = extrude(term_plan, 8.6 mm)
  sketch dsub_plan on xy(10.1 mm) {{ body = rect(39.2 mm, 15 mm, center: [{DX:g} mm, {BY+PCB['d']-7.5:g} mm]) }}
  dsub = extrude(dsub_plan, 12.5 mm)
  sketch shell_plan on xz(-114.5 mm) {{ shell = rect(25.3 mm, 8.4 mm, center: [{DX:g} mm, {DZ:g} mm], corner: 2 mm) }}
  shell = extrude(shell_plan, 6 mm)
  // rough: driver module on sockets with heat sink, 28 mm
  sketch driver_plan on xy(10.1 mm) {{ driver = rect(15.7 mm, 17.8 mm, center: [107.85 mm, 85.2 mm]) }}
  driver = extrude(driver_plan, 28 mm)
  sketch tall_plan on xy(10.1 mm) {{ tall = rect(12 mm, 8 mm, center: [102 mm, 101.5 mm]) + rect(8.6 mm, 8.5 mm, center: [115.3 mm, 101.75 mm]) }}
  tall = extrude(tall_plan, 12 mm)
}}
'''
T['stecker_hinten']=T['stecker_hinten'].replace('-146.6 mm','-159.5 mm').replace('-183.8 mm','-196.7 mm').replace('[46.9 mm, 16.4 mm]',f'[{DX:g} mm, {DZ:g} mm]')
# ---- fewer screw types (Guido, Dec 29): button heads ISO 7380 M3x8, M3x12, M4x12, M6x16, M6x20
def longer(f,name,e):
    """moves the end of a cut/tube along its own direction by e"""
    n=lambda v:f'{v:.2f}'
    pat=re.compile(r'(  '+name+r' = (?:cut|tube)\(along: \[\[)([^\]]*)(\], \[)([^\]]*)(\]\])'); m=pat.search(T[f]); assert m,(f,name)
    p,q=[[float(x.replace('mm','')) for x in g.split(',')] for g in (m[2],m[4])]; L=sum((a-c)**2 for a,c in zip(p,q))**.5
    T[f]=pat.sub(lambda m:m[1]+m[2]+m[3]+', '.join(n(c+(c-a)/L*e)+' mm' for a,c in zip(p,q))+m[5],T[f],1)
for f in('endwand_links','endwand_rechts'):
    for x in('f1','f2','r1','b1'): longer(f,'boss_'+x,1.3); longer(f,'ins_'+x,1.3)
for f,x in(('arm',(0,)),('arm_links',(0,1)),('arm_rechts',(0,1))):
    for i in x: longer(f,f'bb{i}',1.3); longer(f,f'ins_b{i}',1.3)
longer('leiste_hinten_l','b',1.3); longer('leiste_hinten_l','ins',1.3)
r('motorhalter','  motor_holes = cut(motor_plan, depth: 7 mm)\n','  motor_holes = cut(motor_plan, depth: 7 mm)\n  // Heads and washers of the four M3x8 lie 1.5 mm deep, 3.5 mm plate stay\n  sketch pocket_plan on yz(-15 mm) { pockets = rect(7.6 mm, 13.8 mm, center: [35 mm, 11.75 mm], corner: 3.7 mm) + rect(7.6 mm, 13.8 mm, center: [66 mm, 11.75 mm], corner: 3.7 mm) + rect(7.6 mm, 13.8 mm, center: [35 mm, 42.75 mm], corner: 3.7 mm) + rect(7.6 mm, 13.8 mm, center: [66 mm, 42.75 mm], corner: 3.7 mm) }\n  pockets = cut(pocket_plan, depth: 1.5 mm)\n')
r('motorhalter',', countersink_d: 12.6 mm',''); r('lagerplatte',', countersink_d: 12.6 mm',''); r('halter_offen',', countersink_d: 12.6 mm',''); r('halter_zu',', countersink_d: 12.6 mm','')
r('lagerplatte','[2.3 mm, ','[1.8 mm, ',2)
r('riemenkasten',', countersink_d: 6.2 mm',''); r('riemenkasten','Two M3 countersunk','Two M3x8 button heads')
r('klemmplatte',', countersink_d: 6.2 mm',''); r('klemmplatte','two countersunk M3x12','two M3x12 button heads')
r('gabelkappe','82 mm]], d: 3.4 mm)\n','82 mm]], d: 3.4 mm)\n  head_room = cut(along: [[349 mm, 10 mm, 95 mm], [349 mm, 10 mm, 92.4 mm]], d: 6.5 mm)\n')
for y in(70,40): r('verschlussblock',f'[336.5 mm, -{y} mm, 113 mm]',f'[335.9 mm, -{y} mm, 113 mm]')
r('verschlussblock','  insert_1 =','  head_1 = cut(along: [[324 mm, -70 mm, 113 mm], [326.8 mm, -70 mm, 113 mm]], d: 6.5 mm)\n  head_2 = cut(along: [[324 mm, -40 mm, 113 mm], [326.8 mm, -40 mm, 113 mm]], d: 6.5 mm)\n  insert_1 =')
longer('arm_links','insert_zu',2.5); longer('arm_rechts','insert_offen',2.5)
for f in('arm_links','arm_rechts'): r(f,'Steel screws M4x10','Steel screws M4x12')
r('schaltschraube','M4x10','M4x12'); r('schaltschraube','circle(d: 7 mm)','circle(d: 7.6 mm)'); r('schaltschraube','extrude(h, 4 mm)','extrude(h, 2.2 mm)'); r('schaltschraube','extrude(s, 9 mm','extrude(s, 11.8 mm')
for f in('fuss_links','fuss_a','fuss_b','fuss_rechts'):
    ux=-2.5 if f=='fuss_links' else 0      # hole() counts x from behind
    r(f,'[0, 60 mm]], d: 8.4 mm)',f'[{-ux:g} mm, 60 mm]], d: 6.6 mm)\n  // Heads and washers of the M6x20 lie 5 mm deep, 7 mm of plastic stay under them\n  bolt_low = cut(along: [[0, 13 mm, 20 mm], [0, 7 mm, 20 mm]], d: 13 mm)\n  bolt_high = cut(along: [[{ux:g} mm, 13 mm, 60 mm], [{ux:g} mm, 7 mm, 60 mm]], d: 13 mm)')
    T[f]=T[f].replace('M8','M6')
for f in('lagerplatte','riemenkasten'): T[f]=T[f].replace('46 mm, 60 mm]','41.3 mm, 57.3 mm]').replace('28 mm, 66 mm]','28.4 mm, 66 mm]')     # head stays clear of the rear cover
r('lagerplatte','[[16 mm, 25 mm, 60 mm], [16 mm, 25 mm, 20 mm]]','[[16.6 mm, 25 mm, 60 mm], [16.6 mm, 25 mm, 20 mm]]')
r('platinenkasten','  screws = cut(m6_plan, depth: 5 mm)\n','  screws = cut(m6_plan, depth: 5 mm)\n  // Room for the two upper heads, the roof of the wire room bulges 1.2 mm there\n  sketch bulge_plan on xz(-33 mm) { bulge = rect(14.4 mm, 2.2 mm, center: [64 mm, 66.1 mm]) + rect(14.4 mm, 2.2 mm, center: [89 mm, 66.1 mm]) }\n  bulge = extrude(bulge_plan, 13 mm)\n  sketch head_plan on xz(-24 mm) { heads = rect(11.6 mm, 3 mm, center: [64 mm, 64.3 mm]) + rect(11.6 mm, 3 mm, center: [89 mm, 64.3 mm]) }\n  head_room = cut(head_plan, depth: 9.5 mm)\n')
# third hole of the arms sat 1.3 mm beside the hole of the front sheet: the sheet follows the arms
for x in('-294.00','15.00','332.00'): r('blech_vorn',f'[{x} mm, -105.91 mm, 34.47 mm], [{x} mm, -103.37 mm, 33.92 mm]',f'[{x} mm, -105.64 mm, 35.72 mm], [{x} mm, -103.10 mm, 35.17 mm]')
r('platinenkasten','pcb_inserts = cut(insert_plan, depth: 6 mm)','pcb_inserts = cut(insert_plan, depth: 6.3 mm)')      # M3x8 with a plastic washer
# flats as long as the filing jig cuts them
T['welle'],n=re.subn(r'depth: 13\.\d* mm','depth: 20.8 mm',T['welle']); assert n==3
r('welle','flat_left_plan on yz(-297.2 mm)','flat_left_plan on yz(-290.2 mm)'); r('welle','flat_mid_plan on yz(18.5 mm)','flat_mid_plan on yz(22.4 mm)')
# ---- hood switches: Omron TL-W3MB2 (Guido, Dec 30) upright in a pocket, height set by a grub screw, because the data sheet gives no switching point
T['sensor_omron']='''partdown 3
part "Näherungsschalter Omron TL-W3MB2" {
  material "ABS"
  color "#3b3f45"
  bought
  // rough: 27x10x6 body from the data sheet, sensing face y = 0, upper end z = 0. Where along the face it switches is unknown (5 to 13.5 from the end assumed)
  sketch b on xy(-27 mm) { body = rect(10 mm, 6 mm, center: [0, 3 mm]) }
  body = extrude(b, 27 mm)
  sketch c on xy(-42 mm) { cable = circle(d: 2.9 mm, center: [0, 3 mm]) }
  cable = extrude(c, 15.5 mm)
  frame seat = place(origin: [0, 0, 0], z: [0, 0, 1], x: [1, 0, 0])
}
'''
T['halter_zu']='''partdown 3
part "Sensorhalter Haube zu" {
  material "PETG"
  color "#e07b39"
  made by print(walls: 5, infill: 60)
  // Rides on the profile in the gap between places 1 and 2. y = 0 is the profile's middle, z = 0 the table
  sketch tongue_plan on xz(25 mm) { tongue = rect(16 mm, 24 mm, center: [0, 20 mm], corner: 2 mm) }
  tongue = extrude(tongue_plan, 5 mm, down: true)
  sketch box_plan on xy(28 mm) { box = rect(16 mm, 16.6 mm, center: [0, -28.3 mm]) }
  box = extrude(box_plan, 46 mm)
  // Front part around the sensor, open below
  sketch front_plan on xy(44 mm) { front = rect(16 mm, 17 mm, center: [0, -42 mm]) }
  front = extrude(front_plan, 29.5 mm)
  sketch back_plan on xy(73 mm) { back = rect(10 mm, 3.4 mm, center: [0, -35.6 mm]) }
  back = extrude(back_plan, 14 mm)
  sketch bridge_plan on yz(-2.7 mm) { bridge = polygon([[-34.5 mm, 73 mm], [-34.5 mm, 86 mm], [22.6 mm, 86 mm], [25.4 mm, 83 mm], [25.4 mm, 47 mm], [20.1 mm, 47 mm], [20.1 mm, 80.1 mm], [-20.1 mm, 80.1 mm], [-20.1 mm, 73 mm]]) }
  bridge = extrude(bridge_plan, 5.4 mm)
  // End stop: the closed hood's arm rests here, 2 mm rubber on top
  sketch stop_plan on xy(84 mm) { stop = rect(4.2 mm, 11 mm, center: [-0.2 mm, -16.5 mm]) }
  stop_post = extrude(stop_plan, 18.6 mm)
  // Room for the cable's loop, open below so drops run out
  sketch room_plan on xy(62 mm) { room = rect(11.2 mm, 14.2 mm, center: [0, -27.1 mm]) }
  room = cut(room_plan, depth: 40 mm)
  sketch way_plan on yz(1.9 mm) { way = polygon([[-24.2 mm, 60 mm], [-24.2 mm, 84.6 mm], [22 mm, 84.6 mm], [24 mm, 82.4 mm], [24 mm, 46 mm], [20 mm, 46 mm], [20 mm, 80.1 mm], [-20 mm, 80.1 mm], [-20 mm, 60 mm]]) }
  way = cut(way_plan, depth: 3.8 mm)
  // Pocket for the Omron TL-W3MB2, it slides up and down. The window lets the cable through to the room
  sketch pocket_plan on xy(100 mm) { pocket = rect(10.3 mm, 6.35 mm, center: [0, -40.475 mm]) }
  pocket = cut(pocket_plan, depth: 57 mm)
  sketch window_plan on xy(56 mm) { window = rect(8 mm, 10 mm, center: [0, -36 mm]) }
  window = cut(window_plan, depth: 20 mm)
  // M3 insert and grub screw press the sensor's cable end against the back
  grub_insert = cut(along: [[0, -51 mm, 69 mm], [0, -42 mm, 69 mm]], d: 4 mm)
  m6 = hole(tongue.front, at: [[0, -30 mm, 20 mm]], d: 6.6 mm)
  frame seat = place(origin: [0, 0, 0], z: [0, 0, 1], x: [1, 0, 0])
  frame stop = place(origin: [-0.2 mm, -16.5 mm, 102.6 mm], z: [0, 0, 1], x: [1, 0, 0])
  frame print_bed = place(origin: [-8 mm, 0, 0], z: [-1, 0, 0], x: [0, 1, 0])
}
'''
q=T['halter_offen']; i,j=q.index('  sketch bore_plan'),q.index('  // Cable goes straight on'); q=q[:i]+q[j:]
i,j=q.index('  grub_way'),q.index('  m6 ='); q=q[:i]+'''  // Back wall and pocket for the Omron TL-W3MB2, it slides up and down
  sketch tall_plan on xy(50.6 mm) { tall = rect(14 mm, 6 mm, center: [0, 8.1 mm]) + rect(1.9 mm, 6 mm, center: [6.05 mm, 13 mm]) + rect(1.9 mm, 6 mm, center: [-6.05 mm, 13 mm]) }
  tall = extrude(tall_plan, 17 mm)
  sketch pocket_plan on xy(100 mm) { pocket = rect(10.3 mm, 6.35 mm, center: [0, 14.075 mm]) }
  pocket = cut(pocket_plan, depth: 62 mm)
  // M3 insert behind a way through the stop's post, the grub screw presses the sensor's cable end against the back
  grub_way = cut(along: [[0, 43 mm, 51 mm], [0, 23.6 mm, 51 mm]], d: 5.4 mm)
  grub_insert = cut(along: [[0, 43 mm, 51 mm], [0, 16 mm, 51 mm]], d: 4 mm)
'''+q[j:]
T['halter_offen']=re.sub(r'  frame sensor = .*\n','',q)
r('arm_links','rect(9 mm, 20 mm, center: [-41.5 mm, -6.8 mm])','rect(10 mm, 30.7 mm, center: [-63.2 mm, -22.35 mm])')
T['arm_links']=re.sub(r'  insert_zu = .*\n','  insert_zu = cut(along: [[1.9 mm, -58 mm, -33.5 mm], [1.9 mm, -69 mm, -33.5 mm]], d: 5.6 mm)\n',T['arm_links'])
r('arm_links','origin: [1.9 mm, -41.5 mm, -16.8 mm], z: [0, 0, -1]','origin: [1.9 mm, -58.2 mm, -33.5 mm], z: [0, 1, 0]')
T['arm_rechts']=re.sub(r'flag = polygon\(.*?\]\]\)','flag = polygon([[-25.39 mm, 37.55 mm], [-23.45 mm, 58.15 mm], [-32.41 mm, 59.00 mm], [-33.79 mm, 44.36 mm]])',T['arm_rechts'],1)
T['arm_rechts']=re.sub(r'  insert_offen = .*\n','  insert_offen = cut(along: [[0, -23.546 mm, 53.945 mm], [0, -36.489 mm, 55.164 mm]], d: 5.6 mm)\n',T['arm_rechts'])
T['arm_rechts']=re.sub(r'(  frame offen = place\(origin: )\[.*?\], z: \[.*?\]',r'\1[0, -23.844 mm, 53.973 mm], z: [0, 0.99559, -0.09376]',T['arm_rechts'])
r('rueckhaube_rechts','[339.00 mm, 47 mm], [325.00 mm, 47 mm]','[339.00 mm, 50 mm], [325.00 mm, 50 mm]')
json=None
for k,v in T.items(): open(f'{B}/{k}.txt','w').write(v)
print(len(T))
