import sys,os,json,math; sys.path.insert(0,'.')
from occ import *
import vtk,numpy as np
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.StlAPI import StlAPI_Writer
from OCP.STEPControl import STEPControl_Writer,STEPControl_AsIs
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox as BX,BRepPrimAPI_MakeCylinder as CY
from OCP.gp import *
from PIL import Image,ImageDraw,ImageFont
O='/mnt/project-files/werkzeugrack/feilhilfe-welle'; os.makedirs(O,exist_ok=True)
P=json.load(open('feil.json'))['parts']; B={p['key']:build(p) for p in P}; N={'feil_ende':2,'feil_mitte':1}
def stl(s,f): BRepMesh_IncrementalMesh(s,.04,False,.2,True); w=StlAPI_Writer(); w.ASCIIMode=False; w.Write(s,f)
for k,n in N.items():
    stl(B[k],f'{O}/{k}_{n}x.stl'); w=STEPControl_Writer(); w.Transfer(B[k],STEPControl_AsIs); w.Write(f'{O}/{k}_{n}x.step')
bx=lambda a,b:BX(gp_Pnt(*a),gp_Pnt(*b)).Shape()
A=[(put(B[p['key']],m),p['color']) for p in P for m in p['places']]
A.append((put(build([q for q in json.load(open('../v9/rack.json'))['parts'] if q['key']=='profil'][0]),[[1,0,0,0],[0,0,1,-40],[0,-1,0,-20]]),'#c3c8cd'))
for p in P[:2]:
    for m in p['places']:
        for x in(-19,19):
            for y in(-20,20): A.append((put(comp(CY(gp_Ax2(gp_Pnt(x,y,8),gp_Dir(0,0,1)),6,1.6).Shape(),CY(gp_Ax2(gp_Pnt(x,y,9.6),gp_Dir(0,0,1)),5,6).Shape()),m),'#5b6570'))
A.append((bx((-329.6,-120,11),(-309.6,80,16)),'#3f4a54')); A.append((put(CY(gp_Ax2(gp_Pnt(0,0,0),gp_Dir(0,-1,0)),12,100).Shape(),[[1,0,0,-319.6],[0,1,0,-125],[0,0,1,13.5]]),'#b45309'))
def pic(f,tgt,eye,scale,W,H,lab,title):
    r=vtk.vtkRenderer(); r.SetBackground(1,1,1)
    for s,c in A:
        stl(s,'/tmp/q.stl'); R=vtk.vtkSTLReader(); R.SetFileName('/tmp/q.stl'); R.Update(); pd=R.GetOutput(); m=vtk.vtkPolyDataMapper(); m.SetInputData(pd); a=vtk.vtkActor(); a.SetMapper(m); a.GetProperty().SetColor(*[int(c[i:i+2],16)/255 for i in(1,3,5)]); a.GetProperty().SetAmbient(.35); a.GetProperty().SetDiffuse(.7); r.AddActor(a)
        e=vtk.vtkFeatureEdges(); e.SetInputData(pd); e.SetFeatureAngle(25); e.ColoringOff(); m=vtk.vtkPolyDataMapper(); m.SetInputConnection(e.GetOutputPort()); a=vtk.vtkActor(); a.SetMapper(m); a.GetProperty().SetColor(.1,.1,.12); a.GetProperty().SetLineWidth(1.5); r.AddActor(a)
    w=vtk.vtkRenderWindow(); w.SetOffScreenRendering(1); w.SetSize(W,H); w.SetMultiSamples(8); w.AddRenderer(r); c=r.GetActiveCamera(); c.ParallelProjectionOn(); c.SetFocalPoint(*tgt); c.SetPosition(*[t+e for t,e in zip(tgt,eye)]); c.SetViewUp(0,0,1); c.SetParallelScale(scale); r.ResetCameraClippingRange(); w.Render()
    g=vtk.vtkWindowToImageFilter(); g.SetInput(w); g.ReadFrontBufferOff(); g.Update(); im=Image.fromarray(np.array(g.GetOutput().GetPointData().GetScalars()).reshape(H,W,-1)[::-1].astype('uint8')).convert('RGB'); d=ImageDraw.Draw(im); F=lambda s:ImageFont.truetype('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf',s)
    d.text((40,30),title,font=F(38),fill='#111')
    for t,p,(X,Y) in lab:
        r.SetWorldPoint(*p,1); r.WorldToDisplay(); q=r.GetDisplayPoint(); x,y=q[0],H-q[1]; ft=F(27); tw=d.textlength(t,font=ft); d.line((x,y,X,Y),fill='#b91c1c',width=3); d.ellipse((x-6,y-6,x+6,y+6),fill='#b91c1c'); d.rectangle((X-tw/2-9,Y-21,X+tw/2+9,Y+21),fill='white',outline='#b91c1c'); d.text((X-tw/2,Y-17),t,font=ft,fill='#111')
    im.save(f'{O}/{f}')
pic('feilhilfe-uebersicht.png',(0,0,0),(-500,-900,700),235,2400,1100,[('Endstück, Welle stößt innen an',(-338,0,21),(330,250)),('Mittelstück, Kerbe bei 323 mm von links',(-7,-31,7),(1250,820)),('Endstück, um 180 Grad gedreht',(338,0,21),(2050,200)),('Rackprofil, 80 mm breite Seite',(150,-40,-20),(1850,900)),('Welle 660 mm',(-150,0,12),(900,250))],'Feilhilfe: alle drei Stücke bleiben festgeschraubt, bis alle Flächen fertig sind')
A=A[:-2]
pic('feilhilfe-detail.png',(-318,0,8),(-420,-700,620),46,1800,1300,[('Passstift 5x20, gehärtet: Tiefenanschlag',(-319.6,-10.3,11),(560,1130)),('Feile läuft quer in diesem 20,8 mm breiten Fenster',(-319.6,4,12),(900,170)),('M6x20 in die Profilnut',(-300.6,-20,15),(1430,1010)),('Welle',(-285,0,12),(1560,330))],'Endstück ohne Feile')
