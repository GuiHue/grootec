"""Runs inside Fusion: rebuilds single parts of the open 9 pocket rack, also their copies in the exploded view.
g={}; exec(source,g); g['tausch'](['welle'],get)   # get(path) returns a text file from cad/rack-fusion"""
import adsk.core, adsk.fusion, io, json, time
def tausch(KK,get,limit=170):
    t=time.time(); a=adsk.core.Application.get(); d=a.activeDocument
    assert d.name.startswith('Werkzeugrack_BT30_9') and d.dataFile.versionNumber>=8,d.name
    J=get('9-plaetze/rack.json'); E=json.loads(get('9-plaetze/explosion.json')); D={p['key']:p for p in json.loads(J)['parts']}
    r=adsk.fusion.Design.cast(a.activeProduct).rootComponent
    key=lambda o:(lambda x:x.value if x else None)(o.component.attributes.itemByName('rack','key'))
    for o in [o for o in r.allOccurrences if key(o) in KK]:
        if o.isValid: (o.nativeObject or o).deleteMe()
    g={'__name__':'bau','open':lambda *x,**k: io.StringIO(J)}; exec(get('bau.py'),g); g['bauen']('x',g,limit,KK)
    ex=[o for o in r.occurrences if o.component.name.startswith('Explosionsansicht')][0].component
    for k in KK:
        c=[o for o in r.allOccurrences if key(o)==k][0].component
        for m,off in zip(D[k]['places'],E[k]):
            q=[[*w] for w in m]
            for i in range(3): q[i][3]+=off[i]
            ex.occurrences.addExistingComponent(c,g['mat'](q)).isGroundToParent=True
    print([(k,sum(key(o)==k for o in r.allOccurrences)) for k in KK],round(time.time()-t))
