# Filing jig for the three flats on the 12 mm hood shaft. Two printed parts: end piece (2x) and middle piece (1x)
def part(name,end):
    s=f'''partdown 3
part "{name}" {{
  material "PETG"
  color "#e07b39"
  made by print(walls: 6, infill: 60)
  // A jig for a file. z = 0 is the face of the 40x80 profile, the shaft lies on it (x direction), the file strokes along y on two hardened pins
  param shaft_d = 12 mm in 8..16 mm "Wellendurchmesser"
  param flat = 1 mm in 0.5..1.5 mm "Tiefe der Abflachung"
  param pin_d = 5 mm in 4..6 mm "Durchmesser der Passstifte"
  param window = 20.8 mm in 16..26 mm "Fenster, Feilenbreite plus 0,8"
  param press = 0.2 mm in 0..0.5 mm "Übermaß, mit dem das Stück die Welle andrückt"
  sketch base_plan on xy {{ base = rect(52 mm, 62 mm, corner: 3 mm) }}
  base = extrude(base_plan, 8 mm)
  sketch rail_plan on xy {{ rail = rect(window + 2 mm, 29 mm) }}
  rail = extrude(rail_plan, shaft_d - flat - 0.8 mm)
  sketch cheek_plan on xy {{ cheeks = rect(26 mm - window / 2, 26 mm, center: [-(26 mm + window / 2) / 2, 0]) + rect(26 mm - window / 2, 26 mm, center: [(26 mm + window / 2) / 2, 0]) }}
  cheeks = extrude(cheek_plan, 21 mm)
  // Way for the shaft: flat roof with two 45 degree faces, they press it down and keep it in the middle
  sketch way_plan on yz({'window / 2' if end else '27 mm'}) {{ way = polygon([[-(shaft_d / 2 + 0.2 mm), -1 mm], [shaft_d / 2 + 0.2 mm, -1 mm], [shaft_d / 2 + 0.2 mm, shaft_d * 0.70711 - 0.2 mm - press], [2 mm, shaft_d * 1.20711 - 2 mm - press], [-2 mm, shaft_d * 1.20711 - 2 mm - press], [-(shaft_d / 2 + 0.2 mm), shaft_d * 0.70711 - 0.2 mm - press]]) }}
  way = cut(way_plan, depth: {'27 mm + window / 2' if end else '54 mm'})
  // Pockets for the pins, 0.4 mm longer and 0.15 mm wider. Their floor sets the depth of the flat
  sketch pin_plan on xy(shaft_d - flat) {{ pins = rect(20.4 mm, pin_d + 0.15 mm, center: [0, shaft_d / 2 + 1.8 mm + pin_d / 2]) + rect(20.4 mm, pin_d + 0.15 mm, center: [0, -(shaft_d / 2 + 1.8 mm + pin_d / 2)]) }}
  pins = cut(pin_plan, depth: pin_d)
  // M6 into the two grooves of the profile, 40 mm apart
  sketch screw_plan on xy(9 mm) {{ screws = repeat(circle(d: 6.6 mm), at: [[-19 mm, -20 mm], [19 mm, -20 mm], [-19 mm, 20 mm], [19 mm, 20 mm]]) }}
  screws = cut(screw_plan, depth: 10 mm)
  // Marks for the middle of the flat
  sketch mark_plan on xz(-31.5 mm) {{ kerbe_v = polygon([[-1.2 mm, 8.5 mm], [1.2 mm, 8.5 mm], [0, 5.5 mm]]) }}
  kerbe_v = cut(mark_plan, depth: 1.5 mm)
  sketch mark_back_plan on xz(32 mm) {{ kerbe_h = polygon([[-1.2 mm, 8.5 mm], [1.2 mm, 8.5 mm], [0, 5.5 mm]]) }}
  kerbe_h = cut(mark_back_plan, depth: 1.5 mm)
}}
'''
    return s
open('src/feil_ende.txt','w').write(part('Feilhilfe Wellenende',True)); open('src/feil_mitte.txt','w').write(part('Feilhilfe Wellenmitte',False))
