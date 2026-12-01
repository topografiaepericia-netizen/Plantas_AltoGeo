"""Cálculos e conferências do perímetro – Gerador de Plantas ALTO GEO.

Tudo a partir das coordenadas fornecidas, sem arredondar nada (o arredondamento só acontece na formatação).
"""
import math

import numpy as np
from pyproj import Proj, Transformer
from shapely.geometry import Polygon


# ---------------------------------------------------------------- formatação (padrão brasileiro)
def fa(v, d=2):
    """número com vírgula decimal e ponto de milhar"""
    return f'{v:,.{d}f}'.replace(',', 'X').replace('.', ',').replace('X', '.')


def dms(a, casas=0):
    """ângulo decimal -> 123°45'06\" (segundos inteiros por padrão)"""
    f = 10 ** casas
    s = round(a * 3600 * f)
    d, r = divmod(s, 3600 * f)
    mi, se = divmod(r, 60 * f)
    se = se / f
    ss = f'{se:0{3 + casas if casas else 2}.{casas}f}'.replace('.', ',') if casas else f'{int(se):02d}'
    return f"{int(d)}°{int(mi):02d}'{ss}\""


def rumo(az):
    az %= 360
    if az <= 90:
        return f'{dms(az)} NE'
    if az <= 180:
        return f'{dms(180 - az)} SE'
    if az <= 270:
        return f'{dms(az - 180)} SO'
    return f'{dms(360 - az)} NO'


def gms4(v, pos, neg):
    """coordenada geodésica com 4 casas nos segundos: 27°09'41,5919\" S"""
    h = pos if v >= 0 else neg
    v = abs(v)
    s4 = round(v * 3600 * 10000)
    d, r = divmod(s4, 3600 * 10000)
    m, s = divmod(r, 60 * 10000)
    return f"{d}°{m:02d}'{s // 10000:02d},{s % 10000:04d}\" {h}"


def cardeal(az_normal):
    return ['NORTE', 'LESTE', 'SUL', 'OESTE'][int(((az_normal + 45) % 360) // 90)]


# ---------------------------------------------------------------- perímetro
def azimute(p, q):
    return math.degrees(math.atan2(q[0] - p[0], q[1] - p[1])) % 360


def gauss(xy):
    """área de Gauss (coordenadas reduzidas ao 1º vértice para não perder precisão)"""
    s = 0.0
    n = len(xy)
    ox, oy = xy[0]
    for i in range(n):
        x1, y1 = xy[i][0] - ox, xy[i][1] - oy
        x2, y2 = xy[(i + 1) % n][0] - ox, xy[(i + 1) % n][1] - oy
        s += x1 * y2 - x2 * y1
    return s / 2.0          # >0 anti-horário


def perimetro(vertices, epsg):
    """vertices: lista de dict {v, E, N, Z?, conf}. Sentido horário obrigatório (confere e avisa).
    Devolve dict com lados, área, perímetro, ângulos, geodésicas, fator K e as conferências."""
    xy = [(v['E'], v['N']) for v in vertices]
    n = len(xy)
    avisos, erros = [], []
    a_signed = gauss(xy)
    if a_signed > 0:
        erros.append('Perímetro no sentido anti-horário: a descrição exige sentido horário.')
    area = abs(a_signed)
    pol = Polygon(xy)
    if not pol.is_valid:
        erros.append('Polígono do perímetro inválido (lados se cruzam).')
    if abs(pol.area - area) > 1e-4:
        erros.append('Área de Gauss diferente da área geométrica.')
    tg = Transformer.from_crs(f'EPSG:{epsg}', 'EPSG:4674', always_xy=True)
    pj = Proj(f'EPSG:{epsg}')
    lados = []
    for i, v in enumerate(vertices):
        w = vertices[(i + 1) % n]
        u = vertices[i - 1]
        az = azimute(xy[i], xy[(i + 1) % n])
        az_in = azimute(xy[i], xy[i - 1])
        ang = (az_in - az) % 360            # ângulo interno (sentido horário)
        lon, lat = tg.transform(v['E'], v['N'])
        f = pj.get_factors(lon, lat)
        lados.append(dict(v=v['v'], to=w['v'], E=v['E'], N=v['N'], Z=v.get('Z'), lat=lat, lon=lon,
                          az=az, dist=math.dist(xy[i], xy[(i + 1) % n]), ang=ang,
                          k=f.meridional_scale, conf=v.get('conf', ''), conf_doc=v.get('conf_doc', ''),
                          normal_az=(az - 90) % 360))
        if lados[-1]['dist'] < 0.01:
            erros.append(f"Lado {v['v']}–{w['v']} com {lados[-1]['dist']:.4f} m (vértice duplicado).")
    per = sum(l['dist'] for l in lados)
    soma = sum(l['ang'] for l in lados)
    if abs(soma - (n - 2) * 180) > 1e-6:
        erros.append(f'Soma dos ângulos internos {soma:.6f}° ≠ {(n - 2) * 180}°.')
    # fechamento: recompõe o polígono por azimute e distância
    x, y = xy[0]
    for l in lados:
        x += l['dist'] * math.sin(math.radians(l['az']))
        y += l['dist'] * math.cos(math.radians(l['az']))
    fech = math.dist((x, y), xy[0])
    if fech > 1e-6:
        erros.append(f'Fechamento linear {fech:.6f} m.')
    # conversão de ida e volta UTM <-> geodésica
    tb = Transformer.from_crs('EPSG:4674', f'EPSG:{epsg}', always_xy=True)
    for l in lados:
        e2, n2 = tb.transform(l['lon'], l['lat'])
        if math.dist((e2, n2), (l['E'], l['N'])) > 1e-4:
            erros.append(f"Conversão UTM↔geodésica do {l['v']} não fecha.")
    cx, cy = pol.centroid.coords[0]
    lo_c, la_c = tg.transform(cx, cy)
    gam = pj.get_factors(lo_c, la_c).meridian_convergence
    return dict(lados=lados, area=area, perimetro=per, soma_ang=soma, fechamento=fech, convergencia=gam,
                centro=(cx, cy), lonlat_centro=(lo_c, la_c), erros=erros, avisos=avisos, poligono=pol)


def pontos_suspeitos(pontos, raio=1.0, desnivel=1.0):
    """pares de pontos muito próximos com desnível brusco (possível erro de bastão/código)"""
    out = []
    P = [p for p in pontos if p.get('Z') is not None]
    for i in range(len(P)):
        for j in range(i + 1, len(P)):
            d = math.dist((P[i]['E'], P[i]['N']), (P[j]['E'], P[j]['N']))
            if 0.001 < d < raio and abs(P[i]['Z'] - P[j]['Z']) > desnivel:
                out.append((P[i]['n'], P[j]['n'], d, P[i]['Z'] - P[j]['Z']))
    return out


def picos(pontos, vizinhos=6, limite=1.5):
    """pontos cuja cota foge muito da média dos vizinhos mais próximos (possível erro de cota)"""
    P = [p for p in pontos if p.get('Z') is not None]
    xy = np.array([[p['E'], p['N']] for p in P])
    out = []
    for i, p in enumerate(P):
        d = np.hypot(*(xy - xy[i]).T)
        idx = [k for k in np.argsort(d)[1:vizinhos + 1] if d[k] < 6]
        if len(idx) < 3:
            continue
        zm = np.median([P[k]['Z'] for k in idx])
        if abs(p['Z'] - zm) > limite:
            out.append((p['n'], p['Z'], float(zm)))
    return out
