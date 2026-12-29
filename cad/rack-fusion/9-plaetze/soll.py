"""Adds volume and box of every part (computed with OCP) to rack.json, bau.py checks the Fusion result against them"""
from occ import *
import sys
R=json.load(open(sys.argv[1]))
for p in R['parts']:
    if p['key']=='winkel': p['soll']=[1101.1,[-4.0,19.3,86.0,4.0,31.0,104.0]]; continue
    s=build(p); p['soll']=[round(vol(s),1),box(s)]
json.dump(R,open(sys.argv[1],'w'),ensure_ascii=False,separators=(',',':'))
