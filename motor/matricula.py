"""Matrícula georreferenciada → KML (Google Earth) – Geoprancha.

Lê a descrição do perímetro de uma matrícula (ou memorial) georreferenciada e devolve o polígono em KML/KMZ.
  • PDF com texto: leitura direta do texto (sem IA), pelas frases usuais de memorial ("vértice X, de coordenadas
    N 6.993.530,71 m e E 739.072,33 m" ou "Longitude: -48°38'56,407", Latitude: -27°08'30,265"").
  • Foto ou PDF escaneado: leitura pelo Claude (visão), com a instrução de copiar os números exatamente.
Os números lidos NUNCA são ajustados: o profissional confere a tabela (pode corrigir um número lido errado) e só
depois baixa o KML. O sistema confere fechamento, cruzamento de lados e a área calculada × área escrita.
"""
import json
import math
import re

from pyproj import Transformer
from shapely.geometry import Polygon

from . import kml as K
from .calc import fa

NUM = r'-?\d{1,3}(?:\.\d{3})*(?:,\d+)?|-?\d+(?:[.,]\d+)?'
DATUNS = {'SIRGAS': 'SIRGAS 2000', 'SAD': 'SAD 69', 'CÓRREGO ALEGRE': 'Córrego Alegre', 'CORREGO ALEGRE': 'Córrego Alegre', 'WGS': 'WGS 84'}
# EPSG geográfico de cada datum (para converter para WGS84 do Google Earth)
GEO_EPSG = {'SIRGAS 2000': 4674, 'SAD 69': 4618, 'Córrego Alegre': 4225, 'WGS 84': 4326}


def num(s):
    s = s.strip().replace(' ', '')
    if ',' in s:
        return float(s.replace('.', '').replace(',', '.'))
    if s.count('.') > 1:
        return float(s.replace('.', ''))
    return float(s)


def _dms(txt):
    """-48°38'56,4068" | 48°38'56,4068" O | 27 08 30,26 S → graus decimais (S e O/W negativos)"""
    t = txt.strip().upper().replace('″', '"').replace('′', "'").replace('º', '°').replace("''", '"')
    neg = t.startswith('-') or bool(re.search(r'[SOW]\s*$', t))
    p = [x for x in re.split(r'[°\'"\s]+', re.sub(r'[NSLEOW]\s*$', '', t).lstrip('-+')) if x]
    if not p:
        raise ValueError(txt)
    g = float(p[0].replace(',', '.'))
    m = float(p[1].replace(',', '.')) if len(p) > 1 else 0.0
    sg = float(p[2].replace(',', '.')) if len(p) > 2 else 0.0
    v = g + m / 60 + sg / 3600
    return -v if neg else v


def _vertices(T):
    """vértices (nome + N/E ou lat/lon) na ordem do texto, sem repetir o vértice de fechamento"""
    vs = []
    # Coordenadas e nomes de vértice são achados separados e casados pelo nome citado logo antes (até 600 caracteres):
    # assim a quebra de página no meio da frase ("até o vértice V04, de" | rodapé | "coordenadas N ...") não perde vértice.
    nomes = [(m.start(), m.end(), m.group(1).strip('.,;:')) for m in
             re.finditer(r'(?:v[ée]rtice|marco|ponto)\s+([A-Za-z]{0,6}[\w\-./]*\d[\w\-./]*)', T, re.I)]
    nomes += [(m.start(), m.end(1), m.group(1).strip('.,;:')) for m in      # "V02, de coordenadas" separado de "vértice" pela quebra de página
              re.finditer(r'(?<![\w\-./])([A-Za-z]{1,6}[\w\-./]*\d[\w\-./]*)\s*,?\s*(?:de|com)\s+coordenadas', T, re.I)]
    nomes.sort(key=lambda n: n[1])
    rx_utm = re.compile(r'\b(N|E|Norte|Este|X|Y)\s*[:=]?\s*(' + NUM + r')\s*m?\s*(?:e|,|;)\s*(N|E|Norte|Este|X|Y)\s*[:=]?\s*(' + NUM + r')')
    G = r"(-?\d{1,3}\s*[°º]\s*\d{1,2}\s*['′]\s*\d{1,2}(?:[.,]\d+)?\s*(?:\"|″|'')\s*[NSLEOW]?)"
    # rótulo e valor podem estar separados por rodapé de página (sem °): até 200 caracteres
    rx_lon = re.compile(r'Long(?:itude)?\.?\s*[:=]?[^°]{0,200}?' + G, re.I)
    rx_lat = re.compile(r'Lat(?:itude)?\.?\s*[:=]?[^°]{0,200}?' + G, re.I)
    achados = []
    for mm in rx_utm.finditer(T):
        a1, v1, a2, v2 = mm.groups()
        d = {a1[0].upper(): num(v1), a2[0].upper(): num(v2)}
        N, E = d.get('N', d.get('Y')), d.get('E', d.get('X'))
        if N is None or E is None or min(N, E) < 1000:
            continue
        if N < E:                                         # Y/X trocados por engano de escrita
            N, E = E, N
        achados.append((mm.start(), {'N': N, 'E': E}))
    if not achados:
        toks = sorted([(m.start(), 'lon', m.group(1)) for m in rx_lon.finditer(T)] +
                      [(m.start(), 'lat', m.group(1)) for m in rx_lat.finditer(T)])
        pares, cur = [], {}
        for pos, k, v in toks:
            if k in cur:                                      # par incompleto: recomeça
                cur = {}
            cur.setdefault('pos', pos)
            cur[k] = v
            if 'lon' in cur and 'lat' in cur:
                pares.append((cur['pos'], cur['lon'], cur['lat']))
                cur = {}
        for pos0, lon_t, lat_t in pares:
            try:
                lon, lat = _dms(lon_t), _dms(lat_t)
            except ValueError:
                continue
            if lat > 0 and not re.search(r'N\s*$', lat_t.strip(), re.I):
                lat = -lat                                  # Brasil: latitude sul quando o sinal/hemisfério não vier escrito
            if lon > 0 and not re.search(r'[LE]\s*$', lon_t.strip(), re.I):
                lon = -lon
            achados.append((pos0, {'lat': lat, 'lon': lon}))
    ant = -1
    for pos, c in achados:
        cands = [n for n in nomes if ant < n[1] <= pos and pos - n[1] <= 600]
        if not cands:
            ant = pos
            continue
        vs.append({'nome': cands[-1][2], **c})
        ant = pos
    uniq, vistos = [], set()
    for v in vs:
        if v['nome'] not in vistos:
            vistos.add(v['nome'])
            uniq.append(v)
    return uniq


def _area_escrita(T):
    """área declarada do imóvel; ignora a área da matrícula de origem/gleba citada em planta de lote"""
    rx = re.compile(r'ÁREA\b([^\d]{0,40}?)(' + NUM + r')\s*(M²|M2|METROS QUADRADOS|HA\b|HECTARES)', re.I)
    cands = []
    for m in rx.finditer(T):
        antes = T[max(0, m.start() - 60):m.start()].upper() + m.group(1).upper()
        if re.search(r'ORIGEM|TOTAL DA MATR|DA GLEBA|REMANESCENTE|CONSTRU|EDIFICA|SOMA|DIFEREN', antes):
            continue
        try:
            a = num(m.group(2)) * (10000 if m.group(3).upper().startswith('H') else 1)
        except ValueError:
            continue
        peso = 2 if re.search(r'PERFAZENDO|TOTALIZANDO|DO LOTE|DO IM[ÓO]VEL|:\s*$', antes) else 1
        cands.append((peso, -len(cands), a))
    return max(cands)[2] if cands else None


def ler_texto(texto):
    """extrai vértices, datum, fuso/MC e área escrita do texto. Devolve dict (vertices pode vir vazio)."""
    T = re.sub(r'\s+', ' ', texto)
    out = {'vertices': [], 'datum': None, 'fuso': None, 'mc': None, 'area_escrita_m2': None, 'fonte': 'texto do PDF'}
    up = T.upper()
    for k, v in DATUNS.items():
        if k in up:
            out['datum'] = v
            break
    m = re.search(r'(?:MERIDIANO CENTRAL|M\.?C\.?)\s*[:=]?\s*(-?\d{2})\s*°?\s*(W|O|WGR)?', up)
    if m:
        out['mc'] = -abs(int(m.group(1)))
    m = re.search(r'FUSO\s*[:=]?\s*(\d{2})\s*([NS])?', up)
    if m:
        out['fuso'] = int(m.group(1))
    out['area_escrita_m2'] = _area_escrita(T)
    # uma descrição por "Inicia-se ..." (memorial de desmembramento ou matrícula com mais de uma área)
    cortes = [m.start() for m in re.finditer(r'inicia[- ]se|come[çc]a[- ]se|tem (?:o )?in[íi]cio|partindo d[oe] v[ée]rtice', T, re.I)]
    trechos = [T[a:b] for a, b in zip(cortes, cortes[1:] + [len(T)])] if len(cortes) > 1 else [T]
    areas = []
    for tr in trechos:
        vs = _vertices(tr)
        if len(vs) >= 3:
            m = re.search(r'(?:perfazendo|totalizando|encerrando)[^.]{0,40}?área[^\d]{0,30}(' + NUM + r')\s*(m²|m2|metros quadrados|ha|hectares)', tr, re.I)
            a = (num(m.group(1)) * (10000 if m.group(2).lower().startswith('h') else 1)) if m else None
            areas.append({'vertices': vs, 'area_escrita_m2': a})
    if not areas:
        areas = [{'vertices': _vertices(T), 'area_escrita_m2': None}]
    if len(areas) == 1 and areas[0]['area_escrita_m2'] is None:
        areas[0]['area_escrita_m2'] = out['area_escrita_m2']
    out['areas'] = areas
    out['vertices'] = areas[0]['vertices']
    out['area_escrita_m2'] = areas[0]['area_escrita_m2']
    return out


def ler_tabela(texto_layout):
    """planta topográfica: linhas da tabela de coordenadas (pdftotext -layout) – "V01 ... 6.993.585,38 739.147,57 ..."
    (N e E reconhecidos pela grandeza; aceita E antes de N) ou, sem UTM, latitude e longitude em graus/min/seg."""
    G = r"(-?\d{1,3}\s*[°º]\s*\d{1,2}\s*['′]\s*\d{1,2}(?:[.,]\d+)?\s*(?:\"|″|'')?\s*[NSLEOW]?)"
    utm, geo = [], []
    for ln in texto_layout.splitlines():
        m = re.match(r'\s*([A-Za-z][\w\-./]{0,20}\d[\w\-./]*)\s+(.*)$', ln)
        if not m:
            continue
        nome, resto = m.group(1).strip('.,;:'), m.group(2)
        nums = []
        for t in re.findall(r'(?<![\d°\'.,])(\d{1,3}(?:\.\d{3})+,\d+|\d{6,8}[.,]\d+)(?![\d°\'])', resto):
            try:
                nums.append(num(t))
            except ValueError:
                pass
        par = None
        for a, b in zip(nums, nums[1:]):
            if 1e6 <= a < 1e7 and 1e5 <= b < 1e6:
                par = (a, b)
            elif 1e5 <= a < 1e6 and 1e6 <= b < 1e7:
                par = (b, a)
            if par:
                break
        if par:
            utm.append({'nome': nome, 'N': par[0], 'E': par[1]})
            continue
        gs = re.findall(G, resto)
        if len(gs) >= 2:
            try:
                a, b = _dms(gs[0]), _dms(gs[1])
            except ValueError:
                continue
            la, lo = (a, b) if abs(a) < abs(b) else (b, a)    # no Brasil |lat| < |lon|
            geo.append({'nome': nome, 'lat': -abs(la) if not re.search(r'N\s*$', gs[0] + gs[1]) else la, 'lon': -abs(lo)})
    vs = utm if len(utm) >= 3 else geo
    uniq, vistos = [], set()
    for v in vs:
        if v['nome'] not in vistos:
            vistos.add(v['nome'])
            uniq.append(v)
    return uniq


PROMPT_IA = """Você recebe a imagem ou o PDF de uma matrícula de imóvel, memorial descritivo ou planta topográfica georreferenciada.
Extraia o perímetro (na matrícula/memorial: a descrição do perímetro; na planta: a tabela de coordenadas dos vértices, na ordem
da tabela; se não houver tabela, as coordenadas escritas junto aos vértices) e responda SOMENTE um JSON, sem texto fora dele:
{"datum": "SIRGAS 2000" | "SAD 69" | "Córrego Alegre" | "WGS 84" | null,
 "fuso": número do fuso UTM ou null, "mc": meridiano central (ex.: -51) ou null,
 "tipo": "utm" | "geografica",
 "vertices": [{"nome": "...", "N": número, "E": número}]  ou
             [{"nome": "...", "lat": {"g": 27, "m": 8, "s": 30.1986, "h": "S"}, "lon": {"g": 48, "m": 38, "s": 52.4138, "h": "O"}}],
 "area_escrita_m2": número ou null, "observacoes": "o que estiver ilegível ou duvidoso"}
Regras: copie os números EXATAMENTE como estão escritos (todas as casas decimais), na ordem da descrição, sem repetir o
vértice inicial no fim. Não invente nem complete número ilegível: deixe o vértice de fora e diga em observacoes.
Use ponto como separador decimal no JSON (6.993.530,71 → 6993530.71). Hectares → m² (× 10000)."""


class SemChaveIA(RuntimeError):
    pass


def chamar_api(mensagens, sistema):
    import os
    import urllib.error
    import urllib.request
    if not os.environ.get('ANTHROPIC_API_KEY'):
        raise SemChaveIA('Leitura por IA indisponível (chave não configurada).')
    corpo = {'model': os.environ.get('ANTHROPIC_MODEL', 'claude-sonnet-5-5'), 'max_tokens': 4000, 'system': sistema,
             'messages': mensagens}
    req = urllib.request.Request('https://api.anthropic.com/v1/messages', data=json.dumps(corpo).encode(), method='POST', headers={
        'x-api-key': os.environ['ANTHROPIC_API_KEY'].strip(), 'anthropic-version': '2023-06-01', 'content-type': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise RuntimeError(f'IA indisponível ({e.code}): {e.read()[:300].decode("utf-8", "ignore")}')


def ler_com_ia(blocos, chamar=chamar_api):
    """blocos: conteúdo (imagem/documento) já preparado; chamar(mensagens, sistema) → resposta da API"""
    r = chamar([{'role': 'user', 'content': blocos + [{'type': 'text', 'text': 'Extraia o perímetro desta matrícula.'}]}], PROMPT_IA)
    txt = ''.join(b.get('text', '') for b in r.get('content', []) if b.get('type') == 'text')
    m = re.search(r'\{.*\}', txt, re.S)
    if not m:
        raise ValueError('a leitura automática não devolveu os vértices')
    d = json.loads(m.group(0))
    vs = []
    for v in d.get('vertices', []):
        if 'N' in v and 'E' in v and v['N'] is not None:
            vs.append({'nome': str(v.get('nome') or f'V{len(vs) + 1}'), 'N': float(v['N']), 'E': float(v['E'])})
        elif v.get('lat') and v.get('lon'):
            def _g(x):
                if isinstance(x, dict):
                    val = abs(float(x.get('g') or 0)) + float(x.get('m') or 0) / 60 + float(x.get('s') or 0) / 3600
                    return -val if str(x.get('h', '')).upper()[:1] in ('S', 'O', 'W') else val, str(x.get('h', ''))
                return _dms(str(x)), str(x)
            (lat, lt), (lon, lt2) = _g(v['lat']), _g(v['lon'])
            v = dict(v, lat=lt, lon=lt2)
            vs.append({'nome': str(v.get('nome') or f'V{len(vs) + 1}'), 'lat': -abs(lat) if lat > 0 and 'N' not in str(v['lat']).upper() else lat,
                       'lon': -abs(lon) if lon > 0 and not re.search(r'[LE]\s*$', str(v['lon']), re.I) else lon})
    return {'vertices': vs, 'datum': d.get('datum'), 'fuso': d.get('fuso'), 'mc': d.get('mc'),
            'area_escrita_m2': d.get('area_escrita_m2'), 'observacoes': d.get('observacoes'), 'fonte': 'leitura por IA (conferir!)'}


def _epsg_utm(datum, fuso, sul=True):
    if datum == 'Córrego Alegre':
        return 22500 + fuso                                 # 22521–22525 (Córrego Alegre / UTM 21–25 S)
    base = {'SIRGAS 2000': 31960 if sul else 31954, 'SAD 69': 29160 if sul else 29100, 'WGS 84': 32700 if sul else 32600}[datum]
    return base + fuso


def processar(d):
    """d: {'vertices', 'datum', 'fuso'|'mc'}. Converte para WGS84, confere geometria. Devolve (vertices_com_latlon, rel)."""
    rel = {'erros': [], 'avisos': [], 'conferencias': []}
    vs = d['vertices']
    if len(vs) < 3:
        rel['erros'].append('Menos de 3 vértices lidos – não há perímetro.')
        return vs, rel
    datum = d.get('datum') or 'SIRGAS 2000'
    if not d.get('datum'):
        rel['avisos'].append('Datum não encontrado no documento: adotado SIRGAS 2000 – confirme na matrícula.')
    if datum not in GEO_EPSG:
        rel['erros'].append(f'Datum não reconhecido: {datum}.')
        return vs, rel
    utm = all('N' in v for v in vs)
    if utm:
        fuso = d.get('fuso') or (int((d['mc'] + 183) / 6) if d.get('mc') else None)
        if not fuso:
            rel['erros'].append('Fuso UTM / meridiano central não encontrado: informe o fuso (ex.: 22).')
            return vs, rel
        try:
            t = Transformer.from_crs(_epsg_utm(datum, int(fuso)), 4326, always_xy=True)
        except Exception as e:                               # noqa: BLE001
            rel['erros'].append(f'Não foi possível converter {datum} fuso {fuso}: {e}')
            return vs, rel
        for v in vs:
            v['lon'], v['lat'] = t.transform(v['E'], v['N'])
        P = Polygon([(v['E'], v['N']) for v in vs])
        plano = 'UTM'
    else:
        t = Transformer.from_crs(GEO_EPSG[datum], 4326, always_xy=True)
        for v in vs:
            v['lon84'], v['lat84'] = t.transform(v['lon'], v['lat'])
        lon0 = sum(v['lon'] for v in vs) / len(vs)
        fz = int((lon0 + 180) // 6) + 1
        tu = Transformer.from_crs(GEO_EPSG[datum], _epsg_utm(datum if datum != 'Córrego Alegre' else 'SIRGAS 2000', fz, vs[0]['lat'] < 0),
                                  always_xy=True)
        for v in vs:
            v['E'], v['N'] = tu.transform(v['lon'], v['lat'])
        P = Polygon([(v['E'], v['N']) for v in vs])
        plano = f'UTM fuso {fz} (calculada das geográficas)'
    if not P.is_valid:
        rel['erros'].append('Os lados se cruzam: há vértice fora de ordem ou número lido errado – confira a tabela.')
    a, p = P.area, P.length
    rel['area_m2'], rel['perimetro_m'] = a, p
    rel['conferencias'].append(f'Área calculada pelas coordenadas ({plano}): {fa(a)} m² ({fa(a / 10000)} ha) · perímetro {fa(p)} m · {len(vs)} vértices.')
    if not utm and datum == 'SIRGAS 2000':                 # rural (INCRA): área oficial no SGL
        from .geodesia import area_sgl
        a_sgl = area_sgl([(v['lat'], v['lon'], 0.0) for v in vs])
        rel['area_sgl_m2'] = a_sgl
        rel['conferencias'].append(f'Área no SGL (plano topográfico local, padrão INCRA/SIGEF): {fa(a_sgl)} m² ({fa(a_sgl / 10000, 4)} ha).')
    ae = d.get('area_escrita_m2')
    if ae:
        if rel.get('area_sgl_m2') and abs(rel['area_sgl_m2'] - float(ae)) < abs(a - float(ae)):
            a = rel['area_sgl_m2']
            rel['plano_comparacao'] = ' (comparada com a área no SGL)'
        dif = a - float(ae)
        pc = dif / float(ae) * 100
        dif, pc = (0.0 if abs(dif) < 0.005 else dif), (0.0 if abs(pc) < 0.005 else pc)
        rel['conferencias'].append(f'Área escrita no documento: {fa(float(ae))} m² – diferença {fa(dif)} m² ({fa(pc)} %){rel.get("plano_comparacao", "")}.')
        if abs(pc) > 1:
            rel['avisos'].append('A área calculada difere mais de 1 % da área escrita: confira se algum número foi lido errado '
                                 '(ou se a matrícula tem erro – nesse caso, retificação).')
    if datum in ('SAD 69', 'Córrego Alegre'):
        rel['avisos'].append(f'Coordenadas em {datum}: convertidas para WGS 84 pela transformação padrão do PROJ (precisão métrica). '
                             'Para peça técnica, use a transformação oficial do IBGE.')
    return vs, rel


def kml_area(vs, titulo, descricao=''):
    ll = [(v.get('lon84', v['lon']), v.get('lat84', v['lat'])) for v in vs]
    pm_pol = K._pm(titulo, 'perimetro', K._anel(ll), descricao)
    pts = [K._pm(v['nome'], 'vertice', K._ponto(*c), f"{v['nome']}" + (f"<br>N {fa(v['N'])} – E {fa(v['E'])}" if 'N' in v else ''))
           for v, c in zip(vs, ll)]
    return K._doc(titulo, descricao, [K._pasta('Perímetro', [pm_pol], aberta=True), K._pasta('Vértices', pts)])


# ------------------------------------------------------------------ leitura sem IA: OCR (Tesseract) de foto ou PDF escaneado
def _ocr_imagem(caminho):
    """texto da imagem: corrige a rotação da foto, cinza, amplia se for pequena e passa no Tesseract (português)"""
    import subprocess
    import tempfile
    from PIL import Image, ImageOps
    with Image.open(caminho) as im:
        im = ImageOps.exif_transpose(im).convert('L')
        if max(im.size) < 2400 or max(im.size) > 3400:       # tamanho em que o Tesseract lê melhor letra de documento
            k = (2400 if max(im.size) < 2400 else 3400) / max(im.size)
            im = im.resize((int(im.width * k), int(im.height * k)), Image.LANCZOS)
        im = ImageOps.autocontrast(im)
        tmp = tempfile.NamedTemporaryFile(suffix='.png', delete=False).name
        im.save(tmp)
    out = []
    for psm in ('6', '4'):                                   # bloco único e colunas; a leitura com mais vértices vence
        r = subprocess.run(['tesseract', tmp, '-', '-l', 'por+eng', '--psm', psm], capture_output=True, text=True, timeout=120)
        out.append(r.stdout)
    import os
    os.remove(tmp)
    return out


def normalizar_ocr(t):
    """corrige trocas típicas do OCR sem mexer em número: º→°, aspas curvas, 'm?'→m², nome de vértice VO1/VOL/VOZ→V01/V01/V02"""
    import re
    t = t.replace('º', '°').replace('˚', '°').replace('”', '"').replace('“', '"').replace('″', '"').replace("''", '"')
    t = t.replace('’', "'").replace('‘', "'").replace('′', "'").replace('´', "'")
    t = re.sub(r'\bm\s?[?2]\b|\bm\?', 'm²', t)
    tr = str.maketrans({'O': '0', 'o': '0', 'L': '1', 'l': '1', 'I': '1', 'i': '1', 'Z': '2', 'z': '2', 'S': '5', 's': '5'})

    def nome(m):
        corpo = m.group(2)
        if not any(c.isdigit() for c in corpo) and corpo[:1] not in 'Oo':
            return m.group(0)
        return m.group(1).upper() + corpo.translate(tr)
    return re.sub(r'\b([VvMmPp]-?)([0-9OoLlIiZzSs]{2,3})\b', nome, t)


def ler_com_ocr(caminho, max_paginas=6):
    """caminho: um arquivo ou lista de arquivos (páginas da mesma matrícula, em ordem)"""
    if isinstance(caminho, (list, tuple)):
        if len(caminho) == 1:
            return ler_com_ocr(caminho[0], max_paginas)
        import shutil
        import subprocess
        import tempfile
        import os
        pasta = tempfile.mkdtemp(prefix='ocrj_')
        try:                                             # todas as páginas viram um PDF só, lido como um texto contínuo
            imgs = []
            for i, c in enumerate(caminho):
                if c.lower().endswith('.pdf'):
                    subprocess.run(['pdftoppm', '-r', '200', '-gray', '-png', '-l', str(max_paginas), c, os.path.join(pasta, f'{i:02d}p')],
                                   capture_output=True, timeout=180)
                else:
                    imgs.append((i, c))
            import glob
            todas = sorted([(int(os.path.basename(g)[:2]), g) for g in glob.glob(os.path.join(pasta, '*p-*.png'))] + imgs)
            return _ocr_paginas([g for _, g in todas])
        finally:
            shutil.rmtree(pasta, ignore_errors=True)
    """foto (jpg/png/webp) ou PDF escaneado → mesmo resultado de ler_texto; os números vêm do OCR e o profissional confere"""
    import glob
    import os
    import shutil
    import subprocess
    import tempfile
    if not shutil.which('tesseract'):
        raise RuntimeError('Leitura de foto/PDF escaneado indisponível no momento. Envie o PDF original (com texto) da matrícula ou da planta.')
    imgs, pasta = [caminho], None
    if caminho.lower().endswith('.pdf'):
        pasta = tempfile.mkdtemp(prefix='ocr_')
        subprocess.run(['pdftoppm', '-r', '200', '-gray', '-png', '-l', str(max_paginas), caminho, os.path.join(pasta, 'p')],
                       capture_output=True, timeout=180)
        imgs = sorted(glob.glob(os.path.join(pasta, 'p*.png')))
    try:
        return _ocr_paginas(imgs)
    finally:
        if pasta:
            shutil.rmtree(pasta, ignore_errors=True)


def _ocr_paginas(imgs):
    """OCR de uma ou mais páginas (em ordem) lido como um texto só"""
    import shutil
    if not shutil.which('tesseract'):
        raise RuntimeError('Leitura de foto/PDF escaneado indisponível no momento. Envie o PDF original (com texto) da matrícula ou da planta.')
    textos = [_ocr_imagem(i) for i in imgs]
    melhor = None
    for k in range(2):
        t = normalizar_ocr('\n'.join(tx[k] for tx in textos))
        d = ler_texto(t)
        if len(d['vertices']) < 3:
            vt = ler_tabela(t)
            if len(vt) >= 3:
                d['vertices'] = vt
                d['areas'] = [{'vertices': vt, 'area_escrita_m2': d.get('area_escrita_m2')}]
        if melhor is None or len(d['vertices']) > len(melhor['vertices']):
            melhor = d
    melhor['fonte'] = 'leitura automática da imagem (OCR) – confira cada número com o documento'
    melhor['observacoes'] = 'Leitura por OCR: números de foto podem sair trocados (ex.: 8 × 3, 1 × 7). Compare a área calculada com a escrita.'
    return melhor
