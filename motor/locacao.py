"""Encaixe de projeto para locação de obra – Gerador de Plantas ALTO GEO.

Fluxo:
  1. ler_projeto(dxf)        – lê o DXF do arquiteto/estrutural e lista as camadas, com sugestão do que é cada uma
  2. detectar_sistema()      – coordenadas do projeto em UTM ou locais
  3. encaixar()              – encaixe rígido (rotação + translação, SEM escala) do projeto sobre o levantamento,
                               pelas referências escolhidas (meio-fio recomendado, ou muros existentes; divisa opcional)
  4. elementos()             – pilares (centro), estacas, eixos/gabarito, cantos da edificação, lamelas (diafragma)
  5. exportar_*()            – DXF em UTM, arquivo de pontos para a estação/controladora, relatório

Regras: nada é ajustado "no olho". O resíduo de cada ponto de referência é mostrado. Se as referências não
determinam o encaixe (ex.: só um meio-fio reto – a posição ao longo da rua fica livre), o sistema NÃO chuta:
pede uma segunda referência.
"""
import math
import re
from collections import Counter, defaultdict

import io
import unicodedata
import ezdxf
import numpy as np
from shapely.geometry import LineString, MultiLineString, Point, Polygon
from shapely.ops import nearest_points

TIPOS = ('meio_fio', 'muro', 'divisa', 'pilar', 'bloco', 'estaca', 'eixo', 'lamela', 'cantos', 'outro')
ROTULO = {'meio_fio': 'Meio-fio', 'muro': 'Muro existente', 'divisa': 'Divisa / terreno', 'pilar': 'Pilares',
          'bloco': 'Blocos de fundação', 'estaca': 'Estacas', 'eixo': 'Eixos / gabarito', 'lamela': 'Lamelas (diafragma)', 'cantos': 'Cantos da edificação',
          'outro': 'Outro (não locar)'}
PREFIXO = {'pilar': 'P', 'bloco': 'B', 'estaca': 'E', 'eixo': 'EX', 'lamela': 'L', 'cantos': 'C'}
PADROES = [('meio_fio', r'meio.?fio|\bmf\b|guia|sarjeta|meiofio'), ('muro', r'muro'), ('lamela', r'lamela|diafragma'),
           ('bloco', r'bloco|sapata|cabe[cç]a'), ('estaca', r'estaca|stake|funda[cç]'), ('pilar', r'pilar|pilares|\bpil\b|column'),
           ('eixo', r'eixo|axis|gabarito|\beix\b'), ('divisa', r'divisa|terreno|lote|limite'),
           ('cantos', r'proje[cç]|contorno|parede|alvenaria|edifica|obra|t[eé]rreo')]


def sugerir(camada):
    c = camada.lower()
    for t, rx in PADROES:
        if re.search(rx, c):
            return t
    return 'outro'


# ================================================================== leitura do projeto
def _geoms(e):
    """devolve lista de ('pt'|'lin'|'pol'|'circ', dados) para uma entidade"""
    t = e.dxftype()
    try:
        if t == 'LINE':
            return [('lin', [(e.dxf.start.x, e.dxf.start.y), (e.dxf.end.x, e.dxf.end.y)])]
        if t == 'LWPOLYLINE':
            pts = [(p[0], p[1]) for p in e.get_points('xy')]
            return [('pol' if e.closed and len(pts) >= 3 else 'lin', pts)] if len(pts) >= 2 else []
        if t == 'POLYLINE':
            pts = [(v.dxf.location.x, v.dxf.location.y) for v in e.vertices if not (v.dxf.flags & 16)]
            return [('pol' if e.is_closed and len(pts) >= 3 else 'lin', pts)] if len(pts) >= 2 else []
        if t == 'CIRCLE':
            return [('circ', ((e.dxf.center.x, e.dxf.center.y), e.dxf.radius))]
        if t == 'ARC':
            c, r = (e.dxf.center.x, e.dxf.center.y), e.dxf.radius
            a0, a1 = math.radians(e.dxf.start_angle), math.radians(e.dxf.end_angle)
            if a1 < a0:
                a1 += 2 * math.pi
            n = max(4, int((a1 - a0) / math.radians(5)))
            return [('lin', [(c[0] + r * math.cos(a0 + (a1 - a0) * k / n), c[1] + r * math.sin(a0 + (a1 - a0) * k / n)) for k in range(n + 1)])]
        if t == 'POINT':
            return [('pt', (e.dxf.location.x, e.dxf.location.y))]
        if t == 'INSERT':
            return [('pt', (e.dxf.insert.x, e.dxf.insert.y))]
    except Exception:                                # noqa: BLE001
        return []
    return []


def ler_projeto(caminho):
    doc = ezdxf.readfile(caminho)
    msp = doc.modelspace()
    camadas = defaultdict(list)
    for e in msp:
        for g in _geoms(e):
            camadas[e.dxf.layer].append(g)
    resumo = []
    for nome, gs in sorted(camadas.items()):
        cnt = Counter(g[0] for g in gs)
        resumo.append(dict(camada=nome, sugestao=sugerir(nome), n=len(gs),
                           tipos={'pontos/blocos': cnt['pt'], 'linhas': cnt['lin'], 'polígonos fechados': cnt['pol'], 'círculos': cnt['circ']}))
    unidade = doc.header.get('$INSUNITS', 0)
    return dict(camadas=dict(camadas), resumo=resumo, unidade=unidade)


def detectar_sistema(proj):
    xs, ys = [], []
    for gs in proj['camadas'].values():
        for k, d in gs:
            pts = [d] if k == 'pt' else [d[0]] if k == 'circ' else d
            for x, y in pts:
                xs.append(x); ys.append(y)
    if not xs:
        return 'vazio'
    xs, ys = np.array(xs), np.array(ys)
    utm = np.all((xs > 100_000) & (xs < 900_000)) and np.all((ys > 1_000_000) & (ys < 10_000_000))
    return 'UTM' if utm else 'local'


# ================================================================== referência e elementos
def geometria_ref(proj, camadas):
    linhas = []
    for c in camadas:
        for k, d in proj['camadas'].get(c, []):
            if k == 'lin':
                linhas.append(LineString(d))
            elif k == 'pol':
                linhas.append(LineString(list(d) + [d[0]]))
            elif k == 'circ':
                (cx, cy), r = d
                linhas.append(LineString([(cx + r * math.cos(a), cy + r * math.sin(a)) for a in np.linspace(0, 2 * math.pi, 37)]))
    return MultiLineString(linhas) if linhas else None


def _orientacao(poly):
    """ângulo (0–90°) do lado maior do retângulo mínimo do pilar/bloco e os 4 pontos médios das faces"""
    r = Polygon(poly).minimum_rotated_rectangle
    c = list(r.exterior.coords)[:4]
    lados = [(c[i], c[(i + 1) % 4]) for i in range(4)]
    comp = [math.dist(a, b) for a, b in lados]
    k = int(np.argmax(comp))
    a, b = lados[k]
    ang = math.degrees(math.atan2(b[1] - a[1], b[0] - a[0])) % 90.0
    meios = [((p[0] + q[0]) / 2, (p[1] + q[1]) / 2) for p, q in lados]
    return ang, meios, comp


def _dif90(a, b):
    d = abs(a - b) % 90.0
    return min(d, 90.0 - d)


def elementos(proj, mapa, tol_esquadro=0.5):
    """mapa: {camada: tipo}. Devolve (pontos a locar no sistema do projeto, avisos).
    Pilares/blocos: centro + eixos próprios (pontos médios das 4 faces). Se o pilar/bloco estiver
    girado em relação à malha da obra (> tol_esquadro graus), é marcado como ROTACIONADO: locar pela
    linha de referência dele (pontos A–B no eixo maior, C–D no eixo menor)."""
    out = defaultdict(list)
    orient = []
    for camada, tipo in mapa.items():
        if tipo not in PREFIXO:
            continue
        for k, d in proj['camadas'].get(camada, []):
            if tipo in ('pilar', 'bloco', 'estaca'):
                if k == 'circ':
                    out[tipo].append(dict(c=d[0], camada=camada))
                elif k == 'pt':
                    out[tipo].append(dict(c=d, camada=camada))
                elif k == 'pol':
                    cc = Polygon(d).centroid
                    item = dict(c=(cc.x, cc.y), camada=camada)
                    if tipo in ('pilar', 'bloco'):
                        ang, meios, comp = _orientacao(d)
                        item.update(ang=ang, meios=meios, comp=comp)
                        orient.append(ang)
                    out[tipo].append(item)
            elif tipo == 'eixo':
                if k in ('lin', 'pol'):
                    a_ = math.degrees(math.atan2(d[-1][1] - d[0][1], d[-1][0] - d[0][0])) % 90.0
                    out['eixo_obj'].append(dict(p0=d[0], p1=d[-1], ang=a_))
                    orient.append(a_)
            elif tipo == 'lamela':
                if k == 'pol':
                    ang, meios, comp = _orientacao(d)
                    out['lamela_obj'].append(dict(cantos=list(d), ang=ang, meios=meios, comp=comp))
                elif k == 'lin':
                    a_ = math.degrees(math.atan2(d[-1][1] - d[0][1], d[-1][0] - d[0][0])) % 90.0
                    out['lamela_obj'].append(dict(linha=list(d), ang=a_))
            elif tipo == 'cantos':
                if k in ('lin', 'pol'):
                    out[tipo] += [dict(c=p, desc='canto') for p in d]
    # direção da malha da obra: a mais frequente entre eixos e pilares (moda em passos de 0,1°)
    malha = None
    if orient:
        h = Counter(round(a, 1) % 90.0 for a in orient)
        malha = h.most_common(1)[0][0]
    pts, avisos = [], []
    # eixos: cada eixo é uma linha de referência (pontas A e B); fora do esquadro -> aviso
    for i, ex in enumerate(out.get('eixo_obj', []), 1):
        pid = f'EX-{i:02d}'
        desvio = _dif90(ex['ang'], malha) if malha is not None else 0.0
        rot = desvio > tol_esquadro
        if rot:
            avisos.append(f"{pid} (eixo) FORA DO ESQUADRO {str(round(desvio, 2)).replace('.', ',')}° em relação à malha da obra – locar pela linha {pid}-A/{pid}-B.")
        for suf, (x, y) in (('A', ex['p0']), ('B', ex['p1'])):
            pts.append(dict(id=f'{pid}-{suf}', tipo='eixo', x=x, y=y, desc=f'ponta do eixo {pid}', rotacionado=rot, desvio=desvio))
    # lamelas (diafragma): cantos + linha de referência do eixo da lamela; na diagonal -> aviso
    for i, lm in enumerate(out.get('lamela_obj', []), 1):
        pid = f'L-{i:02d}'
        desvio = _dif90(lm['ang'], malha) if malha is not None else 0.0
        rot = desvio > tol_esquadro
        if rot:
            avisos.append(f"{pid} (lamela) NA DIAGONAL {str(round(desvio, 2)).replace('.', ',')}° em relação à malha da obra: não está no alinhamento X nem no Y – "
                          f"locar por linha de referência entre os pontos {pid}-A e {pid}-B (eixo da lamela), não por X/Y.")
        if 'cantos' in lm:
            for j, (x, y) in enumerate(lm['cantos'], 1):
                pts.append(dict(id=f'{pid}-{j}', tipo='lamela', x=x, y=y, desc=f'canto da lamela {pid}', rotacionado=rot, desvio=desvio))
            m, cp = lm['meios'], lm['comp']
            curtos = (0, 2) if cp[0] + cp[2] <= cp[1] + cp[3] else (1, 3)
            for suf, (x, y) in zip('AB', (m[curtos[0]], m[curtos[1]])):
                pts.append(dict(id=f'{pid}-{suf}', tipo='lamela', x=x, y=y, desc=f'linha de referência (eixo) da lamela {pid}', rotacionado=rot, desvio=desvio))
        else:
            for suf, (x, y) in zip('AB', (lm['linha'][0], lm['linha'][-1])):
                pts.append(dict(id=f'{pid}-{suf}', tipo='lamela', x=x, y=y, desc=f'linha de referência da lamela {pid}', rotacionado=rot, desvio=desvio))
    for tipo in ('cantos', 'pilar', 'bloco', 'estaca'):
        vistos = []
        for it in out.get(tipo, []):
            x, y = it['c']
            if any(math.hypot(x - a['c'][0], y - a['c'][1]) < 0.005 for a in vistos):    # repetidos (< 5 mm)
                continue
            vistos.append(it)
        for i, it in enumerate(vistos, 1):
            pid = f'{PREFIXO[tipo]}-{i:02d}'
            base = dict(id=pid, tipo=tipo, x=it['c'][0], y=it['c'][1], desc={'pilar': 'centro do pilar', 'bloco': 'centro do bloco',
                        'estaca': 'centro da estaca'}.get(tipo, it.get('desc', '')))
            if 'ang' in it:
                desvio = _dif90(it['ang'], malha) if malha is not None else 0.0
                rot = desvio > tol_esquadro
                base.update(rotacionado=rot, desvio=desvio)
                if rot:
                    avisos.append(f"{pid} ({'pilar' if tipo == 'pilar' else 'bloco'}) ROTACIONADO {str(round(desvio, 2)).replace('.', ',')}° em relação à malha da obra: "
                                  f"não está nas linhas X/Y – locar pela linha de referência {pid}-A/{pid}-B (eixo maior) e {pid}-C/{pid}-D (eixo menor).")
                pts.append(base)
                m = it['meios']
                curtos = (0, 2) if it['comp'][0] + it['comp'][2] <= it['comp'][1] + it['comp'][3] else (1, 3)
                longos = (1, 3) if curtos == (0, 2) else (0, 2)
                eixo_maior = (m[curtos[0]], m[curtos[1]])        # meios das faces curtas ficam no eixo maior
                eixo_menor = (m[longos[0]], m[longos[1]])
                for suf, (px, py), dsc in (('A', eixo_maior[0], 'eixo maior'), ('B', eixo_maior[1], 'eixo maior'),
                                          ('C', eixo_menor[0], 'eixo menor'), ('D', eixo_menor[1], 'eixo menor')):
                    pts.append(dict(id=f'{pid}-{suf}', tipo=tipo, x=px, y=py, desc=f'{dsc} (face) – {pid}', rotacionado=rot, desvio=desvio))
            else:
                pts.append(base)
    return pts, avisos, malha


# ================================================================== encaixe rígido (ICP ponto-a-linha, sem escala)
def _kabsch(P, Q):
    """rotação + translação que leva P em Q (mínimos quadrados, sem escala)"""
    cp, cq = P.mean(0), Q.mean(0)
    H = (P - cp).T @ (Q - cq)
    U, _, Vt = np.linalg.svd(H)
    R = Vt.T @ U.T
    if np.linalg.det(R) < 0:
        Vt[1] *= -1
        R = Vt.T @ U.T
    return R, cq - R @ cp


def _mais_proximos(G, P):
    Q, N = [], []
    for x, y in P:
        p = Point(x, y)
        q = nearest_points(G, p)[0]
        Q.append((q.x, q.y))
        # direção do trecho mais próximo (para a normal)
        seg = min(G.geoms, key=lambda g: g.distance(p))
        s = seg.project(q)
        a = seg.interpolate(max(0, s - 0.05)); b = seg.interpolate(min(seg.length, s + 0.05))
        d = np.array([b.x - a.x, b.y - a.y]); n = np.linalg.norm(d)
        N.append(np.array([-d[1], d[0]]) / n if n > 0 else np.array([0.0, 0.0]))
    return np.array(Q), np.array(N)


def encaixar(refs, ancoras=(), sistema='local', max_iter=400):
    """refs: lista de (geometria do projeto: MultiLineString, pontos de campo: [(E,N)], nome).
    ancoras: lista de ((x,y) projeto, (E,N) campo) – opcional, ponto conhecido.
    Devolve dict com R, t (projeto -> UTM), resíduos e conferência de determinação."""
    campo = np.array([p for _, pts, _ in refs for p in pts], dtype=float)
    if len(campo) + len(ancoras) < 2:
        return dict(ok=False, erro='São necessários pelo menos 2 pontos de campo na referência.')
    Gall = MultiLineString([l for g, _, _ in refs for l in g.geoms])
    gc = np.array(Gall.centroid.coords[0])
    cc = campo.mean(0)

    def custo(R, t):        # R,t levam CAMPO -> PROJETO
        P = campo @ R.T + t
        res = []
        for (g, pts, _), blk in zip(refs, _blocos(refs)):
            for i in blk:
                res.append(g.distance(Point(P[i])))
        for (xy, en) in ancoras:
            res.append(np.linalg.norm(np.array(en) @ R.T + t - np.array(xy)))
        return np.sqrt(np.mean(np.square(res))), res

    def icp(R, t):
        for _ in range(max_iter):
            P = campo @ R.T + t
            Q = np.zeros_like(P)
            for (g, pts, _), blk in zip(refs, _blocos(refs)):
                q, _ = _mais_proximos(g, P[blk])
                Q[blk] = q
            A, B = campo, Q
            if ancoras:
                A = np.vstack([A] + [np.array(en)[None] for _, en in ancoras] * 5)
                B = np.vstack([B] + [np.array(xy)[None] for xy, _ in ancoras] * 5)
            R2, t2 = _kabsch(A, B)
            if np.allclose(R2, R, atol=1e-14) and np.allclose(t2, t, atol=1e-11):
                break
            R, t = R2, t2
        return R, t

    candidatos = []
    if sistema == 'UTM':
        candidatos.append((np.eye(2), np.zeros(2)))
    for ang in range(0, 360, 15):
        a = math.radians(ang)
        R0 = np.array([[math.cos(a), -math.sin(a)], [math.sin(a), math.cos(a)]])
        candidatos.append((R0, gc - R0 @ cc))
    melhor = None
    for R0, t0 in candidatos:
        R, t = icp(R0, t0)
        rms, res = custo(R, t)
        if melhor is None or rms < melhor[0] - 1e-9:
            melhor = (rms, R, t, res)
    rms, R, t, res = melhor
    # refinamento ponto-a-linha (Gauss-Newton em θ, tx, ty) – o ponto pode deslizar ao longo da linha
    th = math.atan2(R[1, 0], R[0, 0])
    for _ in range(60):
        Rm = np.array([[math.cos(th), -math.sin(th)], [math.sin(th), math.cos(th)]])
        dR = np.array([[-math.sin(th), -math.cos(th)], [math.cos(th), -math.sin(th)]])
        Pp = campo @ Rm.T + t
        A, b = [], []
        for (g, pts, _), blk in zip(refs, _blocos(refs)):
            q, n = _mais_proximos(g, Pp[blk])
            for i, qi, ni in zip(blk, q, n):
                A.append([ni @ (dR @ campo[i]), ni[0], ni[1]]); b.append(-(ni @ (Pp[i] - qi)))
        for xy, en in ancoras:
            en = np.array(en); r_ = Rm @ en + t - np.array(xy); dd = dR @ en
            A += [[dd[0], 1, 0], [dd[1], 0, 1]]; b += [-r_[0], -r_[1]]
        dx, *_ = np.linalg.lstsq(np.array(A), np.array(b), rcond=None)
        th += dx[0]; t = t + dx[1:]
        if np.max(np.abs(dx)) < 1e-12:
            break
    R = np.array([[math.cos(th), -math.sin(th)], [math.sin(th), math.cos(th)]])
    rms, res = custo(R, t)
    # determinação: as normais dos trechos usados têm de cobrir duas direções
    P = campo @ R.T + t
    Ns = []
    for (g, pts, _), blk in zip(refs, _blocos(refs)):
        _, n = _mais_proximos(g, P[blk])
        Ns += list(n)
    M = sum(np.outer(n, n) for n in Ns) if Ns else np.zeros((2, 2))
    ev = np.linalg.eigvalsh(M)
    determinado = bool(ancoras) or (ev[-1] > 0 and ev[0] / ev[-1] > 0.03)
    # inversa: PROJETO -> UTM
    Ri = R.T
    ti = -Ri @ t
    rot = math.degrees(math.atan2(Ri[1, 0], Ri[0, 0]))
    det = []
    nomes = [nm for _, pts, nm in refs for _ in pts]
    for k, (en, r) in enumerate(zip(campo, res[:len(campo)])):
        det.append(dict(ref=nomes[k], E=en[0], N=en[1], residuo=r))
    return dict(ok=True, R=Ri.tolist(), t=ti.tolist(), rotacao=rot, rms=rms, max=max(res) if res else 0.0, detalhe=det,
                determinado=determinado, razao=float(ev[0] / ev[-1]) if ev[-1] > 0 else 0.0)


def _blocos(refs):
    i = 0
    out = []
    for _, pts, _ in refs:
        out.append(list(range(i, i + len(pts))))
        i += len(pts)
    return out


def aplicar(enc, x, y):
    R, t = np.array(enc['R']), np.array(enc['t'])
    e, n = R @ np.array([x, y]) + t
    return float(e), float(n)


# ================================================================== exportação
def _d(p, sep):
    """descrição sem o separador do arquivo (evita coluna quebrada na controladora)"""
    t = str(p.get('desc') or '').replace(sep, ' ').replace('\t', ' ').strip()
    t = unicodedata.normalize('NFKD', t).encode('ascii', 'ignore').decode()   # controladoras antigas não aceitam acento
    return t.replace(' ', '_') if sep == ' ' else t


def _z(p):
    z = p.get('Z')
    return f'{float(z):.3f}' if z not in (None, '') else '0.000'


def _linha(ordem, sep):
    def f(p):
        v = {'P': str(p['id']), 'N': f"{p['N']:.3f}", 'E': f"{p['E']:.3f}", 'Z': _z(p), 'D': _d(p, sep)}
        return sep.join(v[c] for c in ordem)
    return f


TAB, PV = '\t', ';'
# chave: (rótulo, extensão, função da linha | None para formatos especiais, cabeçalho | None)
FORMATOS = {
    # --- texto genérico: importação em qualquer controladora (estação total e RTK)
    'csv_pnezd': ('CSV – Ponto, N, E, Z, Descrição (vírgula)', 'csv', _linha('PNEZD', ','), None),
    'csv_penzd': ('CSV – Ponto, E, N, Z, Descrição (vírgula)', 'csv', _linha('PENZD', ','), None),
    'csv_pnezd_cab': ('CSV com cabeçalho – Ponto, N, E, Z, Descrição', 'csv', _linha('PNEZD', ','), 'Ponto,N,E,Z,Descricao'),
    'csv_penzd_cab': ('CSV com cabeçalho – Ponto, E, N, Z, Descrição', 'csv', _linha('PENZD', ','), 'Ponto,E,N,Z,Descricao'),
    'csv_pne': ('CSV – Ponto, N, E (sem cota)', 'csv', _linha('PNE', ','), None),
    'csv_pen': ('CSV – Ponto, E, N (sem cota)', 'csv', _linha('PEN', ','), None),
    'txt_pnezd_pv': ('TXT – Ponto; N; E; Z; Descrição (ponto e vírgula)', 'txt', _linha('PNEZD', PV), None),
    'txt_penzd_pv': ('TXT – Ponto; E; N; Z; Descrição (ponto e vírgula)', 'txt', _linha('PENZD', PV), None),
    'txt_pnezd_esp': ('TXT – Ponto N E Z Descrição (espaço)', 'txt', _linha('PNEZD', ' '), None),
    'txt_penzd_esp': ('TXT – Ponto E N Z Descrição (espaço)', 'txt', _linha('PENZD', ' '), None),
    'txt_pnezd_tab': ('TXT – Ponto N E Z Descrição (tabulação)', 'txt', _linha('PNEZD', TAB), None),
    'txt_penzd_tab': ('TXT – Ponto E N Z Descrição (tabulação)', 'txt', _linha('PENZD', TAB), None),
    # --- formatos de marca
    'gsi16': ('GSI-16 – Leica / GeoMax (estação total)', 'gsi', None, None),
    'dat_cass': ('DAT – Ponto, Código, E, N, Z (formato CASS: South, Kolida, Ruide e similares)', 'dat', _linha('PDENZ', ','), None),
    'dxf_pontos': ('DXF só com os pontos (controladoras que importam DXF)', 'dxf', None, None),
    # --- estações e controladoras com CAD próprio: desenho completo (projeto encaixado + pontos + nomes)
    'dxf_cad': ('DXF completo p/ estação com CAD próprio – versão 2010', 'dxf', None, None),
    'dxf_cad_r12': ('DXF completo p/ estação com CAD próprio – versão R12 (mais compatível)', 'dxf', None, None),
}


def _gsi16(pts):
    """GSI-16: WI 11 = nº do ponto; 81/82/83 = E/N/H em mm (unidade 0 = metro, 3 casas)"""
    def w(wi, v):
        mm = int(round(float(v) * 1000))
        return f"{wi}..00{'-' if mm < 0 else '+'}{abs(mm):016d} "
    linhas = []
    for i, p in enumerate(pts, 1):
        pid = str(p['id'])
        if len(pid) > 16:
            raise ValueError(f'GSI-16 aceita nome de ponto com até 16 caracteres: {pid}')
        linhas.append(f"*11{i % 10000:04d}+{pid:0>16} " + w('81', p['E']) + w('82', p['N']) + w('83', _z(p)))
    return '\r\n'.join(linhas) + '\r\n'


def _dxf_pontos(pts):
    doc = ezdxf.new('R2010')
    doc.header['$INSUNITS'] = 6
    doc.header['$PDMODE'] = 3
    msp = doc.modelspace()
    doc.layers.add('LOC_PONTOS', color=1)
    doc.layers.add('LOC_NOMES', color=7)
    for p in pts:
        z = float(_z(p))
        msp.add_point((p['E'], p['N'], z), dxfattribs={'layer': 'LOC_PONTOS'})
        msp.add_text(str(p['id']), height=0.15, dxfattribs={'layer': 'LOC_NOMES', 'insert': (p['E'] + 0.05, p['N'] + 0.05, z)})
    buf = io.StringIO()
    doc.write(buf)
    return buf.getvalue()


def dxf_r12(caminho_origem):
    """converte o DXF da locação para R12 (AC1009), aceito pela maioria das estações com CAD próprio"""
    src = ezdxf.readfile(caminho_origem)
    doc = ezdxf.new('R12')
    msp = doc.modelspace()
    for lay in src.layers:
        if lay.dxf.name not in doc.layers:
            doc.layers.add(lay.dxf.name, color=lay.color)
    for e in src.modelspace():
        at = {'layer': e.dxf.layer}
        t = e.dxftype()
        if t == 'LWPOLYLINE':
            msp.add_polyline2d([(x, y) for x, y, *_ in e.get_points()], close=e.closed, dxfattribs=at)
        elif t == 'LINE':
            msp.add_line(e.dxf.start, e.dxf.end, dxfattribs=at)
        elif t == 'CIRCLE':
            msp.add_circle(e.dxf.center, e.dxf.radius, dxfattribs=at)
        elif t == 'POINT':
            msp.add_point(e.dxf.location, dxfattribs=at)
        elif t in ('TEXT', 'MTEXT'):
            txt = e.dxf.text if t == 'TEXT' else e.plain_text()
            alt = e.dxf.get('height', 0.15) if t == 'TEXT' else e.dxf.get('char_height', 0.15)
            msp.add_text(txt, height=alt or 0.15,
                         dxfattribs=at | {'insert': e.dxf.insert})
    buf = io.StringIO()
    doc.write(buf)
    return buf.getvalue()


def arquivo_pontos(pts, fmt, dxf_completo=None):
    """devolve (extensão, conteúdo texto) no formato escolhido; coordenadas com 3 casas (mm)"""
    nome, ext, f, cab = FORMATOS[fmt]
    if fmt == 'dxf_cad':
        return ext, open(dxf_completo, encoding='utf-8', errors='replace').read()
    if fmt == 'dxf_cad_r12':
        return ext, dxf_r12(dxf_completo)
    if fmt == 'gsi16':
        return ext, _gsi16(pts)
    if fmt == 'dxf_pontos':
        return ext, _dxf_pontos(pts)
    corpo = '\n'.join(f(p) for p in pts) + '\n'
    return ext, (cab + '\n' if cab else '') + corpo


def dxf_locacao(caminho, proj, enc, pts, refs_campo, perimetro=None):
    doc = ezdxf.new('R2010')
    doc.header['$INSUNITS'] = 6
    msp = doc.modelspace()
    cores = {'PROJETO_ENCAIXADO': 8, 'REF_CAMPO': 1, 'PERIMETRO': 1, 'LOC_PILARES': 5, 'LOC_ESTACAS': 3, 'LOC_EIXOS': 4,
             'LOC_LAMELAS': 6, 'LOC_CANTOS': 2, 'LOC_BLOCOS': 30, 'LOC_ROTACIONADOS': 1, 'LOC_ROTULOS': 7}
    for c, cor in cores.items():
        doc.layers.add(c, color=cor)
    for camada, gs in proj['camadas'].items():
        for k, d in gs:
            if k in ('lin', 'pol'):
                msp.add_lwpolyline([aplicar(enc, *p) for p in d], close=(k == 'pol'),
                                   dxfattribs={'layer': 'PROJETO_ENCAIXADO'})
            elif k == 'circ':
                msp.add_circle(aplicar(enc, *d[0]), d[1], dxfattribs={'layer': 'PROJETO_ENCAIXADO'})
    for en in refs_campo:
        msp.add_circle(en, 0.08, dxfattribs={'layer': 'REF_CAMPO'})
    if perimetro:
        msp.add_lwpolyline(perimetro, close=True, dxfattribs={'layer': 'PERIMETRO'})
    cam = {'pilar': 'LOC_PILARES', 'bloco': 'LOC_BLOCOS', 'estaca': 'LOC_ESTACAS', 'eixo': 'LOC_EIXOS', 'lamela': 'LOC_LAMELAS', 'cantos': 'LOC_CANTOS'}
    for p in pts:
        msp.add_point((p['E'], p['N']), dxfattribs={'layer': cam[p['tipo']]})
        msp.add_circle((p['E'], p['N']), 0.05, dxfattribs={'layer': cam[p['tipo']]})
        msp.add_text(p['id'], height=0.15, dxfattribs={'layer': 'LOC_ROTACIONADOS' if p.get('rotacionado') else 'LOC_ROTULOS'}).set_placement((p['E'] + 0.08, p['N'] + 0.08))
    # linhas de referência dos pilares/blocos rotacionados
    por_id = {p['id']: p for p in pts}
    for p in pts:
        if p.get('rotacionado') and (p['id'].count('-') == 1 or p['id'].endswith('-A')):
            base = p['id'][:-2] if p['id'].endswith('-A') else p['id']
            for a, b in (('A', 'B'), ('C', 'D')):
                pa, pb = por_id.get(f"{base}-{a}"), por_id.get(f"{base}-{b}")
                if pa and pb:
                    dx, dy = pb['E'] - pa['E'], pb['N'] - pa['N']
                    msp.add_line((pa['E'] - dx * 0.3, pa['N'] - dy * 0.3), (pb['E'] + dx * 0.3, pb['N'] + dy * 0.3), dxfattribs={'layer': 'LOC_ROTACIONADOS'})
        if False:
            for a, b in (('A', 'B'), ('C', 'D')):
                pa, pb = por_id.get(f"{p['id']}-{a}"), por_id.get(f"{p['id']}-{b}")
                if pa and pb:
                    dx, dy = pb['E'] - pa['E'], pb['N'] - pa['N']
                    msp.add_line((pa['E'] - dx, pa['N'] - dy), (pb['E'] + dx, pb['N'] + dy), dxfattribs={'layer': 'LOC_ROTACIONADOS', 'linetype': 'CONTINUOUS'})
    doc.saveas(caminho)
    return caminho
