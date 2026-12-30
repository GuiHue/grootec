"""Exploded view of the 9 pocket rack: offsets per part (mm) -> explosion.json and pictures. explo.py outdir"""
import sys,json; OUT=sys.argv[1]; sys.argv=['x','rack.json']
from coll import *
import vtk
from vtk.util.numpy_support import numpy_to_vtk
import numpy as np
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.StlAPI import StlAPI_Writer
from PIL import Image,ImageDraw,ImageFont
H=330
OFF={ # hood
'blech_dach':(0,-60,H+170),'dachbuerste':(0,60,H+120),'blech_vorn':(0,-330,H-60),'buerste_vorn':(0,-330,H-130),'leiste_vorn_l':(-20,-200,H+60),'leiste_vorn_r':(20,-200,H+60),
'blech_hinten_1':(-60,190,H+20),'blech_hinten_2':(-20,190,H+20),'blech_hinten_3':(20,190,H+20),'blech_hinten_4':(60,190,H+20),'leiste_hinten_l':(-20,90,H+80),'leiste_hinten_r':(20,90,H+80),'buerste_hinten':(0,190,H-60),
'endwand_links':(-200,0,H),'endwand_rechts':(260,0,H),'arm_links':(-60,0,H-40),'arm':(0,0,H-40),'arm_rechts':(60,0,H-40),'verschlussblock':(130,-60,H-60),
'welle':(0,0,H-110),'klemmplatte':(0,60,H-90),'distanz_links':(-30,0,H-160),'distanz_rechts':(30,0,H-160),'schaltschraube':(0,-20,H-110),
# places
'nbt30':(0,-330,60),'aufnahme':(0,-70,90),'aufnahme_9':(0,-70,90),'schraube_m6':(0,0,165),'tpu_ring':(0,0,135),'madenschraube':(0,0,150),'sensor_m8':(0,-170,30),'sensor_omron':(0,-120,130),'led5':(0,-60,40),
'gabel':(110,-90,110),'gabelkappe':(110,-90,170),'gabelplatte':(110,-90,50),'gabelstecker':(90,50,120),
# frame
'endkappe':(0,0,0),'fuss_a':(0,110,0),'fuss_b':(0,110,0),'fuss_links':(0,110,0),'fuss_rechts':(0,110,0),'kugellager':(0,110,70),'halter_zu':(-70,-40,60),'gummi_zu':(-70,-40,110),'halter_offen':(110,120,0),'gummi_offen':(110,120,50),
'kanal':(0,235,0),'kanal_rechts':(0,235,0),
# drive
'riemenkasten':(0,60,210),'riemen_haube':(0,130,130),'zwischenrad':(0,170,60),'achse_m5':(60,170,60),'riemen_motor':(-20,215,20),'ritzel':(-20,250,0),'nema17':(-60,290,0),'motorhalter':(-30,150,0),'lagerplatte':(50,215,0),
# covers and box
'rueckhaube_links':(-20,470,0),'rueckhaube_mitte_l':(-7,470,0),'rueckhaube_mitte_r':(7,470,0),'rueckhaube_rechts':(20,470,0),'wange_links':(-90,470,0),'wange_rechts':(90,470,0),
'platinenkasten':(0,640,0),'platine_liegend':(0,640,75),'platinendeckel':(0,640,140),'stecker_hinten':(0,700,0),
# air option
'blasduese_r':(0,120,190),'blasduese_l':(0,120,190),'winkel':(0,120,240),'luftschlaeuche':(0,360,150),'verteilerblock':(-60,330,30)}
SGN={'endkappe':lambda c:(80 if c[0]>0 else -80,0,0),'kugellager':lambda c:(0,110,60)}
AIR={'blasduese_r','blasduese_l','winkel','luftschlaeuche','verteilerblock'}
P={p['key']:p for p in R['parts']}
cen=lambda b:[(b[i]+b[i+3])/2 for i in range(3)]
def off(k,b): return SGN[k](cen(b)) if k in SGN else OFF.get(k,(0,0,0))
json.dump({k:[list(off(a[0],a[4])) for a in I if a[0]==k] for k in P},open('explosion.json','w'))
def poly(s,k):
    BRepMesh_IncrementalMesh(s,.15,False,.35,True); w=StlAPI_Writer(); w.ASCIIMode=False; w.Write(s,'/tmp/x.stl')
    r=vtk.vtkSTLReader(); r.SetFileName('/tmp/x.stl'); r.Update(); return r.GetOutput()
base={}
def scene(name,az,el,air,title,labels,W=2400,HH=1700,only=None):
    ren=vtk.vtkRenderer(); ren.SetBackground(1,1,1); cs=[]
    for a in I:
        k,i,_,s,b=a
        if (k in AIR)!=air and k in AIR: continue
        if k not in base: base[k,i]=poly(s,k)
        o=off(k,b); hx=P[k]['color']; c=[int(hx[j:j+2],16)/255 for j in(1,3,5)]
        pd=base[k,i]; m=vtk.vtkPolyDataMapper(); m.SetInputData(pd); m.ScalarVisibilityOff(); ac=vtk.vtkActor(); ac.SetMapper(m); ac.SetPosition(*o); ac.GetProperty().SetColor(*c); ac.GetProperty().SetAmbient(.35); ac.GetProperty().SetDiffuse(.7); ren.AddActor(ac)
        f=vtk.vtkFeatureEdges(); f.SetInputData(pd); f.SetFeatureAngle(25); f.BoundaryEdgesOff(); f.ManifoldEdgesOff(); f.NonManifoldEdgesOff(); f.ColoringOff()
        em=vtk.vtkPolyDataMapper(); em.SetInputConnection(f.GetOutputPort()); ea=vtk.vtkActor(); ea.SetMapper(em); ea.SetPosition(*o); ea.GetProperty().SetColor(.1,.1,.12); ea.GetProperty().SetLineWidth(1.2); ren.AddActor(ea)
        cs.append((k,i,[x+y for x,y in zip(cen(b),o)]))
    w=vtk.vtkRenderWindow(); w.SetOffScreenRendering(1); w.SetSize(W,HH); w.SetMultiSamples(8); w.AddRenderer(ren)
    cam=ren.GetActiveCamera(); cam.ParallelProjectionOn(); A,E=math.radians(az),math.radians(el); cam.SetFocalPoint(0,0,0); cam.SetPosition(3000*math.cos(E)*math.sin(A),-3000*math.cos(E)*math.cos(A),3000*math.sin(E)); cam.SetViewUp(0,0,1); ren.ResetCamera()
    lt=vtk.vtkLight(); lt.SetLightTypeToHeadlight(); ren.AddLight(lt)
    # fit
    w.Render(); 
    def proj(p): ren.SetWorldPoint(*p,1); ren.WorldToDisplay(); d=ren.GetDisplayPoint(); return d[0],HH-d[1]
    im0=None
    def grab():
        g=vtk.vtkWindowToImageFilter(); g.SetInput(w); g.ReadFrontBufferOff(); g.Update(); d=g.GetOutput(); n=np.array(d.GetPointData().GetScalars()).reshape(HH,W,-1)[::-1]; return n
    n=grab(); ys,xs=np.where((n<250).any(2)); bx=(xs.min(),ys.min(),xs.max(),ys.max())
    sc=max((bx[2]-bx[0])/(W*.93),(bx[3]-bx[1])/(HH*.88)); cx,cy=(bx[0]+bx[2])/2,(bx[1]+bx[3])/2
    ps=cam.GetParallelScale(); mm=2*ps/HH; cam.SetViewUp(0,0,1)
    vu=vtk.vtkMath; 
    fwd=np.array(cam.GetDirectionOfProjection()); up=np.array([0,0,1.]); r_=np.cross(fwd,up); r_/=np.linalg.norm(r_); u_=np.cross(r_,fwd); mv=r_*(cx-W/2)*mm-u_*(cy-HH/2-30*sc)*mm
    fp,po=np.array(cam.GetFocalPoint()),np.array(cam.GetPosition()); cam.SetFocalPoint(*(fp+mv)); cam.SetPosition(*(po+mv)); cam.SetParallelScale(ps*sc); ren.ResetCameraClippingRange(); w.Render(); n=grab()
    im=Image.fromarray(n.astype('uint8')).convert('RGB'); d=ImageDraw.Draw(im); F=lambda s:ImageFont.truetype('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf',s)
    d.text((40,30),title,font=F(40),fill='#111'); used=[]
    for t,k,i,*sh in labels:
        q=[c for c in cs if c[0]==k and c[1]==i][0]; x,y=proj([v+w for v,w in zip(q[2],sh[0] if sh else (0,0,0))]); f=F(23); tw=d.textlength(t,font=f)+14; best=None
        for rad in range(60,420,20):
            for a in range(0,360,20):
                X=x+rad*math.cos(math.radians(a)); Y=y+rad*math.sin(math.radians(a)); r=(X-tw/2,Y-17,X+tw/2,Y+17)
                if r[0]<8 or r[1]<95 or r[2]>W-8 or r[3]>HH-8 or any(r[0]<u[2]+5 and u[0]<r[2]+5 and r[1]<u[3]+5 and u[1]<r[3]+5 for u in used): continue
                z=n[int(r[1]):int(r[3]),int(r[0]):int(r[2])]; c=(z<250).any(2).mean()*400+rad
                if best is None or c<best[0]: best=(c,r,X,Y)
        _,r,X,Y=best; used.append(r); d.line((x,y,X,Y),fill='#b91c1c',width=2); d.ellipse((x-5,y-5,x+5,y+5),fill='#b91c1c'); d.rectangle(r,fill='white',outline='#b91c1c'); d.text((r[0]+7,r[1]+3),t,font=f,fill='#111')
    im.save(f'{OUT}/{name}.png')
L1=[('Dachblech','blech_dach',0),('Frontblech','blech_vorn',0),('Bürste vorn','buerste_vorn',0),('Eckleiste vorn (2)','leiste_vorn_l',0),('Endwand links','endwand_links',0),('Endwand rechts','endwand_rechts',0),('Arm links','arm_links',0),('Arm mit Riemenscheibe','arm',0),('Arm rechts','arm_rechts',0),('Verschlussblock (abnehmbar)','verschlussblock',0),('Welle 12 mm','welle',0),
('Riemenkasten','riemenkasten',0),('Greifer 1 bis 8','aufnahme',1),('Greifer 9','aufnahme_9',0),('Werkzeug BT30','nbt30',3),('Sensor M8 (9)','sensor_m8',2),('Lichtschranke','gabel',0),('Sensorkappe','gabelkappe',0),('Aluplatte 3 mm','gabelplatte',0),('Profil 40x80, 711 mm','profil',0),('Endkappe (2)','endkappe',0),('Sensorhalter Haube zu','halter_zu',0),('Omron TL-W3MB2 (2)','sensor_omron',0)]
L2=[('Fuß ganz links','fuss_links',0),('Fuß ganz rechts','fuss_rechts',0),('Kugellager (4)','kugellager',1),('Kabelkanal','kanal',0),('Kabelkanal rechts','kanal_rechts',0),('NEMA 17','nema17',0),('Motorhalter','motorhalter',0),('Lagerplatte','lagerplatte',0),('Zwischenrad','zwischenrad',0),('Rückhaube links','rueckhaube_links',0),('Rückhaube Mitte links','rueckhaube_mitte_l',0),('Rückhaube Mitte rechts','rueckhaube_mitte_r',0),('Rückhaube rechts','rueckhaube_rechts',0),('Wange (2)','wange_links',0),('Platinenkasten','platinenkasten',0),('Platine','platine_liegend',0),('Kastendeckel','platinendeckel',0),('D-Sub 15 zum Schaltschrank','stecker_hinten',0),('Blech hinten (4)','blech_hinten_3',0),('Eckleiste hinten (2)','leiste_hinten_r',0),('Bürste hinten','buerste_hinten',0,(150,0,0)),('Hülse und M6x20 (18)','schraube_m6',13),('TPU-Ring (18)','tpu_ring',15),('Welle 12 mm','welle',0,(250,0,0)),('Dachblech','blech_dach',0),('Riemenkasten','riemenkasten',0),('Sensorhalter Haube offen','halter_offen',0)]
L3=[('Option: Blasdüse (9)','blasduese_r',1),('Option: Winkel M5 (9)','winkel',6),('Option: Schläuche','luftschlaeuche',0),('Option: Luftverteiler','verteilerblock',0)]
os.makedirs(OUT,exist_ok=True) if (os:=__import__('os')) else 0
scene('explosion-vorn',28,24,False,'BT30-Rack mit 9 Plätzen, Explosionsansicht von vorn (ohne Luft)',L1)
scene('explosion-hinten',152,26,False,'BT30-Rack mit 9 Plätzen, Explosionsansicht von hinten (ohne Luft)',L2)
scene('explosion-hinten-luft',152,26,True,'Explosionsansicht von hinten mit Option Blasluft',L3)
