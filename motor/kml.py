"""Exportação KML / KMZ (Google Earth) da prancha e da locação.

As coordenadas geográficas dos vértices são as MESMAS da tabela analítica da prancha
(calculadas pelo motor), para que KML, prancha e memorial coincidam.
KML usa WGS 84; SIRGAS 2000 é tratado como equivalente (diferença centimétrica).
"""
import io
import zipfile
from xml.sax.saxutils import escape

from pyproj import Transformer

from .calc import fa, dms, rumo, gms4

ESTILOS = """
  <Style id="perimetro"><LineStyle><color>ff2828c6</color><width>3</width></LineStyle><PolyStyle><color>332828c6</color></PolyStyle></Style>
  <Style id="vertice"><IconStyle><color>ff2828c6</color><scale>0.8</scale><Icon><href>http://maps.google.com/mapfiles/kml/shapes/placemark_circle.png</href></Icon></IconStyle><LabelStyle><scale>0.8</scale></LabelStyle></Style>
  <Style id="ponto"><IconStyle><color>ffbf3f1f</color><scale>0.5</scale><Icon><href>http://maps.google.com/mapfiles/kml/shapes/placemark_circle.png</href></Icon></IconStyle><LabelStyle><scale>0.6</scale></LabelStyle></Style>
  <Style id="locacao"><IconStyle><color>ff597aff</color><scale>0.7</scale><Icon><href>http://maps.google.com/mapfiles/kml/shapes/placemark_circle.png</href></Icon></IconStyle><LabelStyle><scale>0.7</scale></LabelStyle></Style>
  <Style id="projeto"><LineStyle><color>ff888888</color><width>1.5</width></LineStyle></Style>
"""


def _c(lon, lat):
    return f'{lon:.9f},{lat:.9f},0'


def _pm(nome, estilo, geom, desc=None, visivel=True):
    d = f'<description><![CDATA[{desc}]]></description>' if desc else ''
    return (f'<Placemark><name>{escape(str(nome))}</name><visibility>{1 if visivel else 0}</visibility>{d}'
            f'<styleUrl>#{estilo}</styleUrl>{geom}</Placemark>')


def _ponto(lon, lat):
    return f'<Point><altitudeMode>clampToGround</altitudeMode><coordinates>{_c(lon, lat)}</coordinates></Point>'


def _anel(lonlat):
    cs = ' '.join(_c(*p) for p in list(lonlat) + [lonlat[0]])
    return (f'<Polygon><tessellate>1</tessellate><altitudeMode>clampToGround</altitudeMode><outerBoundaryIs><LinearRing>'
            f'<coordinates>{cs}</coordinates></LinearRing></outerBoundaryIs></Polygon>')


def _linha(lonlat, fechada=False):
    pts = list(lonlat) + ([lonlat[0]] if fechada else [])
    return f'<LineString><tessellate>1</tessellate><coordinates>{" ".join(_c(*p) for p in pts)}</coordinates></LineString>'


def _pasta(nome, itens, aberta=False, visivel=True):
    return (f'<Folder><name>{escape(nome)}</name><open>{1 if aberta else 0}</open><visibility>{1 if visivel else 0}</visibility>'
            + ''.join(itens) + '</Folder>')


def _doc(nome, descricao, pastas):
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<kml xmlns="http://www.opengis.net/kml/2.2"><Document>'
            f'<name>{escape(nome)}</name><open>1</open><description><![CDATA[{descricao}]]></description>'
            + ESTILOS + ''.join(pastas) + '</Document></kml>\n')


def _geo(epsg):
    return Transformer.from_crs(int(epsg), 4674, always_xy=True)


def prancha(per, epsg, pontos_campo=(), titulo='Prancha', rodape=''):
    """per: dicionário do perímetro do motor (lados com v, E, N, lat, lon, az, dist, conf)."""
    lados = per['lados']
    fuso = int(epsg) - 31960 if 31960 < int(epsg) < 32000 else int(epsg) - 31954
    verts = []
    for ld in lados:
        desc = (f"<b>{ld['v']}</b><br>N {fa(ld['N'], 3)} m · E {fa(ld['E'], 3)} m"
                + (f" · Alt. {fa(ld['Z'], 3)} m" if ld.get('Z') is not None else '')
                + f"<br>{gms4(ld['lat'], 'N', 'S')} / {gms4(ld['lon'], 'L', 'O')}"
                + f"<br>{ld['v']} → {ld['to']}: Az {dms(ld['az'])} · Rumo {rumo(ld['az'])} · {fa(ld['dist'])} m"
                + (f"<br>Confrontante: {escape(str(ld.get('conf') or ''))}" if ld.get('conf') else ''))
        verts.append(_pm(ld['v'], 'vertice', _ponto(ld['lon'], ld['lat']), desc))
    anel = [(ld['lon'], ld['lat']) for ld in lados]
    poli = _pm('Perímetro', 'perimetro', _anel(anel),
               f"Área {fa(per['area'])} m² · Perímetro {fa(per['perimetro'])} m<br>SIRGAS 2000 / UTM {fuso}S (EPSG:{epsg})")
    pastas = [_pasta('Perímetro', [poli], True), _pasta('Vértices', verts, False)]
    if pontos_campo:
        tr = _geo(epsg)
        itens = []
        for p in pontos_campo:
            lon, lat = tr.transform(p['E'], p['N'])
            z = f" · Alt. {fa(p['Z'], 3)} m" if p.get('Z') is not None else ''
            itens.append(_pm(p['n'], 'ponto', _ponto(lon, lat),
                             f"N {fa(p['N'], 3)} · E {fa(p['E'], 3)}{z}<br>{escape(str(p.get('cod') or ''))}", visivel=False))
        pastas.append(_pasta(f'Pontos levantados ({len(itens)})', itens, False, False))
    desc = (f"{escape(titulo)}<br>Área {fa(per['area'])} m² · Perímetro {fa(per['perimetro'])} m<br>"
            f"Coordenadas: SIRGAS 2000 (equivalente ao WGS 84 do Google Earth). Altitudes não aplicadas ao relevo do Google Earth.<br>{escape(rodape)}")
    return _doc(titulo, desc, pastas)


def locacao(pts, epsg, perimetro=None, linhas_projeto=(), titulo='Locação de obra', rodape=''):
    """pts: pontos de locação (id, tipo, E, N, desc). perimetro: [(E, N)]. linhas_projeto: [([(E, N)], fechada)]."""
    tr = _geo(epsg)
    geo = lambda e, n: tr.transform(e, n)
    grupos = {}
    for p in pts:
        lon, lat = geo(p['E'], p['N'])
        grupos.setdefault(p.get('tipo', 'ponto'), []).append(
            _pm(p['id'], 'locacao', _ponto(lon, lat), f"N {fa(p['N'], 3)} · E {fa(p['E'], 3)}<br>{escape(str(p.get('desc') or ''))}"))
    pastas = [_pasta(f'{t.capitalize()} ({len(v)})', v, False) for t, v in grupos.items()]
    if linhas_projeto:
        pastas.append(_pasta('Projeto encaixado', [_pm('projeto', 'projeto', _linha([geo(*q) for q in g], f)) for g, f in linhas_projeto if len(g) >= 2]))
    if perimetro and len(perimetro) >= 3:
        pastas.insert(0, _pasta('Terreno levantado', [_pm('Perímetro', 'perimetro', _anel([geo(*q) for q in perimetro]))], True))
    desc = f"{escape(titulo)}<br>{len(pts)} pontos de locação · SIRGAS 2000 (equivalente ao WGS 84).<br>{escape(rodape)}"
    return _doc(titulo, desc, pastas)


def salvar(base, texto):
    """grava base.kml e base.kmz (KMZ = doc.kml compactado)"""
    open(base + '.kml', 'w', encoding='utf-8').write(texto)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
        z.writestr('doc.kml', texto.encode('utf-8'))
    open(base + '.kmz', 'wb').write(buf.getvalue())
