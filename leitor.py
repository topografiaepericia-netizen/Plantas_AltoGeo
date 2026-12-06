"""Leitura dos arquivos de levantamento do Gerador de Plantas ALTO GEO.

Formatos aceitos: DXF, TXT/CSV, KML e KMZ.
Saída única (dicionário), igual para todos os formatos:
    {
      'fonte':  nome do arquivo,
      'formato': 'DXF' | 'TXT' | 'KML' | 'KMZ',
      'crs':    'EPSG:31982' (SIRGAS 2000 / UTM 22S, por exemplo),
      'pontos': [ {'n': 'V01', 'E': 746971.196, 'N': 6944717.245, 'Z': 38.662 | None, 'cod': 'divisa', 'camada': 'divisa'} ],
      'linhas': [ {'nome': ..., 'camada': ..., 'coords': [(E, N, Z|None), ...], 'fechada': bool} ],
      'avisos': [ 'texto de alerta para o agrimensor', ... ],
    }
Regras: nenhuma coordenada é arredondada; o que não dá para ler com segurança vira aviso, nunca chute.
"""
import io, math, os, re, zipfile
import xml.etree.ElementTree as ET
from collections import Counter

import numpy as np
from pyproj import Transformer

# ---------------------------------------------------------------- utilidades

def epsg_sirgas_utm(lon, lat):
    """EPSG do SIRGAS 2000 / UTM do fuso do ponto (hemisfério sul: 31960+fuso; norte: 31954+fuso)."""
    fuso = int(math.floor((lon + 180) / 6)) + 1
    return (31960 + fuso) if lat < 0 else (31954 + fuso), fuso


def _num(s):
    """Converte texto em número aceitando vírgula decimal; devolve None se não for número."""
    s = s.strip().replace(' ', '')
    if not s:
        return None
    if s.count(',') == 1 and s.count('.') == 0:
        s = s.replace(',', '.')
    elif s.count(',') >= 1 and s.count('.') == 1 and s.rfind('.') > s.rfind(','):
        s = s.replace(',', '')            # 6,944,717.245
    elif s.count('.') >= 1 and s.count(',') == 1 and s.rfind(',') > s.rfind('.'):
        s = s.replace('.', '').replace(',', '.')   # 6.944.717,245
    try:
        return float(s)
    except ValueError:
        return None


def _faixa(v):
    """Classifica um valor numérico pela faixa típica de coordenada UTM / altitude."""
    if v is None:
        return None
    if 100_000 <= v <= 900_000:
        return 'E'
    if 1_000_000 <= v <= 10_000_000:
        return 'N'
    if -100 <= v <= 9_000:
        return 'Z'
    return None


def _novo(fonte, formato):
    return {'fonte': os.path.basename(fonte), 'formato': formato, 'crs': None, 'pontos': [], 'linhas': [], 'avisos': []}


# ---------------------------------------------------------------- DXF

_PAL_NOME = ('NOME', 'NAME', 'NUM', 'PONTO', 'PT', 'ID')
_PAL_COTA = ('ELEV', 'COTA', 'ALT', 'Z')
_PAL_COD = ('COD', 'DESC', 'CODE', 'OBS')


def _sem_acento(s):
    import unicodedata
    return ''.join(ch for ch in unicodedata.normalize('NFD', s) if unicodedata.category(ch) != 'Mn')


def _tipo_camada_texto(camada):
    c = _sem_acento(camada).upper()
    if any(p in c for p in _PAL_COD):
        return 'cod'
    if any(p in c for p in ('ELEV', 'COTA', 'ALT')):
        return 'cota'
    if any(p in c for p in _PAL_NOME):
        return 'nome'
    return None


def ler_dxf(caminho):
    import ezdxf
    r = _novo(caminho, 'DXF')
    doc = ezdxf.readfile(caminho)
    msp = doc.modelspace()

    # 1) pontos como entidade POINT (código = camada) ---------------------------------
    brutos = []
    for e in msp.query('POINT'):
        x, y, z = e.dxf.location
        brutos.append({'E': x, 'N': y, 'Z': z, 'camada': e.dxf.layer})

    # 2) textos associados aos pontos (nome, código, cota) ----------------------------
    textos = {'nome': [], 'cod': [], 'cota': []}
    for e in msp.query('TEXT MTEXT'):
        t = _tipo_camada_texto(e.dxf.layer)
        if not t:
            continue
        txt = e.dxf.text if e.dxftype() == 'TEXT' else e.plain_text()
        x, y = e.dxf.insert[0], e.dxf.insert[1]
        z = e.dxf.insert[2] if len(e.dxf.insert) > 2 else None
        textos[t].append((x, y, z, txt.strip()))
    arr = {k: (np.array([(a[0], a[1]) for a in v]) if v else np.zeros((0, 2))) for k, v in textos.items()}

    # deslocamento típico de cada tipo de texto em relação ao ponto (o software de campo usa sempre o mesmo)
    def deslocamento(tipo):
        if not len(arr[tipo]) or not brutos:
            return None
        vs = []
        for b in brutos:
            d = np.hypot(arr[tipo][:, 0] - b['E'], arr[tipo][:, 1] - b['N'])
            i = int(np.argmin(d))
            if d[i] < 1.5:
                vs.append(arr[tipo][i] - [b['E'], b['N']])
        if len(vs) < 3:
            return None
        vs = np.array(vs); med = np.median(vs, axis=0)
        ok = np.hypot(*(vs - med).T) < 0.02
        return med if ok.mean() > 0.6 else None
    desl = {t: deslocamento(t) for t in textos}
    usados = {t: set() for t in textos}

    def texto_do_ponto(tipo, x, y, z):
        if not len(arr[tipo]):
            return None
        alvo = np.array([x, y]) + (desl[tipo] if desl[tipo] is not None else 0)
        d = np.hypot(arr[tipo][:, 0] - alvo[0], arr[tipo][:, 1] - alvo[1])
        i = int(np.argmin(d))
        if desl[tipo] is not None and d[i] <= 0.02:
            usados[tipo].add(i); return textos[tipo][i][3]
        # sem texto no deslocamento padrão: o texto livre mais perto (até 1 m), ainda não usado por outro ponto
        d2 = np.hypot(arr[tipo][:, 0] - x, arr[tipo][:, 1] - y)
        for j in np.argsort(d2):
            if d2[j] > 1.0: break
            if j not in usados[tipo]:
                usados[tipo].add(int(j)); return textos[tipo][j][3]
        return None

    camada_generica = lambda c: c.strip() in ('0', '', 'Defpoints', 'PONTOS', 'PONTO', 'POINTS')
    def no_padrao(tipo, b):
        if desl[tipo] is None or not len(arr[tipo]): return False
        alvo = np.array([b['E'], b['N']]) + desl[tipo]
        return np.hypot(arr[tipo][:, 0] - alvo[0], arr[tipo][:, 1] - alvo[1]).min() <= 0.02
    brutos.sort(key=lambda b: not no_padrao('nome', b))      # os que batem no padrão primeiro
    for b in brutos:
        nome = texto_do_ponto('nome', b['E'], b['N'], b['Z'])
        cod_txt = texto_do_ponto('cod', b['E'], b['N'], b['Z'])
        cod = b['camada'] if not camada_generica(b['camada']) else (cod_txt or b['camada'])
        if cod_txt and not camada_generica(b['camada']) and cod_txt != b['camada']:
            r['avisos'].append(f'Ponto {nome}: camada "{b["camada"]}" e texto de código "{cod_txt}" diferentes; usada a camada.')
        r['pontos'].append({'n': nome, 'E': b['E'], 'N': b['N'], 'Z': b['Z'], 'cod': cod, 'camada': b['camada']})

    # 3) pontos como bloco com atributos (INSERT) -------------------------------------
    for e in msp.query('INSERT'):
        if not e.attribs:
            continue
        at = {_sem_acento(a.dxf.tag).upper(): a.dxf.text.strip() for a in e.attribs}
        nome = next((v for k, v in at.items() if any(p in k for p in _PAL_NOME)), None)
        cod = next((v for k, v in at.items() if any(p in k for p in _PAL_COD)), None)
        cota_txt = next((v for k, v in at.items() if any(p in k for p in _PAL_COTA)), None)
        x, y, z = e.dxf.insert
        zt = _num(cota_txt) if cota_txt else None
        if zt is not None and abs(z) < 1e-9:
            z = zt                                    # bloco inserido na cota 0 com a cota só no atributo
        r['pontos'].append({'n': nome, 'E': x, 'N': y, 'Z': z, 'cod': cod or e.dxf.layer, 'camada': e.dxf.layer})

    # 4) linhas ------------------------------------------------------------------------
    for e in msp.query('LWPOLYLINE'):
        z = e.dxf.elevation
        cs = [(p[0], p[1], z if z else None) for p in e.get_points('xy')]
        r['linhas'].append({'nome': None, 'camada': e.dxf.layer, 'coords': cs, 'fechada': bool(e.closed)})
    for e in msp.query('POLYLINE'):
        cs = [(v.dxf.location[0], v.dxf.location[1], v.dxf.location[2]) for v in e.vertices]
        r['linhas'].append({'nome': None, 'camada': e.dxf.layer, 'coords': cs, 'fechada': bool(e.is_closed)})
    for e in msp.query('LINE'):
        a, b = e.dxf.start, e.dxf.end
        r['linhas'].append({'nome': None, 'camada': e.dxf.layer, 'coords': [tuple(a), tuple(b)], 'fechada': False})

    # 5) conferências ------------------------------------------------------------------
    sem_nome = [p for p in r['pontos'] if not p['n']]
    if sem_nome:
        r['avisos'].append(f'{len(sem_nome)} ponto(s) sem número no DXF: receberam "SN-1", "SN-2"...')
        for i, p in enumerate(sem_nome, 1):
            p['n'] = f'SN-{i}'
    _conferir_crs_utm(r)
    return r


# ---------------------------------------------------------------- TXT / CSV

def _separador(linhas):
    amostra = [l for l in linhas if l.strip()][:30]
    melhores = []
    for sep in ('\t', ';', ','):
        cont = [l.count(sep) for l in amostra]
        if cont and min(cont) >= 2 and len(set(cont)) <= 2:
            melhores.append((min(cont), sep))
    if melhores:
        return max(melhores)[1]
    return None            # espaços


def ler_txt(caminho, ordem=None):
    """ordem: força a ordem das colunas, ex. 'PENZD' (Ponto, E, N, Z, Descrição) ou 'PNEZD'.
    Sem ordem, as colunas são identificadas pela faixa dos valores (E 100 mil–900 mil; N 1 a 10 milhões)."""
    r = _novo(caminho, 'TXT')
    bruto = open(caminho, 'rb').read()
    for enc in ('utf-8-sig', 'cp1252', 'latin-1'):
        try:
            texto = bruto.decode(enc); break
        except UnicodeDecodeError:
            continue
    linhas = texto.splitlines()
    sep = _separador(linhas)
    tabela = []
    for l in linhas:
        if not l.strip() or l.lstrip().startswith(('#', '//')):
            continue
        cols = [c.strip() for c in (l.split(sep) if sep else l.split())]
        tabela.append(cols)
    if not tabela:
        r['avisos'].append('Arquivo vazio.'); return r

    # descarta cabeçalho (linha sem nenhum valor na faixa de E e N)
    def tem_coord(cols):
        f = [_faixa(_num(c)) for c in cols]
        return 'E' in f and 'N' in f
    cab = [c for c in tabela[:3] if not tem_coord(c)]
    dados = [c for c in tabela if tem_coord(c)]
    if cab:
        r['avisos'].append(f'Cabeçalho ignorado: {" | ".join(cab[0])}')

    ncol = Counter(len(c) for c in dados).most_common(1)[0][0]
    if ordem:
        mapa = {letra: i for i, letra in enumerate(ordem.upper())}
    else:
        votos = [Counter() for _ in range(ncol)]
        for c in dados[:200]:
            for i in range(min(ncol, len(c))):
                votos[i][_faixa(_num(c[i])) or 'T'] += 1
        tipo = [v.most_common(1)[0][0] for v in votos]
        mapa = {}
        for i, t in enumerate(tipo):
            if t in ('E', 'N') and t not in mapa:
                mapa[t] = i
        # Z = primeira coluna numérica na faixa de altitude depois de E e N
        for i, t in enumerate(tipo):
            if t == 'Z' and i not in mapa.values() and i > min(mapa.get('E', 0), mapa.get('N', 0)):
                mapa['Z'] = i; break
        # ponto = primeira coluna que não é E/N/Z; descrição = a coluna de texto seguinte
        livres = [i for i in range(ncol) if i not in mapa.values()]
        if livres:
            mapa['P'] = livres[0]
        if len(livres) > 1:
            mapa['D'] = livres[-1]
        if 'Z' not in mapa:
            r['avisos'].append('Nenhuma coluna de cota identificada: pontos lidos só em planta (Z vazio).')
        r['avisos'].append('Ordem das colunas identificada automaticamente: ' +
                           ', '.join(f'{k}=col.{v + 1}' for k, v in sorted(mapa.items(), key=lambda kv: kv[1])) +
                           ' (P=ponto, E, N, Z=cota, D=descrição). Confira.')
    for k, c in enumerate(dados, 1):
        g = lambda letra: c[mapa[letra]] if letra in mapa and mapa[letra] < len(c) else None
        E, N = _num(g('E') or ''), _num(g('N') or '')
        if E is None or N is None:
            r['avisos'].append(f'Linha ignorada (coordenada ilegível): {" ".join(c)}'); continue
        Z = _num(g('Z')) if g('Z') else None
        r['pontos'].append({'n': g('P') or f'P{k}', 'E': E, 'N': N, 'Z': Z, 'cod': g('D') or '', 'camada': g('D') or ''})
    _conferir_crs_utm(r)
    return r


# ---------------------------------------------------------------- KML / KMZ

def _kml_texto(caminho):
    if caminho.lower().endswith('.kmz'):
        with zipfile.ZipFile(caminho) as z:
            nome = next((n for n in z.namelist() if n.lower().endswith('.kml')), None)
            if not nome:
                raise ValueError('KMZ sem arquivo .kml dentro.')
            return z.read(nome)
    return open(caminho, 'rb').read()


def ler_kml(caminho):
    fmt = 'KMZ' if caminho.lower().endswith('.kmz') else 'KML'
    r = _novo(caminho, fmt)
    raiz = ET.fromstring(_kml_texto(caminho))
    ns = raiz.tag.split('}')[0] + '}' if raiz.tag.startswith('{') else ''
    geos = []   # (nome, tipo, [(lon, lat, alt|None)], modo_altitude)
    for pm in raiz.iter(ns + 'Placemark'):
        nome_el = pm.find(ns + 'name')
        nome = nome_el.text.strip() if nome_el is not None and nome_el.text else None
        for tipo in ('Point', 'LineString', 'LinearRing'):
            for g in pm.iter(ns + tipo):
                c = g.find(ns + 'coordinates')
                if c is None or not c.text:
                    continue
                modo = g.find(ns + 'altitudeMode')
                modo = modo.text.strip() if modo is not None and modo.text else 'clampToGround'
                pts = []
                for trio in c.text.split():
                    v = trio.split(',')
                    lon, lat = float(v[0]), float(v[1])
                    alt = float(v[2]) if len(v) > 2 else None
                    pts.append((lon, lat, alt))
                geos.append((nome, tipo, pts, modo))
    if not geos:
        r['avisos'].append('Nenhuma geometria encontrada no arquivo.'); return r

    lon0, lat0 = geos[0][2][0][0], geos[0][2][0][1]
    epsg, fuso = epsg_sirgas_utm(lon0, lat0)
    r['crs'] = f'EPSG:{epsg}'
    tr = Transformer.from_crs(4674, epsg, always_xy=True)    # KML (WGS 84) tratado como SIRGAS 2000: diferença centimétrica
    usa_alt = False
    k = 0
    for nome, tipo, pts, modo in geos:
        conv = []
        for lon, lat, alt in pts:
            E, N = tr.transform(lon, lat)
            z = alt if (alt not in (None, 0.0) and modo == 'absolute') else None
            usa_alt |= z is not None
            conv.append((E, N, z))
        if tipo == 'Point':
            k += 1
            E, N, z = conv[0]
            r['pontos'].append({'n': nome or f'P{k}', 'E': E, 'N': N, 'Z': z, 'cod': '', 'camada': 'KML'})
        else:
            fechada = tipo == 'LinearRing' or (len(conv) > 2 and math.dist(conv[0][:2], conv[-1][:2]) < 1e-6)
            if fechada and math.dist(conv[0][:2], conv[-1][:2]) < 1e-6:
                conv = conv[:-1]
            r['linhas'].append({'nome': nome, 'camada': 'KML', 'coords': conv, 'fechada': fechada})
    # vértices de polígonos/linhas viram pontos selecionáveis (KML do Google Earth costuma ter só o polígono)
    usados = {p['n'] for p in r['pontos']}
    novos = 0
    for i, l in enumerate(r['linhas'], 1):
        base = re.sub(r'[^A-Za-z0-9_-]+', '_', l['nome'] or f'L{i}').strip('_')[:20] or f'L{i}'
        for j, (E, N, z) in enumerate(l['coords'], 1):
            if any(math.dist((E, N), (p['E'], p['N'])) < 0.001 for p in r['pontos']):
                continue
            nome = f'{base}_V{j:02d}'
            while nome in usados:
                nome += "'"
            usados.add(nome)
            r['pontos'].append({'n': nome, 'E': E, 'N': N, 'Z': z, 'cod': 'vértice KML', 'camada': 'KML'})
            novos += 1
    if novos:
        r['avisos'].append(f'{novos} vértices de linhas/polígonos do KML viraram pontos para marcar o perímetro.')
    r['avisos'].append(f'Coordenadas geográficas convertidas para SIRGAS 2000 / UTM fuso {fuso}S ({r["crs"]}).')
    r['avisos'].append('KML/KMZ serve para perímetro e localização. Altitude do Google Earth não é levantamento: '
                       'não usar para curvas de nível nem perfil.' if not usa_alt else
                       'O KML tem altitudes "absolute": confira a origem antes de usar em curvas de nível.')
    return r


# ---------------------------------------------------------------- conferência e entrada única

def _conferir_crs_utm(r):
    """Confere se E/N parecem UTM e deduz o fuso pela posição (Brasil). Só informa; não altera coordenadas."""
    if not r['pontos'] and not r['linhas']:
        r['avisos'].append('Nenhum ponto ou linha encontrado.'); return
    xs = [p['E'] for p in r['pontos']] or [c[0] for l in r['linhas'] for c in l['coords']]
    ys = [p['N'] for p in r['pontos']] or [c[1] for l in r['linhas'] for c in l['coords']]
    e, n = float(np.median(xs)), float(np.median(ys))
    if not (100_000 <= e <= 900_000 and 6_000_000 <= n <= 10_000_000):
        r['avisos'].append(f'Coordenadas fora da faixa UTM do Brasil (E≈{e:.0f}, N≈{n:.0f}): confirme o sistema de referência.')
        return
    r['crs'] = r['crs'] or 'SIRGAS 2000 / UTM (fuso a confirmar: SC = 22S, EPSG:31982)'


def ler(caminho, **kw):
    ext = os.path.splitext(caminho)[1].lower()
    if ext == '.dxf':
        r = ler_dxf(caminho)
    elif ext in ('.txt', '.csv', '.xyz', '.pen', '.pnezd'):
        r = ler_txt(caminho, kw.get('ordem'))
    elif ext in ('.kml', '.kmz'):
        r = ler_kml(caminho)
    else:
        raise ValueError(f'Formato não suportado: {ext}. Use DXF, TXT/CSV, KML ou KMZ.')
    _duplicados(r)
    return r


def _duplicados(r):
    vistos = {}
    for p in r['pontos']:
        chave = (round(p['E'], 3), round(p['N'], 3))
        vistos.setdefault(chave, []).append(p['n'])
    rep = [v for v in vistos.values() if len(v) > 1]
    if rep:
        r['avisos'].append(f'{len(rep)} posição(ões) com mais de um ponto (mesma coordenada): ' +
                           '; '.join('/'.join(map(str, v)) for v in rep[:8]) + (' ...' if len(rep) > 8 else ''))


def resumo(r):
    zs = [p['Z'] for p in r['pontos'] if p['Z'] is not None]
    linhas = [f"{r['fonte']} ({r['formato']}) – {r['crs'] or 'sistema não identificado'}",
              f"  pontos: {len(r['pontos'])} (com cota: {len(zs)})" + (f"  cota {min(zs):.3f} a {max(zs):.3f}" if zs else ''),
              f"  linhas: {len(r['linhas'])}",
              f"  códigos: {dict(Counter(p['cod'] for p in r['pontos']).most_common(8))}"]
    linhas += [f'  ! {a}' for a in r['avisos']]
    return '\n'.join(linhas)


if __name__ == '__main__':
    import sys
    for arq in sys.argv[1:]:
        print(resumo(ler(arq)))
