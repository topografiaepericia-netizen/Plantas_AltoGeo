"""Georreferenciamento rural – preenchimento da Planilha Eletrônica do SIGEF (modelo 1.4 rc5).

Regras de preenchimento e validação: Manual do SIGEF (sigef.incra.gov.br/documentos/manual/) e
Manual Técnico para Georreferenciamento de Imóveis Rurais – 2ª ed. (Portaria INCRA 2.502/2022).
A tabela de precisão por método × tipo de limite × tipo de vértice é a da própria planilha oficial
(aba parametros_vertice_validacao), copiada para sigef_precisoes.json.

O sistema NÃO altera coordenadas: só converte UTM → geográfica (SIRGAS 2000) quando a entrada vier
em UTM, ordena no sentido exigido e formata como o SIGEF pede.
"""
import json
import math
import os
import re

from pyproj import Transformer
from shapely.geometry import Polygon

from .ods import Planilha

AQUI = os.path.dirname(os.path.abspath(__file__))
MODELO = os.path.join(AQUI, 'sigef_planilha_modelo_1.4_rc5.ods')
PRECISOES = json.load(open(os.path.join(AQUI, 'sigef_precisoes.json')))   # [método, LA|LN|LA7, tipo, precisão]

TIPOS_VERTICE = ('M', 'P', 'V')
LIMITES = ('LA1', 'LA2', 'LA3', 'LA4', 'LA5', 'LA6', 'LA7', 'LN1', 'LN2', 'LN3', 'LN4', 'LN5', 'LN6')
METODOS_PLANILHA = ('PA1 PA2 PA3 PB1 PB2 PG1 PG2 PG3 PG4 PG5 PG6 PG7 PG8 PG9 '
                    'PS1 PS2 PS3 PS4 PT1 PT2 PT3 PT4 PT5 PT6 PT7 PT8').split()
METODOS_SO_MANUAL = ('PT9',)          # previsto no MTGIR 2ª ed. (Estação Livre – M, P), ausente da lista do modelo 1.4 rc5
EXCECOES = {('PS1', 'LA1', 'V'), ('PS2', 'LA1', 'V'), ('PS3', 'LA1', 'V'), ('PS4', 'LA1', 'V')}
NATUREZA_SERVICO = ('Particular', 'Contrato com Administração Pública')
SITUACOES = ('Imóvel Registrado', 'Área Titulada não Registrada', 'Área não Titulada')
NATUREZAS_AREA = ('Assentamento', 'Assentamento Parcela', 'Estrada', 'Ferrovia', 'Floresta Pública', 'Gleba Pública',
                  'Particular', 'Perímetro Urbano', 'Terra Indígena', 'Terreno de Marinha', 'Terreno Marginal',
                  'Território Quilombola', 'Unidade de Conservação')
LINHA_INICIAL = 12            # primeira linha de vértices na aba perimetro_1


# ------------------------------------------------------------------ formatação no padrão do SIGEF
def dms_sigef(v, pos, neg):
    """45 30 25,892 W  (graus minutos segundos com 3 casas, separados por espaço, hemisfério no fim)"""
    h = pos if v >= 0 else neg
    ms = round(abs(v) * 3600 * 1000)               # milésimos de segundo
    g, r = divmod(ms, 3600 * 1000)
    m, s = divmod(r, 60 * 1000)
    return f"{g} {m:02d} {s // 1000:02d},{s % 1000:03d} {h}"


def num(v, casas=2):
    return f"{v:.{casas}f}".replace('.', ',')


def so_digitos(s):
    return re.sub(r'\D', '', str(s or ''))


def formata_doc(doc):
    d = so_digitos(doc)
    if len(d) == 11:
        return f"{d[:3]}.{d[3:6]}.{d[6:9]}-{d[9:]}", 'Física'
    if len(d) == 14:
        return f"{d[:2]}.{d[2:5]}.{d[5:8]}/{d[8:12]}-{d[12:]}", 'Jurídica'
    return None, None


def cpf_ok(d):
    if len(d) != 11 or d == d[0] * 11:
        return False
    for n in (9, 10):
        s = sum(int(d[i]) * (n + 1 - i) for i in range(n))
        if (s * 10 % 11) % 10 != int(d[n]):
            return False
    return True


def cnpj_ok(d):
    if len(d) != 14 or d == d[0] * 14:
        return False
    for n in (12, 13):
        pesos = list(range(n - 7, 1, -1)) + list(range(9, 1, -1))
        s = sum(int(d[i]) * pesos[i] for i in range(n))
        dv = 0 if s % 11 < 2 else 11 - s % 11
        if dv != int(d[n]):
            return False
    return True


# ------------------------------------------------------------------ precisão exigida
def precisao_exigida(metodo, tipo, limites):
    """1ª linha da tabela oficial (na ordem dela) que casa método + tipo + algum dos limites do vértice.
    Devolve (precisão_m | 0 = não se aplica, encontrado)."""
    grupos = {l[:2] for l in limites} | set(limites)
    for m, g, t, p in PRECISOES:
        if m == metodo and t == tipo and g in grupos:
            return p, True
    return None, False


# ------------------------------------------------------------------ área e perímetro no SGL (informativo)
def area_sgl(lonlat_h):
    lon0 = sum(p[0] for p in lonlat_h) / len(lonlat_h)
    lat0 = sum(p[1] for p in lonlat_h) / len(lonlat_h)
    h0 = sum(p[2] for p in lonlat_h) / len(lonlat_h)
    tr = Transformer.from_pipeline(f'+proj=pipeline +step +proj=cart +ellps=GRS80 '
                                   f'+step +proj=topocentric +ellps=GRS80 +lon_0={lon0} +lat_0={lat0} +h_0={h0}')
    xy = [tr.transform(lo, la, h)[:2] for lo, la, h in lonlat_h]
    a = 0.0
    per = 0.0
    for i in range(len(xy)):
        x1, y1 = xy[i]
        x2, y2 = xy[(i + 1) % len(xy)]
        a += x1 * y2 - x2 * y1
        per += math.hypot(x2 - x1, y2 - y1)
    return abs(a) / 2, per


# ------------------------------------------------------------------ processamento
def preparar(vertices, cfg, certificacao=True):
    """vertices: lista de dicts na ordem do levantamento, cada um com
         nome (opcional), codigo (opcional), tipo (M/P/V),
         lat/lon (graus decimais) OU E/N (UTM, com cfg['epsg']),
         h, sigma_n, sigma_e, sigma_h, metodo, limite, cns, matricula, descritivo
       (limite/confrontante = do segmento que sai deste vértice para o próximo).
    certificacao=False (planta rural sem SIGEF): mesmas regras do INCRA, mas o código do credenciado
    e os sigmas passam a ser opcionais (sem credenciado, o vértice fica com o nome do levantamento).
    Devolve (linhas_ordenadas, relatório)."""
    rel = dict(erros=[], avisos=[], conferencias=[])
    if len(vertices) < 3:
        rel['erros'].append('São necessários pelo menos 3 vértices.')
        return [], rel

    # 1) coordenadas geográficas SIRGAS 2000
    tr = None
    pts = []
    for i, v in enumerate(vertices):
        v = dict(v)
        if v.get('lat') is None or v.get('lon') is None:
            if v.get('E') is None or v.get('N') is None or not cfg.get('epsg'):
                rel['erros'].append(f"Vértice {v.get('nome') or i + 1}: sem coordenadas (lat/lon ou E/N com fuso).")
                continue
            tr = tr or Transformer.from_crs(int(cfg['epsg']), 4674, always_xy=True)
            v['lon'], v['lat'] = tr.transform(float(v['E']), float(v['N']))
        pts.append(v)
    if rel['erros']:
        return [], rel

    # 2) sentido horário: segmentos carregam limite/confrontante do vértice de saída
    segs = [{k: pts[i].get(k) for k in ('limite', 'cns', 'matricula', 'descritivo', 'doc')} for i in range(len(pts))]
    area2 = sum(pts[i]['lon'] * pts[(i + 1) % len(pts)]['lat'] - pts[(i + 1) % len(pts)]['lon'] * pts[i]['lat']
                for i in range(len(pts)))
    if area2 > 0:              # anti-horário (lon = x, lat = y) → inverter mantendo cada segmento com seu limite
        n = len(pts)
        ordem = [0] + list(range(n - 1, 0, -1))           # índices originais na nova ordem
        # trecho novo j vai de ordem[j] a ordem[j+1]: é o trecho original que SAI de ordem[j+1]
        segs = [segs[ordem[(j + 1) % n]] for j in range(n)]
        pts = [pts[i] for i in ordem]
        rel['conferencias'].append('Vértices estavam no sentido anti-horário: ordem invertida para horário (limites e confrontantes acompanharam cada trecho).')

    # 3) começar no vértice mais ao norte (empate: o mais a oeste)
    k = max(range(len(pts)), key=lambda i: (round(pts[i]['lat'], 9), -round(pts[i]['lon'], 9)))
    pts = pts[k:] + pts[:k]
    segs = segs[k:] + segs[:k]
    if k:
        rel['conferencias'].append(f"Lista iniciada no vértice mais ao norte ({pts[0].get('nome') or pts[0].get('codigo')}).")

    # 4) códigos INCRA
    cred = str(cfg.get('credenciado', '')).strip().upper()
    if (cred or certificacao) and not re.fullmatch(r'[A-Z0-9]{3,4}', cred):   # 3 caracteres: credenciados antes do SIGEF (MTGIR 1.3.3)
        rel['erros'].append('Código de credenciado INCRA inválido (4 caracteres, ex.: ABCD; 3 para credenciados antigos).')
    prox = {t: int(cfg.get('proximo', {}).get(t, 1)) for t in TIPOS_VERTICE}
    dig = int(cfg.get('digitos', 4))
    for v in pts:
        t = str(v.get('tipo', '')).upper()
        v['tipo'] = t
        if t == 'O' and v.get('codigo'):
            rel['avisos'].append(f"{v['codigo']}: vértice tipo O (norma antiga) mantido – só vale para vértice já certificado do vizinho.")
            continue
        if t not in TIPOS_VERTICE:
            rel['erros'].append(f"Vértice {v.get('nome')}: tipo '{t}' inválido (use M, P ou V).")
            continue
        if not v.get('codigo'):
            if cred:
                v['codigo'] = f"{cred}-{t}-{prox[t]:0{dig}d}"
                prox[t] += 1
            else:                                    # sem credenciado (planta sem certificação): nome do levantamento
                v['codigo'] = str(v.get('nome') or '').strip().upper()
    codigos = [v.get('codigo') for v in pts]
    for c in codigos:
        if not c:
            rel['erros'].append('Vértice sem nome/código.')
        elif not cred and not certificacao:
            pass
        elif not re.fullmatch(r'[A-Z0-9]{3,4}-[MPVO]-[A-Z0-9]+', c):   # O: vértice antigo de imóvel já certificado
            rel['erros'].append(f'Código de vértice fora do padrão: {c}')
        elif c and cred and not c.startswith(cred + '-'):
            rel['avisos'].append(f'{c}: código de outro credenciado, mantido como veio. Só use para vértice já certificado '
                                 'de imóvel vizinho, com as mesmas coordenadas que estão no SIGEF.')
    dup = {c for c in codigos if c and codigos.count(c) > 1}
    if dup:
        rel['erros'].append('Códigos de vértice repetidos: ' + ', '.join(sorted(dup)))

    # 5) por vértice: método, limite, precisão, confrontante
    n = len(pts)
    for i, v in enumerate(pts):
        nome = v.get('codigo') or v.get('nome')
        met = str(v.get('metodo', '')).upper().strip()
        v['metodo'] = met
        lim = str(segs[i].get('limite') or '').upper().strip()
        segs[i]['limite'] = lim
        lim_ant = str(segs[i - 1].get('limite') or '').upper().strip()
        if met in METODOS_SO_MANUAL:
            rel['avisos'].append(f'{nome}: método {met} consta do Manual Técnico 2ª ed. mas não da lista da planilha modelo 1.4 rc5 – confirmar aceitação no SIGEF.')
        elif met not in METODOS_PLANILHA:
            rel['erros'].append(f'{nome}: método de posicionamento "{met}" inválido.')
        if lim not in LIMITES:
            rel['erros'].append(f'{nome}: tipo de limite "{lim}" inválido.')
        faltam = [c for c in (('sigma_n', 'sigma_e', 'sigma_h', 'h') if certificacao else ('h',)) if v.get(c) in (None, '')]
        if faltam:
            rel['erros'].append(f'{nome}: falta ' + ', '.join(c.replace('_', ' ') for c in faltam) +
                                ('.' if 'h' not in faltam else ' (altitude elipsoidal – área e distâncias do INCRA são calculadas com ela).'))
            continue
        if v.get('sigma_n') in (None, '') or v.get('sigma_e') in (None, ''):
            v['sigma_p'] = None
            cns, mat, desc = (str(segs[i].get(k) or '').strip() for k in ('cns', 'matricula', 'descritivo'))
            if mat and not cns:
                rel['erros'].append(f'{nome}: matrícula do confrontante sem CNS (o SIGEF exige CNS junto).')
            if not (cns or desc):
                rel['erros'].append(f'{nome}: confrontante vazio – informe matrícula + CNS ou o nome (com CPF/CNPJ).')
            segs[i]['cns'], segs[i]['matricula'], segs[i]['descritivo'] = cns, mat, desc
            continue
        sp = math.hypot(float(v['sigma_n']), float(v['sigma_e']))
        v['sigma_p'] = sp
        if met in METODOS_PLANILHA and v['tipo'] != 'O':
            exig, ok = precisao_exigida(met, v['tipo'], [lim, lim_ant])
            if not ok and (met, lim, v['tipo']) not in EXCECOES:
                rel['erros'].append(f'{nome}: combinação método {met} × limite {lim} × vértice {v["tipo"]} não é aceita pelo SIGEF.')
            elif exig:
                v['precisao_exigida'] = exig
                if sp > exig + 1e-9:
                    rel['erros'].append(f'{nome}: precisão posicional {num(sp)} m acima do limite de {num(exig)} m '
                                        f'({met}, {lim}, tipo {v["tipo"]}).')
        cns, mat, desc = (str(segs[i].get(k) or '').strip() for k in ('cns', 'matricula', 'descritivo'))
        if mat and not cns:
            rel['erros'].append(f'{nome}: matrícula do confrontante sem CNS (o SIGEF exige CNS junto).')
        if cns and not re.fullmatch(r'\d{2}\.\d{3}-\d', cns):
            rel['avisos'].append(f'{nome}: CNS "{cns}" fora do formato recomendado 00.000-0.')
        if not (cns or desc):
            rel['erros'].append(f'{nome}: confrontante vazio – informe matrícula + CNS ou o nome (com CPF/CNPJ).')
        segs[i]['cns'], segs[i]['matricula'], segs[i]['descritivo'] = cns, mat, desc

    # 6) geometria
    poly = Polygon([(v['lon'], v['lat']) for v in pts])
    if not poly.is_valid:
        rel['erros'].append('Perímetro com geometria inválida (lados se cruzam ou vértices repetidos).')
    if not rel['erros']:
        a, p = area_sgl([(v['lon'], v['lat'], float(v['h'])) for v in pts])
        rel['area_sgl'], rel['perimetro_sgl'] = a, p
        rel['conferencias'].append(f'Área no SGL {num(a)} m² ({num(a / 10000, 4)} ha) – perímetro {num(p)} m. '
                                   'Valores informativos: os oficiais são os calculados pelo SIGEF.')
    for v, s in zip(pts, segs):
        v.update(s)
    return pts, rel


def gerar(vertices, cfg, destino):
    """gera a planilha ODS pronta para o SIGEF. Devolve o relatório (com 'pendencias')."""
    linhas, rel = preparar(vertices, cfg)
    rel['pendencias'] = []
    idn = cfg.get('identificacao', {})
    nat = idn.get('natureza_servico', 'Particular')
    sit = idn.get('situacao', 'Imóvel Registrado')
    nar = idn.get('natureza_area', 'Particular')
    for valor, lista, rot in ((nat, NATUREZA_SERVICO, 'Natureza do serviço'), (sit, SITUACOES, 'Situação'),
                              (nar, NATUREZAS_AREA, 'Natureza da área')):
        if valor not in lista:
            rel['erros'].append(f'{rot} inválida: {valor}')
    if sit == 'Área não Titulada':
        rel['avisos'].append('Área não titulada não pode ser certificada no SIGEF (Manual do SIGEF).')
    doc, pessoa = formata_doc(idn.get('cpf_cnpj'))
    d = so_digitos(idn.get('cpf_cnpj'))
    if not doc or not (cpf_ok(d) if len(d) == 11 else cnpj_ok(d)):
        rel['erros'].append('CPF/CNPJ do detentor inválido.')
    if not str(idn.get('nome', '')).strip():
        rel['erros'].append('Nome do detentor não informado.')
    if sit in SITUACOES[:2] and not idn.get('codigo_sncr'):
        rel['erros'].append('Código do imóvel (SNCR/INCRA, do CCIR) é obrigatório para imóvel registrado ou titulado.')
    if sit == 'Imóvel Registrado' and not (idn.get('cns') and idn.get('matricula')):
        rel['erros'].append('Imóvel registrado: informe CNS do cartório e matrícula(s).')
    if rel['erros']:
        return rel

    pl = Planilha(cfg.get('modelo', MODELO))
    w = pl.escrever
    w('identificacao', 'B2', nat)
    w('identificacao', 'B5', pessoa)
    w('identificacao', 'B6', idn['nome'].strip())
    w('identificacao', 'B7', doc)
    w('identificacao', 'B10', idn.get('denominacao') or 'Imóvel')
    w('identificacao', 'B11', sit)
    w('identificacao', 'B12', nar)
    if idn.get('codigo_sncr'):
        w('identificacao', 'B13', str(idn['codigo_sncr']).strip())
    if idn.get('cns'):
        w('identificacao', 'B14', str(idn['cns']).strip())
    if idn.get('matricula'):
        w('identificacao', 'B15', ','.join(so_digitos(m) or m for m in re.split(r'[;,\s]+', str(idn['matricula'])) if m))
    rel['pendencias'].append('Município: abrir a planilha no LibreOffice com a extensão SIGEF e usar "Adicionar Município" '
                             f"({idn.get('municipio') or 'informar'}) – o município tem de ser igual ao do CCIR.")
    par = cfg.get('parcela', {})
    w('perimetro_1', 'B3', par.get('denominacao') or 'Parte 1')
    w('perimetro_1', 'B4', f"{int(par.get('numero', 1)):03d}")
    w('perimetro_1', 'B5', par.get('lado', 'Externo'))
    w('perimetro_1', 'B9', 'Geográfica')
    for i, v in enumerate(linhas):
        r = LINHA_INICIAL + i
        w('perimetro_1', f'A{r}', v['codigo'])
        w('perimetro_1', f'B{r}', dms_sigef(v['lon'], 'E', 'W'))
        w('perimetro_1', f'C{r}', num(float(v['sigma_e'])))
        w('perimetro_1', f'D{r}', dms_sigef(v['lat'], 'N', 'S'))
        w('perimetro_1', f'E{r}', num(float(v['sigma_n'])))
        w('perimetro_1', f'F{r}', num(float(v['h'])))
        w('perimetro_1', f'G{r}', num(float(v['sigma_h'])))
        w('perimetro_1', f'H{r}', v['metodo'])
        w('perimetro_1', f'I{r}', v['limite'])
        if v['cns']:
            w('perimetro_1', f'J{r}', v['cns'])
        if v['matricula']:
            w('perimetro_1', f'K{r}', v['matricula'])
        if v['descritivo']:
            w('perimetro_1', f'L{r}', v['descritivo'] + (f" – {v['doc']}" if v.get('doc') else ''))
    pl.salvar(destino)
    rel['vertices'] = [{k: v.get(k) for k in ('codigo', 'nome', 'tipo', 'lat', 'lon', 'h', 'sigma_p', 'precisao_exigida',
                                               'metodo', 'limite')} for v in linhas]
    rel['conferencias'].append(f'{len(linhas)} vértices gravados na aba perimetro_1 a partir da linha {LINHA_INICIAL}, '
                               'coordenadas geográficas SIRGAS 2000 em graus-minutos-segundos (3 casas), sigmas e h com 2 casas.')
    return rel


# ------------------------------------------------------------------ entrada: CSV de vértices (modelo Geoprancha)
COLUNAS = {
    'nome': ('nome', 'vertice', 'vértice', 'ponto', 'id'),
    'codigo': ('codigo', 'código', 'codigo_incra', 'código incra'),
    'tipo': ('tipo', 'tipo_vertice', 'tipo vértice'),
    'E': ('e', 'este', 'x', 'e (x)'), 'N': ('n', 'norte', 'y', 'n (y)'),
    'lat': ('lat', 'latitude'), 'lon': ('lon', 'long', 'longitude'),
    'h': ('h', 'altitude', 'alt', 'h elipsoidal', 'altura elipsoidal'),
    'sigma_e': ('sigma_e', 'sigma e', 'sigma_lon', 'sigma long', 'σe', 'σlon', 'sd e', 'desvio e'),
    'sigma_n': ('sigma_n', 'sigma n', 'sigma_lat', 'sigma lat', 'σn', 'σlat', 'sd n', 'desvio n'),
    'sigma_h': ('sigma_h', 'sigma h', 'σh', 'sd h', 'desvio h'),
    'metodo': ('metodo', 'método', 'metodo_posicionamento', 'método posicionamento'),
    'limite': ('limite', 'tipo_limite', 'tipo limite'),
    'cns': ('cns', 'cns_confrontante'), 'matricula': ('matricula', 'matrícula', 'matricula_confrontante'),
    'descritivo': ('descritivo', 'confrontante', 'descricao', 'descrição'),
    'doc': ('doc', 'cpf_cnpj', 'cpf/cnpj', 'cpf', 'cnpj', 'documento'),
}
MODELO_CSV = ('nome;tipo;E;N;h;sigma_e;sigma_n;sigma_h;metodo;limite;cns;matricula;confrontante;doc\n'
              'V1;M;700000,000;6990000,000;38,50;0,03;0,02;0,05;PG6;LA1;10.123-4;1234;JOÃO DA SILVA;\n'
              'V2;P;700420,000;6990010,000;37,50;0,03;0,02;0,05;PG6;LA3;;;Estrada Geral;\n'
              'V3;P;700410,000;6989700,000;36,50;0,03;0,02;0,05;PG4;LN1;;;MARIA SOUZA;CPF 000.000.000-00\n')


def _num_txt(t):
    t = str(t).strip().replace(' ', '')
    if not t:
        return None
    if ',' in t and '.' in t:
        t = t.replace('.', '').replace(',', '.') if t.rfind(',') > t.rfind('.') else t.replace(',', '')
    else:
        t = t.replace(',', '.')
    return float(t)


def _angulo(t):
    """graus decimais ou GMS (27 11 25,302 S / -27°11'25.302" / 48:40:41.7W). Sul e Oeste negativos."""
    s = str(t).strip().upper().replace('″', '"').replace('′', "'").replace('º', '°')
    if not s:
        return None
    neg = s.startswith('-') or s.endswith(('S', 'W', 'O'))
    s = re.sub(r'[NSEWLO]$', '', s).strip().lstrip('+-')
    partes = [p for p in re.split(r'[°\'":\s]+', s) if p]
    if len(partes) == 1:
        v = abs(_num_txt(partes[0]))
    elif len(partes) in (2, 3):
        g, m = float(partes[0]), float(partes[1].replace(',', '.'))
        sg = _num_txt(partes[2]) if len(partes) == 3 else 0.0
        if m >= 60 or sg >= 60:
            raise ValueError(f'minutos/segundos inválidos em "{t}"')
        v = g + m / 60 + sg / 3600
    else:
        raise ValueError(f'ângulo não reconhecido: "{t}"')
    return -v if neg else v


def ler_csv(texto, certificacao=True):
    """lê o CSV de vértices (cabeçalho obrigatório; separador ; tab ou ,). Devolve (vertices, avisos).
    Não arredonda nem altera nenhum valor: só converte o texto em número."""
    linhas = [l for l in texto.replace('\r\n', '\n').replace('\r', '\n').split('\n') if l.strip() and not l.lstrip().startswith('#')]
    if len(linhas) < 2:
        raise ValueError('arquivo sem vértices (precisa de cabeçalho + uma linha por vértice)')
    cab = linhas[0].lstrip('﻿')
    sep = ';' if ';' in cab else '\t' if '\t' in cab else ','
    nomes = [c.strip().strip('"').lower() for c in cab.split(sep)]
    mapa = {}
    for i, c in enumerate(nomes):
        for k, alts in COLUNAS.items():
            if c in alts and k not in mapa:
                mapa[k] = i
    avisos = [f'Coluna "{nomes[i]}" ignorada.' for i in range(len(nomes)) if i not in mapa.values() and nomes[i]]
    tem_utm, tem_geo = {'E', 'N'} <= mapa.keys(), {'lat', 'lon'} <= mapa.keys()
    if not (tem_utm or tem_geo):
        raise ValueError('cabeçalho sem coordenadas: use as colunas E;N (UTM) ou lat;lon (geográficas)')
    for k in ('tipo', 'h', 'sigma_e', 'sigma_n', 'sigma_h', 'metodo', 'limite') if certificacao else ('tipo', 'h', 'metodo', 'limite'):
        if k not in mapa and not (k == 'tipo' and 'codigo' in mapa):
            raise ValueError(f'falta a coluna "{k}" no cabeçalho')
    vs = []
    for nl, l in enumerate(linhas[1:], start=2):
        cel = [c.strip().strip('"') for c in l.split(sep)]
        g = lambda k: cel[mapa[k]] if k in mapa and mapa[k] < len(cel) else ''
        try:
            v = {'nome': g('nome') or f'L{nl}', 'codigo': g('codigo').upper(), 'tipo': g('tipo').upper(),
                 'metodo': g('metodo').upper(), 'limite': g('limite').upper(),
                 'cns': g('cns'), 'matricula': g('matricula'), 'descritivo': g('descritivo'), 'doc': g('doc')}
            if not v['tipo'] and re.fullmatch(r'[A-Z0-9]{3,4}-[MPVO]-[A-Z0-9]+', v['codigo']):
                v['tipo'] = v['codigo'].split('-')[1]
            for k in ('h', 'sigma_e', 'sigma_n', 'sigma_h'):
                v[k] = _num_txt(g(k)) if g(k) else None
            if tem_geo and g('lat') and g('lon'):
                v['lat'], v['lon'] = _angulo(g('lat')), _angulo(g('lon'))
            elif tem_utm:
                v['E'], v['N'] = _num_txt(g('E')), _num_txt(g('N'))
        except ValueError as e:
            raise ValueError(f'linha {nl}: {e}')
        vs.append(v)
    return vs, avisos
