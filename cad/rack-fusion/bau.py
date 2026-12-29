"""Builds the rack in Fusion from rack.json: one component per part, sketches, features, user parameters.
Run inside Fusion: exec this file, then use Bau(folder)."""
import adsk.core as C, adsk.fusion as F, json, math, re, time, os
VS=C.ValueInput.createByString
ID=re.compile(r'[A-Za-z_]\w*')
WORDS={'mm','deg','tan','floor','ceil'}
sym=lambda e:any(w not in WORDS for w in ID.findall(e))
DIR={'xy':(0,0,1),'xz':(0,-1,0),'yz':(1,0,0)}
OPS=F.FeatureOperations
def pt(p): return C.Point3D.create(p[0]/10,p[1]/10,p[2]/10)
def absx(v): return v[1] if v[0]>=0 else '-('+v[1]+')'
class Bau:
    def __init__(s,folder):
        s.app=C.Application.get(); s.data=json.load(open(os.path.join(folder,'rack.json'),encoding='utf-8'))
        s.des=F.Design.cast(s.app.activeProduct); s.root=s.des.rootComponent; s.warn=[]
    def params(s,rows):
        up=s.des.userParameters
        for n,e,u,l in rows:
            if not up.itemByName(n): up.add(n,VS(e),u,l)
    def part(s,key):
        p=[q for q in s.data['parts'] if q['key']==key][0]; t0=time.time(); tl=s.des.timeline; a=tl.markerPosition
        s.params(p['params'])
        occ=(getattr(s,'parent',None) or s.root).occurrences.addNewComponent(getattr(s,'M',None) or C.Matrix3D.create()); occ.isGroundToParent=True; s.c=occ.component; s.c.name=p['name']
        s.c.attributes.add('rack','key',key); s.pl={}
        for st in p['steps']:
            s.n=st['name']
            try: getattr(s,'do_'+{'extrude':'ext','cut':'ext','revcut':'rev','revolve':'rev','pipe':'pipe','fillet':'edge','chamfer':'edge'}[st['op']])(st)
            except Exception as e: raise RuntimeError(f'{key}.{s.n}: {e}') from e
        for i in range(s.c.sketches.count): s.c.sketches.item(i).isLightBulbOn=False
        try: g=tl.timelineGroups.add(a,tl.markerPosition-1); g.name=p['name']
        except Exception as e: s.warn.append(f'group {key}: {e}')
        return s.check(s.c)+(round(time.time()-t0,1),)
    def check(s,c):
        v=0;lo=[1e9]*3;hi=[-1e9]*3
        for b in c.bRepBodies:
            v+=b.physicalProperties.volume*1000; bb=b.preciseBoundingBox
            for i,k in enumerate('xyz'): lo[i]=min(lo[i],getattr(bb.minPoint,k)*10); hi[i]=max(hi[i],getattr(bb.maxPoint,k)*10)
        return c.bRepBodies.count,round(v,1),[round(x,2) for x in lo+hi]
    # ---- geometry helpers
    def plane(s,pl,off):
        base={'xy':s.c.xYConstructionPlane,'xz':s.c.xZConstructionPlane,'yz':s.c.yZConstructionPlane}[pl]
        if abs(off[0])<1e-9: return base
        k=(pl,off[1])
        if k in s.pl: return s.pl[k]
        n=base.geometry.normal; d=DIR[pl]; sg=n.x*d[0]+n.y*d[1]+n.z*d[2]
        i=s.c.constructionPlanes.createInput(); i.setByOffset(base,VS(off[1] if sg>0 else '-('+off[1]+')'))
        q=s.c.constructionPlanes.add(i); q.isLightBulbOn=False; q.name=f'{s.n} Ebene'; s.pl[k]=q; return q
    def sketch(s,st):
        pl,off=st['plane'],st['off']; sk=s.c.sketches.add(s.plane(pl,off)); sk.name=s.n+' Skizze'; o=off[0]
        T={'xy':lambda u,v:(u,v,o),'xz':lambda u,v:(u,-o,v),'yz':lambda u,v:(o,u,v)}[pl]
        P=lambda u,v:sk.modelToSketchSpace(pt(T(u,v)))
        z=P(0,0); u=P(10,0); hu=abs(u.x-z.x)>.5  # is u the horizontal direction of the sketch
        s.sk=sk; s.P=P; s.hu=hu; s.org=sk.originPoint; s.ok=abs(z.x)+abs(z.y)<1e-6
        sk.isComputeDeferred=True; s.draw(st['shape']); sk.isComputeDeferred=False
        inv={'xy':lambda p:(p.x*10,p.y*10),'xz':lambda p:(p.x*10,p.z*10),'yz':lambda p:(p.y*10,p.z*10)}[pl]
        col=C.ObjectCollection.create()
        for i in range(sk.profiles.count):
            pr=sk.profiles.item(i); q=inv(s.inside(pr,sk))
            if inn(st['shape'],q): col.add(pr)
        if not col.count: raise RuntimeError('no profile')
        n=sk.xDirection.crossProduct(sk.yDirection); d=DIR[pl]; return col,(n.x*d[0]+n.y*d[1]+n.z*d[2])>0
    def inside(s,pr,sk): return sk.sketchToModelSpace(pr.face.pointOnFace)
    def coord(s,p,uv,vals):
        """ties a point to the origin with a dimension or a constraint"""
        if not s.ok: return
        for hor,v in ((s.hu,vals[0]),(not s.hu,vals[1])):
            try:
                if abs(v[0])<1e-9 and not sym(v[1]):
                    g=s.sk.geometricConstraints
                    (g.addVerticalPoints if hor else g.addHorizontalPoints)(s.org,p)
                else:
                    t=C.Point3D.create(p.geometry.x/2,p.geometry.y/2,0); O=F.DimensionOrientations
                    d=s.sk.sketchDimensions.addDistanceDimension(s.org,p,O.HorizontalDimensionOrientation if hor else O.VerticalDimensionOrientation,t)
                    s.setx(d,v)
            except Exception as e: s.warn.append(f'{s.c.name}.{s.n} dim: {str(e)[:60]}')
    def setx(s,d,v):
        if sym(v[1]): d.parameter.expression=absx(v)
    def draw(s,q):
        k=q[0]; sk=s.sk; cu=sk.sketchCurves; P=s.P; N=lambda p:(p[0][0],p[1][0])
        if k in '+-': s.draw(q[1]); s.draw(q[2]); return
        if k=='circle':
            c=cu.sketchCircles.addByCenterRadius(P(*N(q[1])),q[2][0]/20); g=c.centerSketchPoint.geometry
            d=sk.sketchDimensions.addDiameterDimension(c,C.Point3D.create(g.x+c.radius,g.y+c.radius,0)); s.setx(d,q[2]); s.coord(c.centerSketchPoint,None,q[1])
        elif k=='rect':
            (cx,cy),w,h=N(q[1]),q[2][0],q[3][0]; co=[P(cx+a*w/2,cy+b*h/2) for a,b in((-1,-1),(1,-1),(1,1),(-1,1))]; L=[]
            for i in range(4):
                L.append(cu.sketchLines.addByTwoPoints(co[0] if i==0 else L[-1].endSketchPoint,L[0].startSketchPoint if i==3 else co[i+1]))
            g=sk.geometricConstraints
            for i,l in enumerate(L): (g.addHorizontal if (i%2==0)==s.hu else g.addVertical)(l)
            D=sk.sketchDimensions
            for l0,l1,sz,c in((L[3],L[1],q[2],q[1][0]),(L[0],L[2],q[3],q[1][1])):
                m=C.Point3D.create((l0.startSketchPoint.geometry.x+l1.endSketchPoint.geometry.x)/2,(l0.startSketchPoint.geometry.y+l1.endSketchPoint.geometry.y)/2,0)
                s.setx(D.addOffsetDimension(l0,l1,m),sz)
                e=[c[0]-sz[0]/2,f'({c[1]}) - ({sz[1]}) / 2']
                if not s.ok: continue
                try:
                    if abs(e[0])<1e-9 and not sym(e[1]): g.addCoincident(s.org,l0)
                    elif abs(e[0])<1e-9: g.addCoincident(s.org,l0)
                    else: s.setx(D.addOffsetDimension(l0,s.org,m),e)
                except Exception as x: s.warn.append(f'{s.c.name}.{s.n} rect: {str(x)[:60]}')
            if q[4]:
                f0=None
                for i in range(4):
                    a,b=L[i],L[(i+1)%4]; f=cu.sketchArcs.addFillet(a,a.endSketchPoint.geometry,b,b.startSketchPoint.geometry,q[4][0]/10)
                    if f0: g.addEqual(f0,f)
                    else: f0=f; m=f.centerSketchPoint.geometry; s.setx(D.addRadialDimension(f,C.Point3D.create(m.x+.01,m.y+.02,0)),q[4])
        elif k=='polygon':
            pts=q[1]; L=[]; A=cu.sketchLines
            for i in range(len(pts)):
                L.append(A.addByTwoPoints(P(*N(pts[0])) if i==0 else L[-1].endSketchPoint,L[0].startSketchPoint if i==len(pts)-1 else P(*N(pts[i+1]))))
            if any(sym(x[1]) for p in pts for x in p):
                for p,l in zip(pts,L): s.coord(l.startSketchPoint,None,p)
            else:
                for l in L: l.isFixed=True
        elif k=='slot':
            a,b=N(q[1]),N(q[2]); r=q[3][0]/2; n=math.hypot(b[0]-a[0],b[1]-a[1]); t=((b[0]-a[0])/n,(b[1]-a[1])/n); m=(-t[1]*r,t[0]*r)
            q1=[P(a[0]+m[0],a[1]+m[1]),P(a[0]-t[0]*r,a[1]-t[1]*r),P(a[0]-m[0],a[1]-m[1])]; q2=[P(b[0]+m[0],b[1]+m[1]),P(b[0]+t[0]*r,b[1]+t[1]*r),P(b[0]-m[0],b[1]-m[1])]
            X=cu.sketchArcs; A1=X.addByThreePoints(*q1); A2=X.addByThreePoints(*q2); ls=[]
            near=lambda A,p:min((A.startSketchPoint,A.endSketchPoint),key=lambda e:e.geometry.distanceTo(p))
            for i in(0,2): ls.append(cu.sketchLines.addByTwoPoints(near(A1,q1[i]),near(A2,q2[i])))
            g=sk.geometricConstraints
            for l in ls:
                for A in(A1,A2):
                    try: g.addTangent(l,A)
                    except Exception: pass
            s.setx(sk.sketchDimensions.addRadialDimension(A1,q1[1]),[q[3][0],'('+q[3][1]+') / 2']); s.coord(A1.centerSketchPoint,None,q[1]); s.coord(A2.centerSketchPoint,None,q[2])
    # ---- features
    def oper(s,cut): return OPS.CutFeatureOperation if cut else OPS.JoinFeatureOperation if s.c.bRepBodies.count else OPS.NewBodyFeatureOperation
    def ok_(s,f):
        f.name=s.n
        if f.healthState: s.warn.append(f'{s.n}: {f.errorOrWarningMessage[:60]}')
    def bodies(s): return [b for b in s.c.bRepBodies]
    def do_ext(s,st):
        col,pos=s.sketch(st); cut=st['op']=='cut'; E=s.c.features.extrudeFeatures; i=E.createInput(col,s.oper(cut)); D=F.ExtentDirections
        if st['h'] is None:  # through everything: a length well beyond the part, a real through-all fails in moved components
            _,_,q=s.check(s.c); a={'xy':2,'xz':1,'yz':0}[st['plane']]; o=st['off'][0]*(-1 if a==1 else 1)
            L=math.ceil((max(abs(q[a]-o),abs(q[a+3]-o))+5)/10)*10
        if st['h'] is None and st.get('both'): i.setSymmetricExtent(VS(f'{2*L} mm'),True)
        else:
            d=D.PositiveExtentDirection if (st['dir']>0)==pos else D.NegativeExtentDirection
            x=F.DistanceExtentDefinition.create(VS(f'{L} mm' if st['h'] is None else st['h'][1]))
            if st.get('taper'): i.setOneSideExtent(x,d,VS(f"{st['taper']} deg"))
            else: i.setOneSideExtent(x,d)
        if s.c.bRepBodies.count: i.participantBodies=s.bodies()
        s.ok_(E.add(i))
    def do_rev(s,st):
        col,_=s.sketch(st); R=s.c.features.revolveFeatures; i=R.createInput(col,s.c.zConstructionAxis,s.oper(st['op']=='revcut')); i.setAngleExtent(False,VS('360 deg'))
        if s.c.bRepBodies.count: i.participantBodies=s.bodies()
        s.ok_(R.add(i))
    def do_pipe(s,st):
        sk=s.c.sketches.add(s.c.xYConstructionPlane); sk.name=s.n+' Pfad'; Q=[[x[0] for x in p] for p in st['pts']]; cv=sk.sketchCurves
        M=lambda p:sk.modelToSketchSpace(pt(p)); segs=[]; cur=Q[0]; last=None
        for i in range(1,len(Q)):
            if i<len(Q)-1 and st['bend']:
                a,b,c=Q[i-1],Q[i],Q[i+1]; u=unit(a,b); w=unit(c,b); cs=sum(x*y for x,y in zip(u,w)); th=math.acos(max(-1,min(1,cs)))
                r=st['bend'][0]; t=r/math.tan(th/2); lim=.49*min(math.dist(a,b),math.dist(b,c))
                if t>lim: r*=lim/t; t=lim
                p1=[b[k]+u[k]*t for k in range(3)]; p2=[b[k]+w[k]*t for k in range(3)]; bi=[u[k]+w[k] for k in range(3)]; bl=math.hypot(*bi)
                dc=r/math.sin(th/2); pm=[b[k]+bi[k]/bl*(dc-r) for k in range(3)]
                ln=cv.sketchLines.addByTwoPoints(last or M(cur),M(p1)); segs.append(ln)
                ar=cv.sketchArcs.addByThreePoints(ln.endSketchPoint,M(pm),M(p2)); segs.append(ar)
                g=M(p2); last=min((ar.startSketchPoint,ar.endSketchPoint),key=lambda e:e.geometry.distanceTo(g)); cur=p2
            else: ln=cv.sketchLines.addByTwoPoints(last or M(cur),M(Q[i])); segs.append(ln); last=ln.endSketchPoint; cur=Q[i]
        for g in segs: g.isFixed=True
        cc=C.ObjectCollection.create(); [cc.add(g) for g in segs]
        path=s.c.features.createPath(cc if len(segs)>1 else segs[0],False)
        many=len(st['pts'])>2; op=OPS.NewBodyFeatureOperation if many else s.oper(st['cut'])
        i=s.c.features.pipeFeatures.createInput(path,op); i.sectionSize=VS(st['d'][1])
        if s.c.bRepBodies.count and op!=OPS.NewBodyFeatureOperation:
            try: i.participantBodies=s.bodies()
            except Exception as e: s.warn.append(f'pipe bodies: {e}')
        s.ok_(s.c.features.pipeFeatures.add(i))
    def do_edge(s,st):
        sel=st['sel']; col=C.ObjectCollection.create(); ed=[e for b in s.c.bRepBodies for e in b.edges]
        def smp(e):
            _,a,b=e.evaluator.getParameterExtents(); return [e.evaluator.getPointAtParameter(a+(b-a)*k/8)[1] for k in range(9)]
        if sel[0]=='v':
            q=2.65 if sel=='v+' else -2.65; ev=[e for e in ed if e.startVertex and all(abs(p.x-q)<1e-4 and abs(p.y-2.9)<1e-4 for p in (e.startVertex.geometry,e.endVertex.geometry))]; [col.add(e) for e in ev]
        elif sel.startswith('front'):
            z=0 if sel[-1]=='0' else .68
            for e in ed:
                if e.startVertex and all(abs(p.z-z)<1e-4 and abs(p.y+1.5)<1e-4 for p in (e.startVertex.geometry,e.endVertex.geometry)): col.add(e)
        else:
            top=max(p.z for e in ed for p in smp(e)); c=[e for e in ed if all(abs(p.z-top)<1e-5 for p in smp(e))]; col.add(max(c,key=lambda e:e.length))
        if st['op']=='fillet':
            f=s.c.features.filletFeatures; i=f.createInput(); i.addConstantRadiusEdgeSet(col,VS(st['r'][1]),True); f.add(i).name=s.n
        else:
            f=s.c.features.chamferFeatures; i=f.createInput2(); i.chamferEdgeSets.addEqualDistanceChamferEdgeSet(col,VS(st['r'][1]),True); f.add(i).name=s.n
def unit(a,b): d=math.dist(a,b); return [(x-y)/d for x,y in zip(a,b)]
def inn(q,p):
    k=q[0]
    if k=='+': return inn(q[1],p) or inn(q[2],p)
    if k=='-': return inn(q[1],p) and not inn(q[2],p)
    x,y=p
    if k=='circle': return math.hypot(x-q[1][0][0],y-q[1][1][0])<q[2][0]/2
    if k=='rect':
        dx,dy=abs(x-q[1][0][0]),abs(y-q[1][1][0]); w,h=q[2][0]/2,q[3][0]/2; r=q[4][0] if q[4] else 0
        return dx<w and dy<h and not(dx>w-r and dy>h-r and math.hypot(dx-w+r,dy-h+r)>r)
    if k=='slot':
        a,b=[(c[0][0],c[1][0]) for c in q[1:3]]; l=math.dist(a,b)**2; t=max(0,min(1,((x-a[0])*(b[0]-a[0])+(y-a[1])*(b[1]-a[1]))/l)); return math.dist(p,(a[0]+t*(b[0]-a[0]),a[1]+t*(b[1]-a[1])))<q[3][0]/2
    P=[(c[0][0],c[1][0]) for c in q[1]]; r=False
    for i in range(len(P)):
        (x1,y1),(x2,y2)=P[i-1],P[i]
        if (y1>y)!=(y2>y) and x<(x2-x1)*(y-y1)/(y2-y1)+x1: r=not r
    return r

import json,time,os
def lauf(P,g,limit=50,only=None):
    b=g['Bau'](P); ref=[v for v in json.load(open(P+'/ref.json'))['parts'].values()]; t0=time.time()
    have={o.component.attributes.itemByName('rack','key').value for o in b.root.occurrences if o.component.attributes.itemByName('rack','key')}
    for p in b.data['parts']:
        k=p['key']
        if k in have or (only and k not in only): continue
        if time.time()-t0>limit: print('REST'); break
        w=len(b.warn)
        try: n,v,bb,t=b.part(k)
        except Exception as e: print('FEHLER',k,str(e)[:200]); b.root.occurrences.item(b.root.occurrences.count-1).deleteMe(); continue
        c=[r for r in ref if r['name'].startswith(p['name'][:14]) or p['name'].startswith(r['name'][:14])] or ref
        r=min(c,key=lambda r:abs(r['vol']-v)+sum(abs(x-y) for x,y in zip(r['bb'],bb)))
        dv=abs(r['vol']-v)/r['vol']; db=max(abs(x-y) for x,y in zip(r['bb'],bb))
        print('ok ' if dv<.002 and db<.3 else 'ABW',k,'Koerper',n,v,r['vol'],bb if db>=.3 else '',r['bb'] if db>=.3 else '',t,'s',b.warn[w:])

GRP={'Haube (dreht)':'arm arm_links arm_rechts blech_ buerste_ dachbuerste leiste_ endwand_ klemmplatte welle distanz_ schaltschraube verschlussblock',
 'Messsensor':'gabel gabelplatte gabelkappe gabelstecker','Werkzeugplätze':'aufnahme aufnahme_9 tpu_ring schraube_m6 sensor_m8 madenschraube led5',
 'Beispielwerkzeuge':'nbt30','Antrieb':'motorhalter lagerplatte riemenkasten riemen_ nema17 achse_m5 zwischenrad ritzel',
 'Elektronik und Kabel':'kanal kanal_ platinen platinen_ platinendeckel platinenkasten platine_ stecker_','Blasluft (Option)':'blasduese_ winkel verteilerblock luftschlaeuche'}
def grp(k):
    for g,l in GRP.items():
        for x in l.split():
            if k==x or (x.endswith('_') and k.startswith(x)): return g
    return 'Gestell'
def mat(m):
    x=C.Vector3D.create(m[0][0],m[1][0],m[2][0]); y=C.Vector3D.create(m[0][1],m[1][1],m[2][1]); x.normalize(); z=x.crossProduct(y); z.normalize(); y=z.crossProduct(x); y.normalize()
    M=C.Matrix3D.create(); M.setWithCoordinateSystem(C.Point3D.create(m[0][3]/10,m[1][3]/10,m[2][3]/10),x,y,z); return M
def places(P,data):
    if 'places' in data['parts'][0]: return {p['key']:p['places'] for p in data['parts']}
    ref=json.load(open(P+'/ref.json')); names={}; out={}
    for p in data['parts']: names.setdefault(p['name'],p['key'])
    for k,m in ref['inst']:
        n,bb=k.split('|'); key=names.get(n)
        if n.startswith('Blasd'): key='blasduese_l' if round(m[0][3],1) in(-38.5,115.5) else 'blasduese_r'
        elif n.startswith('Gummi'): key='gummi_zu' if bb.startswith('-2.4') else 'gummi_offen'
        out.setdefault(key,[]).append(m)
    return out
def bauen(P,g,limit=50,only=None):
    b=g['Bau'](P); neu='soll' in b.data['parts'][0]; refs=[dict(name=p['name'],vol=p['soll'][0],bb=p['soll'][1]) for p in b.data['parts']] if neu else list(json.load(open(P+'/ref.json'))['parts'].values()); pl=places(P,b.data); t0=time.time(); r=b.root
    G={o.component.name:o for o in r.occurrences}
    for n in ['Gestell']+list(GRP):
        if n not in G: o=r.occurrences.addNewComponent(C.Matrix3D.create()); o.component.name=n; o.isGroundToParent=(n!='Haube (dreht)'); G[n]=o
    have={o.component.attributes.itemByName('rack','key').value for o in r.allOccurrences if o.component.attributes.itemByName('rack','key')}
    b.params(b.data['global'])
    base=[a for l in b.app.materialLibraries for a in l.appearances if a.name=='Kunststoff - matt (Blau)'][0]
    for p in b.data['parts']:
        k=p['key']
        if k in have or (only and k not in only): continue
        if time.time()-t0>limit: print('REST'); return
        ms=pl[k]; gc=G[grp(k)].component
        if k=='sensor_m8' and not neu: ms=sorted(ms,key=lambda m:min(abs(m[0][3]-(-269.5+77*i)) for i in range(8))>.01)
        w=len(b.warn); b.parent=gc; b.M=mat(ms[0]); n,v,bb,t=b.part(k)
        c=p['color']; a=b.des.appearances.itemByName('Rack '+c)
        if not a:
            a=b.des.appearances.addByCopy(base,'Rack '+c)
            for i in range(a.appearanceProperties.count):
                q=a.appearanceProperties.item(i)
                if q.objectType.endswith('ColorProperty') and not q.isReadOnly: q.value=C.Color.create(int(c[1:3],16),int(c[3:5],16),int(c[5:7],16),255); break
        for x in b.c.bRepBodies: x.appearance=a
        for j,m in enumerate(ms[1:],1):
            tg=G['Gestell'].component if k=='sensor_m8' and (j>8 if neu else min(abs(m[0][3]-(-269.5+77*i)) for i in range(8))>.01) else gc
            o=tg.occurrences.addExistingComponent(b.c,mat(m)); o.isGroundToParent=True
        x=min([q for q in refs if q['name'][:5]==p['name'][:5]] or refs,key=lambda q:abs(q['vol']-v)+sum(abs(x-y) for x,y in zip(q['bb'],bb)))
        dv=abs(x['vol']-v)/x['vol']; db=max(abs(x-y) for x,y in zip(x['bb'],bb)); e=[q for q in b.warn[w:] if 'OVER_CON' not in q]
        print('ok' if dv<.003 and db<.3 else 'ABW',k,n,v,x['vol'],round(db,2),len(ms),t,e)
    print('ALLE')
