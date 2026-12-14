"""Folha 02 da prancha planialtimétrica - Geoprancha (padrão ALTO GEO).

Conteúdo (regra do projeto Criador de plantas): perfil da seção A-A no mesmo azul da linha da seção na planta,
com escalas H e V declaradas, grade preenchendo o quadro e tabela de distâncias e altitudes; duas vistas 3D
(uma de frente, do lado da rua, e uma diagonal, não muito de cima) com cores por altitude, sombreamento,
laterais de terra, curvas de nível, perímetro em vermelho, seção em azul e seta do norte; notas e carimbo.

Vistas 3D com o relevo realçado (pedido do profissional, dez/2026: "parece que não tem relevo"):
exagero vertical automático e declarado, sombreamento forte, cores hipsométricas e laterais de terra
com as cotas marcadas. Tudo vetorial: o PDF e o DXF saem iguais.
"""
import math

import numpy as np
from shapely import contains_xy
from shapely.geometry import LineString, Point, box

from motor.calc import fa
from motor.folha import Folha, tw

AZUL = (31, 63, 191)
ESC_PERFIL = (50, 75, 100, 125, 150, 200, 250, 500, 750, 1000, 1500, 2000, 2500, 5000)
# cores por altitude (baixo -> alto)
RAMPA = [(0.00, (38, 115, 77)), (0.25, (120, 175, 90)), (0.50, (225, 215, 130)), (0.75, (205, 145, 80)), (1.00, (140, 80, 45))]
TERRA = (150, 105, 65)
LUZ = (315.0, 40.0)          # azimute e altura do sol (graus): luz de noroeste, padrão de sombreamento cartográfico


def montar(pr):
    """monta a folha 02 em pr.F2 (usa os dados já calculados pela folha 01)"""
    F1 = pr.F
    W, H = pr.W, pr.H
    F = Folha(W, H, 'FOLHA 02')
    pr.F2 = F
    pr.F = F                                     # _carimbo e utilitários desenham em pr.F
    try:
        F.rect(0, 0, W, H, 'PRANCHA_LINHAS')
        F.rect(25, 10, W - 10, H - 10, 'PRANCHA_MOLDURA')
        X0, X1, Y0, Y1 = 25.0, pr.RC0 - 5.0, 10.0, H - 10.0
        hp = round((Y1 - Y0) * 0.42)
        PB = (X0, Y1 - hp, X1, Y1)
        mid = (X0 + X1) / 2
        info = {}
        if pr.SEC is not None:
            info['perfil'] = _perfil(pr, F, PB)
        else:
            _quadro(F, *PB, 'PERFIL LONGITUDINAL - SEÇÃO A-A')
            F.text((PB[0] + PB[2]) / 2, (PB[1] + PB[3]) / 2 - 3, '[A PREENCHER] - marcar a seção A-A na planta', 1.8,
                   'PRANCHA_PENDENCIAS', al='MC', rgb=(220, 0, 0))
            pr.rel['pendencias'].append('Seção A-A não marcada: perfil da folha 02 em branco.')
        sup = _superficie(pr)
        ve = sup['ve']
        cam = np.array(pr.nrm, float)            # direção da rua (o eixo do papel coincide com E e N)
        cam /= np.linalg.norm(cam)
        rot = lambda v, g: np.array([v[0] * math.cos(g) - v[1] * math.sin(g), v[0] * math.sin(g) + v[1] * math.cos(g)])
        # de frente: olhando da rua, girada 25 graus para o lado que mostra a lateral mais baixa (a borda da lateral
        # desenha o caimento do terreno e dá a leitura de volume)
        cfr = min((rot(cam, math.radians(g)) for g in (-25, 25)), key=lambda v: _parede_visivel(sup, v))
        _vista3d(pr, F, (X0, Y0, mid - 2.5, PB[1] - 5.0), sup, cfr, 45.0, 'VISTA 3D - DE FRENTE (LADO DA RUA)')
        # diagonal: entre as quatro quinas, a que mostra mais terreno e menos lateral de terra (olhar do lado mais baixo)
        cands = [rot(cam, math.radians(g)) for g in (-45, 45, -135, 135)]
        cdg = min(cands, key=lambda v: _parede_visivel(sup, v))
        _vista3d(pr, F, (mid + 2.5, Y0, X1, PB[1] - 5.0), sup, cdg, 45.0, 'VISTA 3D - DIAGONAL')
        info['ve'] = ve
        # coluna da direita: carimbo, convenções (cores por altitude) e notas
        RC0, RC1 = pr.RC0, pr.RC1
        pr.KB = (RC0, 10.0, RC1, 96.0)
        pr._carimbo(f'02/02 - {pr.folha_nome}')
        CB = (RC0, 101.0, RC1, 101.0 + 52.0)
        _convencoes2(pr, F, CB, sup)
        NB = (RC0, CB[3] + 5.0, RC1, H - 10.0)
        _notas2(pr, F, NB, info, sup)
        _conferir(pr, F)
    finally:
        pr.F = F1
    return F


# ====================================================================== perfil A-A
def _perfil(pr, F, PB):
    sec = pr.SEC                                  # do lado da rua (A) para os fundos (A')
    L = sec.length
    passo = max(0.05, L / 500)
    ds = np.arange(0.0, L + 1e-9, passo)
    amostra = []
    for d in ds:
        p = sec.interpolate(d)
        z = pr.mdt.z(p.x, p.y)
        if z is not None:
            amostra.append((d, z))
    y_tit = _quadro(F, *PB, 'PERFIL LONGITUDINAL - SEÇÃO A-A')
    if len(amostra) < 2:
        pr.rel['erros'].append('Perfil A-A: a seção não passa pelo MDT.')
        return {}
    d = np.array([a[0] for a in amostra])
    z = np.array([a[1] for a in amostra])
    # área do gráfico (rótulos de altitude à esquerda, tabela embaixo, nomes das feições em cima)
    px0, px1 = PB[0] + 24.0, PB[2] - 8.0
    tab_h = 16.0
    py0, py1 = PB[1] + tab_h + 4.0, y_tit - 22.0
    W_, H_ = px1 - px0, py1 - py0
    eh = next((e for e in ESC_PERFIL if L * 1000 / e <= W_ * 0.96), ESC_PERFIL[-1])
    zmin, zmax = float(z.min()), float(z.max())
    dz = max(zmax - zmin, 0.01)
    ev = eh                                          # começa sem exagero; só exagera o necessário (moderado, até 5x)
    while dz * 1000 / ev > H_ * 0.8 and ev != ESC_PERFIL[-1]:
        ev = ESC_PERFIL[ESC_PERFIL.index(ev) + 1]
    while dz * 1000 / ev < H_ * 0.5:
        menores = [e for e in ESC_PERFIL if e < ev and eh / e <= 5.0 + 1e-9]
        if not menores:
            break
        ev = menores[-1]
    exag = eh / ev
    # grade
    rng_m = H_ * ev / 1000
    gz = next((s for s in (0.1, 0.2, 0.25, 0.5, 1, 2, 2.5, 5, 10, 20, 50) if rng_m / s <= 12), 100)
    zbase = math.floor((zmin - (rng_m - dz) / 2) / gz) * gz
    if zbase + rng_m < zmax:
        zbase = math.floor(zmin / gz) * gz
    gd = next((s for s in (0.5, 1, 2, 5, 10, 20, 25, 50, 100, 200, 500) if s * 1000 / eh >= 8.0), 1000)
    px0 += max(0.0, (W_ - L * 1000 / eh) / 2)         # gráfico centrado no quadro
    X = lambda dd: px0 + dd * 1000 / eh
    Y = lambda zz: py0 + (zz - zbase) * 1000 / ev
    xL = X(L)
    k = 0
    while True:
        zz = zbase + k * gz
        if Y(zz) > py1 + 1e-6:
            break
        F.line((px0, Y(zz)), (xL, Y(zz)), 'PERFIL_GRADE')
        F.text(px0 - 1.5, Y(zz), fa(zz, 2), 1.3, 'PERFIL_TEXTO', al='MR')
        k += 1
    estacoes = list(np.arange(0.0, L + 1e-9, gd))
    if L - estacoes[-1] > 1e-6:
        estacoes.append(L)
    for e_ in estacoes:
        F.line((X(e_), py0), (X(e_), py1), 'PERFIL_GRADE')
    F.rect(px0, py0, xL, py1, 'PERFIL_GRADE')
    # terreno: terra embaixo e linha do perfil em azul
    poli = [(X(a), Y(b)) for a, b in zip(d, z)]
    F.hatch([[(poli[0][0], py0)] + poli + [(poli[-1][0], py0)]], 'PERFIL_TERRA', (236, 222, 196))
    F.pline(poli, 'PERFIL')
    # feições cortadas pela seção (divisas, alinhamentos, meio-fio, eixo)
    feicoes = []
    for g, nome in [(pr.LOT.exterior, 'DIVISA')] + [(LineString(pr.via[k_]), n_) for k_, n_ in (
            ('alinhamento', 'ALINH. PREDIAL'), ('alinhamento_oposto', 'ALINH. PREDIAL'), ('meio_fio', 'MEIO-FIO'),
            ('meio_fio_oposto', 'MEIO-FIO')) if k_ in pr.via] + ([(LineString(pr.eixo), 'EIXO')] if pr.eixo else []):
        h = sec.intersection(g)
        pts = [h] if h.geom_type == 'Point' else [q for q in getattr(h, 'geoms', []) if q.geom_type == 'Point']
        for q in pts:
            feicoes.append((sec.project(q), nome))
    feicoes.sort()
    juntas = []
    for dd, nome in feicoes:
        if juntas and abs(dd - juntas[-1][0]) < 0.05:
            if nome not in juntas[-1][1]:
                juntas[-1][1].append(nome)
            continue
        juntas.append((dd, [nome]))
    usados = []
    for dd, nomes in juntas:
        nome = ' / '.join(nomes)
        usados.append(dd)
        zz = pr.mdt.z(*sec.interpolate(dd).coords[0])
        if zz is None:
            continue
        x = X(dd)
        F.line((x, Y(zz)), (x, py1 + 1.0), 'PERFIL_FEICAO')
        g = F.caixa(x, py1 + 1.6, nome, 1.2, 90, 'ML')
        if F.livre(g, box(PB[0], PB[1], PB[2], y_tit)):
            F.text(x, py1 + 1.6, nome, 1.2, 'PERFIL_TEXTO', rot=90, al='ML')
    # A e A' nas pontas, no mesmo azul
    for x, t in ((px0 - 6.0, 'A'), (xL + 6.0, "A'")):
        F.circle((x, py1 + 6.5), 2.0, 'SECAO_TEXTO')
        F.text(x, py1 + 6.5, t, 1.6, 'SECAO_TEXTO', al='MC', bold=True, ocupa=False)
        F.ocupar(Point(x, py1 + 6.5).buffer(2.4))
    # tabela: distância acumulada e altitude em cada estação
    ty1 = py0 - 2.0
    ty0 = ty1 - tab_h
    F.rect(PB[0] + 2.0, ty0, xL + 3.0, ty1, 'PRANCHA_LINHAS')
    F.line((PB[0] + 2.0, ty0 + tab_h / 2), (xL + 3.0, ty0 + tab_h / 2), 'PRANCHA_LINHAS')
    F.text(PB[0] + 3.0, ty0 + tab_h * 0.75, 'DIST. (m)', 1.25, 'PERFIL_TEXTO', bold=True)
    F.text(PB[0] + 3.0, ty0 + tab_h * 0.25, 'ALT. (m)', 1.25, 'PERFIL_TEXTO', bold=True)
    F.line((PB[0] + 20.0, ty0), (PB[0] + 20.0, ty1), 'PRANCHA_LINHAS')
    for e_ in estacoes:
        zz = pr.mdt.z(*sec.interpolate(e_).coords[0])
        if zz is None:                                 # ponta da seção bem no limite do MDT: cota a 2 cm para dentro
            zz = pr.mdt.z(*sec.interpolate(min(max(e_, 0.02), sec.length - 0.02)).coords[0])
        x = X(e_) + (1.2 if e_ == 0 else -1.2 if e_ == estacoes[-1] else 0.0)
        for yy, s in ((ty0 + tab_h * 0.75, fa(e_, 2)), (ty0 + tab_h * 0.25, '-' if zz is None else fa(zz, 2))):
            g = F.caixa(x, yy, s, 1.15, 90, 'MC')
            if F.livre(g, linhas=False):
                F.text(x, yy, s, 1.15, 'PERFIL_TEXTO', rot=90, al='MC')
    # escalas no título do quadro
    esc_txt = f'H 1:{eh}   V 1:{ev}' + (f'   (exagero vertical {fa(exag, 1)}x)' if exag > 1.0001 else '')
    F.text(PB[2] - 3.0, PB[3] - 3.0, esc_txt, 1.6, 'PERFIL_TEXTO', al='MR', bold=True, ocupa=False)
    pr.rel['conferencias'].append(f'Perfil A-A: {fa(L)} m, H 1:{eh} V 1:{ev}, altitudes de {fa(zmin)} a {fa(zmax)} m, '
                                  f'{len(usados)} feições marcadas')
    return dict(L=L, eh=eh, ev=ev, exag=exag, zmin=zmin, zmax=zmax)


# ====================================================================== superfície para as vistas 3D
def _superficie(pr):
    """malha triangular regular recortada no perímetro do imóvel, com cotas do MDT"""
    from matplotlib.tri import Triangulation
    # só o terreno do imóvel: o bloco fica com as laterais exatamente no perímetro (uma faixa em volta deixava recortes
    # e paredes soltas onde a área útil termina nos vizinhos)
    reg = pr.REGIAO.intersection(pr.LOT)
    if reg.is_empty or reg.area < pr.LOT.area * 0.5:
        reg = pr.REGIAO
    if reg.geom_type != 'Polygon':
        reg = max(getattr(reg, 'geoms', [reg]), key=lambda g: g.area)
    reg = reg.buffer(-0.01, join_style=2)               # um fio para dentro: todo ponto do contorno tem cota no MDT
    x0, y0, x1, y1 = reg.bounds
    ext = max(x1 - x0, y1 - y0)
    cel = max(ext / 80.0, 0.05)
    # faces do próprio MDT (os pontos de campo dentro do imóvel) mais pontos no perímetro: sem a reamostragem em grade,
    # que serrilhava as encostas
    xyz = pr.mdt.xyz
    dentro = contains_xy(reg.buffer(-0.15), xyz[:, 0], xyz[:, 1])
    borda = reg.exterior
    passo = max(0.5, borda.length / 400.0)
    bp = [borda.interpolate(t) for t in np.arange(0, borda.length, passo)] + [Point(q) for q in borda.coords[:-1]]
    PX = np.concatenate([xyz[dentro, 0], [p.x for p in bp]])
    PY = np.concatenate([xyz[dentro, 1], [p.y for p in bp]])
    PZ = np.ma.filled(pr.mdt.iz(PX, PY).astype(float), np.nan)
    v = ~np.isnan(PZ)
    PX, PY, PZ = PX[v], PY[v], PZ[v]
    tri = Triangulation(PX, PY)
    T = tri.triangles
    cx, cy = PX[T].mean(axis=1), PY[T].mean(axis=1)
    T = T[contains_xy(reg, cx, cy)]
    zmin, zmax = float(PZ.min()), float(PZ.max())
    dz = max(zmax - zmin, 0.01)
    # exagero vertical: relevo ocupando cerca de metade da maior dimensão, entre 2x e 5x (declarado na vista e nas notas)
    ve = min(5.0, max(2.0, 0.5 * ext / dz))
    ve = math.floor(ve * 2) / 2
    # laterais de terra até uma base comum logo abaixo do ponto mais baixo (bloco-diagrama: a terra embaixo de uma borda
    # alta esconde o terreno mais baixo atrás dela, como no terreno de verdade)
    base = zmin - max(0.5, ext * 0.03 / ve)
    # contorno (laterais de terra): pontos do contorno com cota
    cont = [(p.x, p.y, pr.mdt.z(p.x, p.y)) for p in [borda.interpolate(t) for t in np.arange(0, borda.length + 1e-9, passo)]]
    cont = [q for q in cont if q[2] is not None]
    # cada face do MDT dividida em triângulos menores no mesmo plano: a cor por altitude varia suave dentro da face e a
    # ordenação de profundidade (pintor) não esconde as curvas e a seção desenhadas por cima
    tris = []
    lado = cel * 1.5
    for t in T:
        A, B, C = (np.array([PX[k], PY[k], PZ[k]]) for k in t)
        emax = max(np.hypot(*(B - A)[:2]), np.hypot(*(C - B)[:2]), np.hypot(*(A - C)[:2]))
        n = int(min(12, max(1, math.ceil(emax / lado))))
        P = lambda i, j: A + (B - A) * (i / n) + (C - A) * (j / n)
        for i in range(n):
            for j in range(n - i):
                tris.append((P(i, j), P(i + 1, j), P(i, j + 1)))
                if i + j < n - 1:
                    tris.append((P(i + 1, j), P(i + 1, j + 1), P(i, j + 1)))
    return dict(PX=PX, PY=PY, PZ=PZ, T=T, tris=tris, reg=reg, cont=cont, zmin=zmin, zmax=zmax, ve=ve, base=base, cel=cel,
                cx=(x0 + x1) / 2, cy=(y0 + y1) / 2, ext=ext, horario=not reg.exterior.is_ccw)


def _cor(t):
    t = min(1.0, max(0.0, t))
    for (t0, c0), (t1, c1) in zip(RAMPA, RAMPA[1:]):
        if t <= t1:
            f = (t - t0) / (t1 - t0) if t1 > t0 else 0
            return tuple(c0[i] + (c1[i] - c0[i]) * f for i in range(3))
    return RAMPA[-1][1]


def _parede_visivel(S, c):
    """soma de comprimento x altura das laterais voltadas para o observador c (quanto menor, mais terreno aparece)"""
    tot = 0.0
    cont = S['cont']
    for a, b in zip(cont, cont[1:]):
        d = np.array([b[0] - a[0], b[1] - a[1]])
        L = np.linalg.norm(d)
        if L < 1e-9:
            continue
        nn = np.array([d[1], -d[0]]) if not S['horario'] else np.array([-d[1], d[0]])
        k = float(nn @ c) / L
        if k > 0:
            tot += L * k * ((a[2] + b[2]) / 2 - S['base'])
    return tot


def _luz(c=None, r=None):
    """luz vinda de cima, à esquerda e um pouco à frente de quem olha (padrão de relevo sombreado: as encostas viradas
    para a luz ficam claras e as do outro lado escuras, o que dá a leitura de volume)"""
    h = math.radians(LUZ[1])
    if c is None:
        a = math.radians(LUZ[0])
        d = np.array([math.sin(a), math.cos(a)])
    else:
        d = 0.45 * np.asarray(c) - 0.89 * np.asarray(r)
        d = d / np.linalg.norm(d)
    return np.array([math.cos(h) * d[0], math.cos(h) * d[1], math.sin(h)])


def _vista3d(pr, F, VB, S, cam, elev, titulo):
    """cam: vetor horizontal (E, N) do alvo para o observador; elev: altura do olhar (graus)"""
    y_tit = _quadro(F, *VB, titulo)
    ve, base = S['ve'], S['base']
    cx, cy = S['cx'], S['cy']
    zref = S['zmin']
    c = np.array(cam, float) / np.linalg.norm(cam)
    r = np.array([c[1], -c[0]])                    # direita da tela
    se, ce = math.sin(math.radians(elev)), math.cos(math.radians(elev))

    def proj(E, N, Z):
        dx, dy = np.asarray(E) - cx, np.asarray(N) - cy
        u = dx * r[0] + dy * r[1]
        v = dx * c[0] + dy * c[1]                  # positivo = mais perto do observador
        zz = (np.asarray(Z) - zref) * ve
        return u, -v * se + zz * ce, -v * ce - zz * se      # x, y da tela; profundidade (maior = mais longe)

    Tr = S['tris']
    L = _luz(c, r)
    faces = []                                     # (tipo, pontos 3D, cor)
    for t in Tr:
        q = [tuple(v) for v in t]
        a_ = np.array([q[1][0] - q[0][0], q[1][1] - q[0][1], (q[1][2] - q[0][2]) * ve])
        b_ = np.array([q[2][0] - q[0][0], q[2][1] - q[0][1], (q[2][2] - q[0][2]) * ve])
        n = np.cross(a_, b_)
        if n[2] < 0:
            n = -n
        nn = np.linalg.norm(n)
        if nn < 1e-12:
            continue
        n /= nn
        sh = max(0.0, float(n @ L))
        zc = sum(p[2] for p in q) / 3
        base_c = _cor((zc - S['zmin']) / max(S['zmax'] - S['zmin'], 0.01))
        f = 0.42 + 0.78 * sh                       # sombreamento forte: encostas contra a luz bem mais escuras
        faces.append(('f', q, tuple(int(min(255, v * f)) for v in base_c)))
    # laterais de terra ao longo do contorno (só as voltadas para o observador)
    cont = S['cont']
    for a, b in zip(cont, cont[1:]):
        d = np.array([b[0] - a[0], b[1] - a[1]])
        if np.linalg.norm(d) < 1e-9:
            continue
        nn = np.array([d[1], -d[0]]) if not S['horario'] else np.array([-d[1], d[0]])    # normal para fora
        nn = nn / np.linalg.norm(nn)
        if nn @ c <= 0:
            continue
        lum = 0.55 + 0.4 * max(0.0, float(np.array([nn[0], nn[1], 0.0]) @ L))
        faces.append(('w', [a, b, (b[0], b[1], base), (a[0], a[1], base)], tuple(int(v * lum) for v in TERRA)))
    # linhas sobre a superfície: curvas de nível, perímetro e seção A-A
    linhas = []
    for cv in pr.curvas:
        lay = 'VISTA3D_CURVA_M' if cv['mestra'] else 'VISTA3D_CURVA_I'
        g = LineString(cv['coords']).intersection(S['reg'])
        for parte in ([g] if g.geom_type == 'LineString' else [q for q in getattr(g, 'geoms', []) if q.geom_type == 'LineString']):
            pts = list(parte.coords)
            for a, b in zip(pts, pts[1:]):
                linhas.append((lay, (a[0], a[1], cv['z']), (b[0], b[1], cv['z'])))
    # estratos nas laterais: uma linha a cada curva mestra, para ler a altura do terreno na borda do bloco
    ms = float(pr.cfg.get('mestra', 2.5) or 2.5)
    for a, b in zip(cont, cont[1:]):
        d = np.array([b[0] - a[0], b[1] - a[1]])
        if np.linalg.norm(d) < 1e-9:
            continue
        nn = np.array([d[1], -d[0]]) if not S['horario'] else np.array([-d[1], d[0]])
        if nn @ c <= 0:
            continue
        zz = math.ceil(base / ms) * ms
        while zz < min(a[2], b[2]) - 0.05:
            linhas.append(('VISTA3D_ESTRATO', (a[0], a[1], zz), (b[0], b[1], zz)))
            zz += ms
    for g, lay in ((pr.LOT.exterior, 'VISTA3D_PERIMETRO'), (pr.SEC.intersection(S['reg']) if pr.SEC is not None else None, 'VISTA3D_SECAO')):
        if g is None or g.is_empty or g.geom_type not in ('LineString', 'LinearRing'):
            continue
        dens = [g.interpolate(t) for t in np.arange(0, g.length + 1e-9, S['cel'] / 2)]
        p3 = [(p.x, p.y, pr.mdt.z(p.x, p.y)) for p in dens]
        for a, b in zip(p3, p3[1:]):
            if a[2] is not None and b[2] is not None:
                linhas.append((lay, a, b))
    # ordenação por profundidade (pintor): primeiro o mais longe
    itens = []
    for kind, q, cor in faces:
        qq = q if kind == 'f' else q[:2]          # lateral: ordena pela borda de cima (junto da superfície)
        _, _, dep = proj([p[0] for p in qq], [p[1] for p in qq], [p[2] for p in qq])
        itens.append((float(np.mean(dep)) - (0.0 if kind == 'f' else S['cel'] * 0.2), 0, kind, q, cor))
    bias = S['ext'] * 0.004
    for lay, a, b in linhas:
        _, _, dep = proj([a[0], b[0]], [a[1], b[1]], [a[2], b[2]])
        itens.append((float(np.mean(dep)) - bias - (S['cel'] * 6.0 if lay == 'VISTA3D_PERIMETRO' else 0.0), 1, lay, (a, b), None))
    itens.sort(key=lambda t: (-t[0], t[1]))
    # enquadramento no quadro
    allx, ally = [], []
    for it in itens:
        u, v, _ = proj([p[0] for p in it[3]], [p[1] for p in it[3]], [p[2] for p in it[3]])
        allx += list(np.atleast_1d(u))
        ally += list(np.atleast_1d(v))
    bx0, bx1 = VB[0] + 5.0, VB[2] - 5.0
    by0, by1 = VB[1] + 9.0, y_tit - 12.0
    sx = (bx1 - bx0) / max(max(allx) - min(allx), 1e-6)
    sy = (by1 - by0) / max(max(ally) - min(ally), 1e-6)
    s = min(sx, sy)
    ox = (bx0 + bx1) / 2 - (max(allx) + min(allx)) / 2 * s
    oy = (by0 + by1) / 2 - (max(ally) + min(ally)) / 2 * s
    T = lambda u, v: (ox + u * s, oy + v * s)
    for dep, ordem, kind, q, cor in itens:
        u, v, _ = proj([p[0] for p in q], [p[1] for p in q], [p[2] for p in q])
        pts = [T(a, b) for a, b in zip(np.atleast_1d(u), np.atleast_1d(v))]
        if ordem == 0:
            F.hatch([pts], 'VISTA3D_SUPERFICIE' if kind == 'f' else 'VISTA3D_LATERAL', cor, borda=0.2)
        else:
            F.pline(pts, kind)
    # seta do norte inteira no canto superior direito, apontando para o norte projetado
    nu, nv = r[1], -c[1] * se
    nn = math.hypot(nu, nv)
    if nn > 1e-6:
        nu, nv = nu / nn, nv / nn
        ax, ay = VB[2] - 9.0, y_tit - 9.0
        tip = (ax + nu * 5.0, ay + nv * 5.0)
        tail = (ax - nu * 5.0, ay - nv * 5.0)
        pe = (-nv, nu)
        F.hatch([[tip, (tail[0] + pe[0] * 1.6, tail[1] + pe[1] * 1.6), (ax - nu * 2.5, ay - nv * 2.5)]], 'NORTE', (0, 0, 0))
        F.pline([tip, (tail[0] - pe[0] * 1.6, tail[1] - pe[1] * 1.6), (ax - nu * 2.5, ay - nv * 2.5), tip], 'NORTE')
        F.text(tip[0] + nu * 2.4, tip[1] + nv * 2.4, 'N', 2.0, 'NORTE', al='MC', bold=True)
        F.ocupar(Point(ax, ay).buffer(8.5))
    F.text(VB[0] + 3.0, VB[1] + 3.5, f'Sem escala. Exagero vertical {fa(ve, 1)}x para realçar o relevo.', 1.35, 'PERFIL_TEXTO')


# ====================================================================== coluna da direita
def _convencoes2(pr, F, CB, S):
    y = _quadro(F, *CB, 'CONVENÇÕES - PERFIL E VISTAS 3D') - 4.0
    x0 = CB[0] + 3
    itens = [('PERFIL', 'Terreno no perfil A-A'), ('VISTA3D_PERIMETRO', 'Perímetro do terreno'),
             ('VISTA3D_SECAO', 'Seção A-A'), ('VISTA3D_CURVA_M', 'Curva de nível mestra')]
    cw = (CB[2] - CB[0]) / 2
    for k, (lay, txt) in enumerate(itens):
        bx, by = x0 + (k % 2) * cw, y - (k // 2) * 4.0
        F.line((bx, by), (bx + 8, by), lay)
        F.text(bx + 10, by, txt, 1.35)
    y -= 2 * 4.0 + 3.0
    F.text(x0, y, 'Cores por altitude (m) nas vistas 3D:', 1.35, bold=True)
    y -= 5.0
    nb = 8
    larg = (CB[2] - CB[0] - 6) / nb
    for k in range(nb):
        t = (k + 0.5) / nb
        F.hatch([[(x0 + k * larg, y), (x0 + (k + 1) * larg, y), (x0 + (k + 1) * larg, y + 3.0), (x0 + k * larg, y + 3.0)]],
                'VISTA3D_SUPERFICIE', tuple(int(v) for v in _cor(t)), borda=True)
    F.rect(x0, y, x0 + nb * larg, y + 3.0, 'PRANCHA_LINHAS')
    for k in range(nb + 1):
        zz = S['zmin'] + (S['zmax'] - S['zmin']) * k / nb
        if k % 2 == 0:
            F.text(x0 + k * larg, y - 2.2, fa(zz, 2), 1.15, al='MC')
    y -= 8.0
    F.hatch([[(x0, y - 1.3), (x0 + 8, y - 1.3), (x0 + 8, y + 1.3), (x0, y + 1.3)]], 'VISTA3D_LATERAL', TERRA, borda=True)
    F.text(x0 + 10, y, 'Laterais de terra (corte do terreno)', 1.35)


def _notas2(pr, F, NB, info, S):
    from motor.planialt import _quebra
    y = _quadro(F, *NB, 'NOTAS') - 2.2
    c = pr.cfg
    p = info.get('perfil') or {}
    n = []
    if p:
        n.append(f"Perfil da seção A-A (linha azul na folha 01), do lado da rua (A) para os fundos (A'): extensão de {fa(p['L'])} m; "
                 f"escalas H 1:{p['eh']} e V 1:{p['ev']}" + (f" (exagero vertical {fa(p['exag'], 1)}x)." if p['exag'] > 1.0001 else '.'))
        n.append(f"Altitudes no perfil de {fa(p['zmin'])} m a {fa(p['zmax'])} m, tiradas do MDT (malha triangular) dos pontos de campo.")
    n.append(f"Vistas 3D sem escala, geradas do mesmo MDT, com exagero vertical de {fa(S['ve'], 1)}x para realçar o relevo, "
             f"cores por altitude ({fa(S['zmin'])} m a {fa(S['zmax'])} m) e sombreamento com luz vinda do alto, à esquerda de quem olha.")
    lv = c.get('levantamento_info', {})
    if lv.get('datum_vertical'):
        n.append(f"Altitudes ortométricas - {lv['datum_vertical']}.")
    n.append(c.get('normas', 'ABNT NBR 13.133 e ABNT NBR 17.047.'))
    NW = NB[2] - NB[0] - 6
    for k, s in enumerate(n):
        for ln in _quebra(f'{k + 1}. {s}', 1.35, NW):
            if y < NB[1] + 1.5:
                pr.rel['erros'].append('Folha 02: notas não cabem no quadro.')
                return
            F.text(NB[0] + 3, y, ln, 1.35, al='TL')
            y -= 1.35 * 1.6
        y -= 0.7


def _quadro(F, x0, y0, x1, y1, titulo_, th=6.0):
    F.rect(x0, y0, x1, y1, 'PRANCHA_MOLDURA')
    F.line((x0, y1 - th), (x1, y1 - th))
    F.text((x0 + x1) / 2, y1 - th / 2, titulo_, 2.2, 'PRANCHA_TITULOS', al='MC', bold=True)
    return y1 - th


def _conferir(pr, F):
    moldura = box(25, 10, F.W - 10, F.H - 10).buffer(0.01)
    txt = [(p, F.caixa(p['x'], p['y'], p['s'], p['h'], p['rot'], p['al'], p['bold'], 0.0)) for p in F.prims if p['t'] == 'tx']
    sob = 0
    for i in range(len(txt)):
        if not moldura.contains(txt[i][1]):
            pr.rel['erros'].append(f'Folha 02: texto fora da moldura: "{txt[i][0]["s"][:40]}"')
        for j in range(i + 1, len(txt)):
            if txt[i][1].intersects(txt[j][1]) and txt[i][1].intersection(txt[j][1]).area > 0.05:
                sob += 1
                pr.rel['erros'].append(f'Folha 02: textos sobrepostos: "{txt[i][0]["s"][:30]}" x "{txt[j][0]["s"][:30]}"')
    fora = sum(1 for p in F.prims if p['t'] in ('pl', 'ha') and p['lay'] != 'PRANCHA_LINHAS' and not moldura.buffer(0.05).contains(
        LineString(p['pts'] if p['t'] == 'pl' else p['rings'][0])))
    if fora:
        pr.rel['erros'].append(f'Folha 02: {fora} desenho(s) saindo da moldura.')
    pr.rel['conferencias'].append(f'Folha 02: {len(txt)} textos, {sob} sobreposições, {fora} desenhos fora da moldura')
