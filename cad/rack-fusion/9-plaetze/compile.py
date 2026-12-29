"""Translates the partdown sources of the rack into plain build steps (JSON) for bau.py in Fusion."""
import re, sys, json, math, os
TOK=re.compile(r'\s*(?:(\d+\.\.)|(\d+(?:\.\d+)?(?:e-?\d+)?)(?:\s*(mm|deg)\b)?|([A-Za-z_][A-Za-z_0-9]*)|"([^"]*)"|(\.\.|.))',re.S)
class V:
    def __init__(s,n,e,u=''): s.n=n; s.e=e; s.u=u
    def __repr__(s): return f'V({s.n:g},{s.e})'
def par(v): return v.e if re.fullmatch(r'[\w.]+( mm| deg)?',v.e) else f'({v.e})'
def lit(n): return V(n,f'{n:g}' if abs(n-round(n,6))<1e-12 else repr(n))
def op(a,b,o):
    n={'+':a.n+b.n,'-':a.n-b.n,'*':a.n*b.n,'/':a.n/b.n if o=='/' else 0}[o]
    if o in '+-':
        u=a.u or b.u
        if u and not a.u and a.n==0: return b if o=='+' else neg(b)
        if u and not b.u and b.n==0: return a
    elif o=='*': u=a.u or b.u
    else: u='' if a.u==b.u else a.u
    if a.n==0 and a.e.startswith('0') and o=='+': return b
    return V(n,f'{par(a)} {o} {par(b)}',u)
def neg(v):
    if v.e.startswith('-(') and v.e.endswith(')') and v.e.count('(')==1: return V(-v.n,v.e[2:-1],v.u)
    return V(-v.n,f'-{par(v)}',v.u) if v.n!=0 else v
class S:  # shape
    def __init__(s,k,**a): s.k=k; s.a=a
def tmap(s,f):
    """moves every point of a shape through f"""
    if s.k in '+-': return S(s.k,l=tmap(s.a['l'],f),r=tmap(s.a['r'],f))
    a=dict(s.a)
    if s.k=='circle': a['c']=f(a['c'])
    elif s.k=='slot': a['p']=f(a['p']); a['q']=f(a['q'])
    elif s.k=='polygon': a['pts']=[f(p) for p in a['pts']]
    elif s.k=='rect':
        t=f([V(1,'1'),V(0,'0')]); o=f([V(0,'0'),V(0,'0')])
        c=f(a['c']); a['c']=c
        if abs(t[0].n-o[0].n)<1e-9: a['w'],a['h']=a['h'],a['w']
    return S(s.k,**a)
class P:
    def __init__(s,src,pre,over):
        s.pre=pre; s.over=over; s.env={}; s.params=[]; s.steps=[]; s.sk={}; s.frames={}; s.feat={}
        body=src[src.index('{',re.search(r'^part ',src,re.M).start())+1:src.rstrip().rindex('}')]
        body='\n'.join(re.sub(r'//.*','',l) for l in body.split('\n'))
        for st in s.split(body): s.stmt(st)
    def split(s,t):
        d=0;out=[];cur=''
        for ch in t:
            if ch in '([{': d+=1
            if ch in ')]}': d-=1
            if ch=='\n' and d==0:
                if cur.strip(): out.append(cur.strip())
                cur=''
            else: cur+=ch
        if cur.strip(): out.append(cur.strip())
        return out
    def ev(s,t):
        s.t=[];
        i=0;t=t.strip()
        while i<len(t):
            m=TOK.match(t,i); i=m.end()
            if m[1]: raise Exception('range')
            if m[2]: s.t.append(('n',m[2],m[3]))
            elif m[4]: s.t.append(('i',m[4]))
            elif m[5] is not None: s.t.append(('s',m[5]))
            elif m[6] and m[6].strip(): s.t.append(('p',m[6]))
        s.i=0; r=s.add(); assert s.i==len(s.t),(t,s.t[s.i:]); return r
    def pk(s): return s.t[s.i] if s.i<len(s.t) else ('e','')
    def isp(s,c): return s.pk()[0]=='p' and s.pk()[1] in c
    def eat(s,c): assert s.isp(c),(c,s.t[s.i-3:s.i+3]); s.i+=1
    def add(s):
        a=s.mul()
        while s.isp('+-'):
            o=s.pk()[1]; s.i+=1; b=s.mul()
            a=S(o,l=a,r=b) if isinstance(a,S) else (('faces',a,b) if not isinstance(a,V) else op(a,b,o))
        return a
    def mul(s):
        a=s.un()
        while s.isp('*/'):
            o=s.pk()[1]; s.i+=1; a=op(a,s.un(),o)
        return a
    def un(s):
        if s.isp('-'): s.i+=1; return neg(s.un())
        a=s.atom()
        while s.isp('.'):
            s.i+=1; n=s.pk()[1]; s.i+=1
            if s.isp('('): args,kw=s.args(); a=('face',a,n,args)
            else: a=('face',a,n)
        return a
    def args(s):
        s.eat('('); A=[];K={}
        while not s.isp(')'):
            if s.pk()[0]=='i' and s.i+1<len(s.t) and s.t[s.i+1]==('p',':'):
                k=s.pk()[1]; s.i+=2; K[k]=s.add()
            else: A.append(s.add())
            if s.isp(','): s.i+=1
        s.eat(')'); return A,K
    def atom(s):
        t=s.pk(); s.i+=1
        if t[0]=='n':
            x=float(t[1]); tx=f'{x:.6f}'.rstrip('0').rstrip('.')
            return V(x,tx+(' '+t[2] if t[2] else ''),t[2] or '')
        if t[0]=='s': return t[1]
        if t[1]=='(' : a=s.add(); s.eat(')'); return a
        if t[1]=='[':
            r=[]
            while not s.isp(']'):
                r.append(s.add())
                if s.isp(','): s.i+=1
            s.eat(']'); return r
        n=t[1]
        if s.isp('('):
            if n=='formula':
                s.eat('('); assert s.pk()[1]=='is'; s.i+=2; r=s.add(); s.eat(')'); return ('formula',r)
            a,k=s.args(); return s.call(n,a,k)
        if n in s.env: return s.env[n]
        if n in ('x','y','z','true','xy','xz','yz'): return n
        if n in s.feat: return ('feat',n)
        raise Exception('name '+n)
    def call(s,n,a,k):
        z=V(0,'0 mm','mm'); mm=lambda v:v if v.u or v.n else z
        pt=lambda p:[mm(q) for q in p]
        if n in('xy','xz','yz'): return (n,a[0])
        if n in ('floor','ceil'): return V(getattr(math,n)(round(a[0].n,9)),f'{n}({a[0].e})')
        if n=='tan': return V(math.tan(math.radians(a[0].n)),f'tan({a[0].e})')
        if n=='rect': return S('rect',w=a[0],h=a[1],c=pt(k.get('center',[z,z])),r=k.get('corner'))
        if n=='circle': return S('circle',d=k['d'] if 'd' in k else op(V(2,'2'),k['r'],'*'),c=pt(k.get('center',[z,z])))
        if n=='polygon': return S('polygon',pts=[pt(p) for p in a[0]])
        if n=='slot': return S('slot',p=pt(k['from']),q=pt(k['to']),w=k['width'])
        if n=='mirror': return tmap(a[0],{'y':lambda p:[neg(p[0]),p[1]],'x':lambda p:[p[0],neg(p[1])]}[k['across']])
        if n=='move': return tmap(a[0],lambda p:[op(p[0],mm(k['by'][0]),'+'),op(p[1],mm(k['by'][1]),'+')])
        if n=='turn':
            g=round(a[1].n)%360
            return tmap(a[0],{90:lambda p:[neg(p[1]),p[0]],180:lambda p:[neg(p[0]),neg(p[1])],270:lambda p:[p[1],neg(p[0])]}[g])
        if n=='repeat':
            r=None
            for p in k['at']:
                c=tmap(a[0],lambda q,p=p:[op(q[0],mm(p[0]),'+'),op(q[1],mm(p[1]),'+')]); r=c if r is None else S('+',l=r,r=c)
            return r
        if n=='row':
            c=round(k['count'].n); f,t=k['from'],k['to']
            return [[op(x,op(op(y,x,'-'),V(i/(c-1),f'({i} / {c-1})'),'*'),'+') if i and abs(y.n-x.n)>1e-9 else x for x,y in zip(f,t)] for i in range(c)]
        if n in s.env and s.env[n][0]=='formula': return s.env[n][1]
        return ('call',n,a,k)
    # ---- statements
    def ser(s,sh):
        v=lambda q:[q.n,q.e]
        if sh.k in '+-': return [sh.k,s.ser(sh.a['l']),s.ser(sh.a['r'])]
        a=sh.a
        if sh.k=='circle': return ['circle',[v(x) for x in a['c']],v(a['d'])]
        if sh.k=='rect': return ['rect',[v(x) for x in a['c']],v(a['w']),v(a['h']),v(a['r']) if a['r'] else None]
        if sh.k=='polygon': return ['polygon',[[v(x) for x in p] for p in a['pts']]]
        if sh.k=='slot': return ['slot',[v(x) for x in a['p']],[v(x) for x in a['q']],v(a['w'])]
    def stmt(s,t):
        w=t.split(None,1)[0]
        if w in('material','color','made','or','bought'):
            if w=='color': s.color=re.search('"(.*?)"',t)[1]
            if w=='material': s.material=re.search('"(.*?)"',t)[1]
            return
        if w=='param':
            m=re.match(r'param (\w+)(?:: *\w+)? = (.*?)(?: in .*?)?(?: "([^"]*)")?$',t); nm,lab=m[1],m[3] or ''
            v=s.over[nm] if nm in s.over else s.ev(m[2]); q=s.pre+nm
            s.params.append([q,v.e,v.u,lab]); s.env[nm]=V(v.n,q,v.u); return
        if w=='let':
            m=re.match(r'let (\w+) = (.*)$',t,re.S); s.env[m[1]]=s.ev(m[2]); return
        if w=='frame': s.frames[re.match(r'frame (\w+)',t)[1]]=t; return
        if w=='sketch':
            m=re.match(r'sketch (\w+) on (.*?) *\{(.*)\}$',t,re.S); pl=s.ev(m[2]); loc={}; used=set(); sv=dict(s.env)
            parts=[re.match(r'(\w+) = (.*)$',q,re.S) for q in s.split(m[3])]
            for q in parts:
                r=s.ev(q[2]); s.env[q[1]]=r; loc[q[1]]=r
                used|={x for x in loc if re.search(r'\b'+x+r'\b',q[2])}
            s.env=sv; tot=None
            for x,r in loc.items():
                if x not in used: tot=r if tot is None else S('+',l=tot,r=r)
            s.sk[m[1]]=(pl,tot); return
        m=re.match(r'(\w+) = (.*)$',t,re.S); nm=m[1]
        r=s.ev(m[2]) if not re.match(r'\w+ = (extrude|cut|revolve)\((\w+)',t) else s.evf(m[2])
        s.feat[nm]=r; s.feature(nm,r)
    def evf(s,t):
        m=re.match(r'(\w+)\((\w+)(?:, *|(?=\)))(.*)\)$',t,re.S)
        if not m or m[2] not in s.sk: return s.ev(t)
        r=s.ev(f'{m[1]}({m[3]})'); return ('call',m[1],[m[2]]+r[2],r[3])
    def plane(s,pl):
        if isinstance(pl,str): return pl,V(0,'0 mm','mm')
        if pl[0] in('xy','xz','yz'): return pl
        return s.face(pl)
    def face(s,f):
        """faces used in the sources: name -> plane, offset, outward sign in that plane's direction"""
        key=s.name+':'+s.fstr(f); return FACES[key](s)
    def fstr(s,f): return f[1]+'' if f[0]=='feat' else s.fstr(f[1])+'.'+f[2]
    def feature(s,nm,r):
        _,n,a,k=r; v=lambda q:[q.n,q.e]
        if n in('extrude','cut') and a and isinstance(a[0],str):
            pl,sh=s.sk[a[0]]; onface=not(isinstance(pl,str) or pl[0] in('xy','xz','yz')); fl=None
            p=s.plane(pl); sg=1
            if onface: sg=p[2]; fl=p[3] if len(p)>3 else None
            if fl: sh=tmap(sh,fl)
            st={'op':'extrude' if n=='extrude' else 'cut','name':nm,'plane':p[0],'off':v(p[1]),'shape':s.ser(sh)}
            if 'axis' in k: st['op']='revolve' if n=='extrude' else 'revcut'; s.steps.append(st); return
            if n=='extrude':
                st['h']=v(a[1]); st['dir']=sg*(-1 if k.get('down')=='true' else 1)
            else:
                st['h']=v(k['depth']) if 'depth' in k else None; st['dir']=-sg; st['both']=not onface and st['h'] is None
            s.steps.append(st); return
        if n=='revolve':
            pl,sh=s.sk[a[0]]; p=s.plane(pl); s.steps.append({'op':'revolve','name':nm,'plane':p[0],'off':v(p[1]),'shape':s.ser(sh)}); return
        if n in('tube','cut'):
            z=V(0,'0 mm','mm'); al=[[q if q.u or q.n else z for q in p] for p in k['along']]; pts=[[v(q) for q in p] for p in al]
            df=[i for i in range(3) if len(al)==2 and abs(al[0][i].n-al[1][i].n)>1e-9]
            if len(al)==2 and len(df)==1:  # parallel to an axis: circle and extrusion
                i=df[0]; a0,a1=al[0][i],al[1][i]; d=1 if a1.n>a0.n else -1
                pl='yz xz xy'.split()[i]; uv=[al[0][j] for j in range(3) if j!=i]; off=neg(a0) if i==1 else a0
                h=op(a1,a0,'-') if d>0 else op(a0,a1,'-')
                if i==1: d=-d
                st={'op':'cut' if n=='cut' else 'extrude','name':nm,'plane':pl,'off':v(off),'shape':s.ser(S('circle',c=uv,d=k['d'])),'h':v(h),'dir':d,'both':False}
                q=s.steps[-1] if s.steps else {}
                if q.get('op')==st['op'] and q.get('plane')==pl and abs(q['off'][0]-off.n)<1e-9 and q.get('h') and abs(q['h'][0]-h.n)<1e-9 and q['dir']==d and q.get('drill') and n=='cut':
                    q['shape']=['+',q['shape'],st['shape']]; return
                st['drill']=1; s.steps.append(st); return
            s.steps.append({'op':'pipe','name':nm,'cut':n=='cut','pts':pts,'d':v(k['d']),'bend':v(k['bend']) if 'bend' in k else None}); return
        if n=='hole':
            p=s.face(a[0]); at=k['at']; at=at if isinstance(at[0],list) else [at]
            ax={'xy':(0,1),'xz':(0,2),'yz':(1,2)}[p[0]]; pts=[]
            for q in at:
                q=[x if x.u else V(0,'0 mm','mm') for x in q]
                if len(q)==3: q=[q[ax[0]],q[ax[1]]]
                elif len(p)>3 and p[3]: q=p[3](q)
                pts.append(q)
            sh=None
            for q in pts: c=S('circle',d=k['d'],c=q); sh=c if sh is None else S('+',l=sh,r=c)
            s.steps.append({'op':'cut','name':nm,'plane':p[0],'off':v(p[1]),'shape':s.ser(sh),'h':v(k['depth']) if 'depth' in k else None,'dir':-p[2],'both':False})
            if 'countersink_d' in k:
                sh=None
                for q in pts: c=S('circle',d=k['countersink_d'],c=q); sh=c if sh is None else S('+',l=sh,r=c)
                h=op(op(k['countersink_d'],k['d'],'-'),V(2,'2'),'/')
                s.steps.append({'op':'cut','name':nm+'_senkung','plane':p[0],'off':v(p[1]),'shape':s.ser(sh),'h':v(h),'dir':-p[2],'both':False,'taper':-45})
            return
        if n in('fillet','chamfer'):
            s.steps.append({'op':n,'name':nm,'sel':EDGES[s.name+':'+nm],'r':v(a[1])}); return
        raise Exception(n)
mm0=V(0,'0 mm','mm')
nx=lambda p:[neg(p[0]),p[1]]; ny=lambda p:[p[0],neg(p[1])]
L=lambda x:V(x,f'{x:g} mm','mm')
FACES={
 'aufnahme:root.top':lambda s:('xy',s.env['root_t'],1,None),
 'endkappe:cap.bottom':lambda s:('xy',mm0,-1,ny),
 'schraube_m6:sleeve.top':lambda s:('xy',L(8.1),1,None),
 'schraube_m6:washer.top':lambda s:('xy',L(9.7),1,None),
 'schraube_m6:head.top':lambda s:('xy',L(13),1,None),
 'halter_offen:plate.back':lambda s:('xz',neg(L(5)),-1,nx),
 'halter_zu:tongue.front':lambda s:('xz',L(25),1,None),
 'klemmplatte:plate.bottom':lambda s:('xy',neg(L(10)),-1,ny),
 'lagerplatte:base.back':lambda s:('xz',neg(L(25)),-1,nx),
 'motorhalter:base.back':lambda s:('xz',neg(L(25)),-1,nx),
 'riemenkasten:shell.right':lambda s:('yz',L(10.4),1,None),
 'verteilerblock:block.top':lambda s:('xy',L(27),1,None),
 'verteilerblock:block.back':lambda s:('xz',neg(L(46.2)),-1,nx),
 'profil:bar.side.near':None,
}
for f in 'fuss_a fuss_b fuss_links fuss_rechts'.split():
    FACES[f+':back.back']=lambda s:('xz',neg(L(12)),-1,nx)
    FACES[f+':base.bottom']=lambda s:('xy',mm0,-1,ny)
EDGES={'aufnahme:arm_root_r':'v+','aufnahme:arm_root_l':'v-','aufnahme:tips_low':'front0','aufnahme:tips_high':'front1','led5:dome':'top','schraube_m6:soft':'top'}
def msh(q):
    n=lambda p:[[-p[0][0],'-('+p[0][1]+')'],p[1]]
    if q[0] in '+-': return [q[0],msh(q[1]),msh(q[2])]
    if q[0]=='polygon': return [q[0],[n(p) for p in q[1]]]
    if q[0]=='slot': return [q[0],n(q[1]),n(q[2]),q[3]]
    return [q[0],n(q[1])]+q[2:]
def build(name,srcdir,pre,over={},mirror=False,title=None):
    src=open(os.path.join(srcdir,name+'.txt')).read()
    src=re.sub(r'^\s*(marks|foot_marks) = .*$','',src,flags=re.M)
    P.name=name; p=P(src,pre,over)
    t=title or re.search(r'^part "([^"]+)"',src,re.M)[1]
    if mirror:
        for st in p.steps:
            if st['op'] in('fillet','chamfer'): st['sel']={'v+':'v-','v-':'v+'}.get(st['sel'],st['sel'])
            elif st['op']=='pipe':
                for q in st['pts']: q[0]=[-q[0][0],'-('+q[0][1]+')']
            elif st['plane']!='yz': st['shape']=msh(st['shape'])
            else:
                st['off']=[-st['off'][0],'-('+st['off'][1]+')']; st['dir']*=-1
    return {'name':t,'key':name,'params':p.params,'steps':p.steps,'color':getattr(p,'color',None),'material':getattr(p,'material',None)}
