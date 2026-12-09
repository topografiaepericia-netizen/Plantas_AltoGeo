"""Mapa de declividade e volumetria de corte e aterro, a partir do MDT do levantamento – Geoprancha.

DECLIVIDADE: cada triângulo do TIN (plano pelos 3 pontos de campo) tem declividade constante; o triângulo é recortado pelo
perímetro do imóvel e a área entra na classe da sua declividade. A soma das classes é a área do imóvel (diferença 0,00 m²);
se o MDT não cobrir todo o imóvel, a parte sem pontos é apontada como erro (não se inventa terreno).
VOLUMETRIA: terreno natural (TIN) × plataforma horizontal na cota informada, com taludes de corte e de aterro (inclinação V:H)
projetados para fora da plataforma até encontrar o terreno. Volumes geométricos (in situ), por dois métodos independentes:
  1) malha regular de prismas (diferença de superfícies) e 2) seções transversais (média das áreas); a diferença é informada.
"""
import math
import os

import numpy as np
from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import unary_union
from shapely.prepared import prep

from motor.calc import fa
from motor.cadastral import FIN, PranchaCadastral
from motor.mdt import MDT
from motor.planialt import AP, _cabe, _quadro, val

FIN.setdefault('declividade', ('MAPA DE DECLIVIDADE', 'BASE: MDT DO LEVANTAMENTO TOPOGRÁFICO GEORREFERENCIADO', False,
                               'ABNT NBR 13.133; Lei 6.766/79, art. 3º, parágrafo único, III; Lei 12.651/12, arts. 4º, V, e 11.'))
FIN.setdefault('volumetria', ('PLANTA DE TERRAPLENAGEM – VOLUMETRIA DE CORTE E ATERRO', 'BASE: MDT DO LEVANTAMENTO TOPOGRÁFICO GEORREFERENCIADO',
                              False, 'ABNT NBR 13.133.'))

G25 = math.tan(math.radians(25)) * 100     # 46,63 %
CLASSES = {
    'embrapa': ('Classes de relevo (EMBRAPA)', [(0, 3, 'Plano'), (3, 8, 'Suave ondulado'), (8, 20, 'Ondulado'), (20, 45, 'Forte ondulado'),
                                                (45, 75, 'Montanhoso'), (75, None, 'Escarpado')]),
    'legal': ('Classes legais', [(0, 30, 'Abaixo de 30 % – parcelável'), (30, G25, '30 % a 25° – Lei 6.766/79, art. 3º, p. ú., III'),
                                 (G25, 100, '25° a 45° – uso restrito (Lei 12.651/12, art. 11)'), (100, None, 'Acima de 45° – APP (Lei 12.651/12, art. 4º, V)')]),
}
CORES = [(26, 150, 65), (166, 217, 106), (255, 255, 191), (253, 174, 97), (215, 25, 28), (128, 0, 38), (84, 39, 143)]


def _rotulo_classe(a, b):
    f = lambda x: fa(x, 2 if abs(x - round(x)) > 1e-9 else 0)
    return f'{f(a)} – {f(b)} %' if b is not None else f'> {f(a)} %'


# ====================================================================== declividade
class PranchaDeclividade(PranchaCadastral):

    def montar(self):
        super().montar()
        _fundo_branco_textos(self)

    def carregar(self):
        super().carregar()
        c = self.cfg
        self.sem_texto_area = True
        self.mdt = MDT(self.lev['pontos'], excluir=set(c.get('excluir_mdt', [])))
        for a, b, za, zb in sorted(set(self.mdt.descartados)):
            self.rel['avisos'].append(f'Ponto {a} (cota {fa(za)}) na mesma posição de {b} (cota {fa(zb)}): usado só {b} no MDT – conferir.')
        chave = c.get('classes', 'legal')
        if isinstance(chave, list):                         # classes do Plano Diretor: limites em %
            lim = sorted(float(x) for x in chave)
            self.nome_classes = c.get('nome_classes', 'Classes do Plano Diretor')
            self.classes = [(a, b, '') for a, b in zip([0.0] + lim, lim + [None])]
        else:
            self.nome_classes, self.classes = CLASSES[chave]
        X = self.mdt.xyz
        lot = self.LOT
        pl = prep(lot)
        geoms = [[] for _ in self.classes]
        decl = []
        for t in self.mdt.tri.triangles:
            P = X[t]
            tri = Polygon(P[:, :2])
            if tri.area < 1e-9 or not pl.intersects(tri):
                continue
            # plano z = ax + by + c pelos 3 pontos → declividade = |grad| × 100
            A = np.c_[P[:, 0] - P[0, 0], P[:, 1] - P[0, 1], np.ones(3)]
            a, b, _ = np.linalg.solve(A, P[:, 2])
            d = math.hypot(a, b) * 100
            g = tri.intersection(lot)
            if g.is_empty or g.area <= 0:
                continue
            k = next(i for i, (lo, hi, _) in enumerate(self.classes) if hi is None or d < hi)
            geoms[k].append(g)
            decl.append((d, g.area))
        self.geom_classes = [unary_union(g) if g else None for g in geoms]
        self.area_classes = [g.area if g is not None else 0.0 for g in self.geom_classes]
        soma = sum(self.area_classes)
        coberto = unary_union([g for g in self.geom_classes if g is not None]) if soma else Polygon()
        falta = lot.difference(coberto).area
        self.falta = falta
        if falta > 0.005:
            self.rel['erros'].append(f'O MDT não cobre {fa(falta)} m² do imóvel (sem pontos de campo): levantar a área ou '
                                     'confirmar outra fonte de MDT. A soma das classes não fecha com a área do imóvel.')
        self.rel['conferencias'].append(f'Soma das classes {fa(soma)} m² × área do imóvel {fa(lot.area)} m² – diferença {fa(lot.area - soma)} m².')
        if decl:
            dm = sum(d * a for d, a in decl) / sum(a for _, a in decl)
            self.decl_media = dm
            self.decl_max = max(d for d, _ in decl)
            if self.decl_max > 300:
                self.rel['avisos'].append(f'Há triângulo do MDT com {fa(self.decl_max)} % de declividade (provável muro/talude vertical ou cota '
                                          'errada de ponto): conferir os pontos com desnível brusco.')
            self.rel['conferencias'].append(f'Declividade média ponderada {fa(dm)} % · máxima {fa(self.decl_max)} % '
                                            f'({len(self.mdt.pontos)} pontos, {len(self.mdt.tri.triangles)} triângulos).')
        n30 = sum(a for (lo, hi, _), a in zip(self.classes, self.area_classes) if lo >= 30 - 1e-9)
        if n30 > 0.005 and chave == 'legal':
            self.rel['avisos'].append(f'{fa(n30)} m² com declividade ≥ 30 %: parcelamento só com as exigências da autoridade '
                                      'competente (Lei 6.766/79, art. 3º, parágrafo único, III).')

    def _desenhar_extra(self):
        F = self.F
        for k, g in enumerate(self.geom_classes):
            if g is None:
                continue
            for parte in getattr(g, 'geoms', [g]):
                if parte.geom_type == 'Polygon' and parte.area > 1e-6:
                    pm = Polygon(F.mmv(list(parte.exterior.coords)), [F.mmv(list(r.coords)) for r in parte.interiors])
                    F.hatch_geom(pm, 'DECLIVIDADE', CORES[k % len(CORES)])
        if self.cfg.get('curvas', True):                    # curvas de nível claras por cima, só dentro do imóvel
            try:
                eq = float(self.cfg.get('equidistancia', 1.0))
                for cv in self.mdt.curvas(self.LOT.buffer(0.001), eq, eq * 5):
                    F.pline(F.mmv(cv['coords']), 'CN_INTERMEDIARIA' if not cv.get('mestra') else 'CN_MESTRA')
            except Exception as e:                           # noqa: BLE001
                self.rel['avisos'].append(f'Curvas de nível não desenhadas: {e}')

    def _altura_quadro_areas(self):
        return 7.0 + 3.6 + 3.6 * len(self.classes) + 3.6 * 2 + 3.0

    def _quadro_areas(self, QB):
        F = self.F
        y = _quadro(F, *QB, 'QUADRO DE ÁREAS POR CLASSE DE DECLIVIDADE') - 3.4
        h = 1.45
        F.text(QB[0] + 12, y, 'Classe', h, bold=True)
        F.text(QB[2] - 28, y, 'Área (m²)', h, al='MR', bold=True)
        F.text(QB[2] - 3, y, '%', h, al='MR', bold=True)
        y -= 3.6
        A = self.LOT.area
        for k, ((lo, hi, nome), a) in enumerate(zip(self.classes, self.area_classes)):
            F.hatch([[(QB[0] + 3, y - 1.2), (QB[0] + 9, y - 1.2), (QB[0] + 9, y + 1.2), (QB[0] + 3, y + 1.2)]], 'DECLIVIDADE', CORES[k % len(CORES)])
            F.rect(QB[0] + 3, y - 1.2, QB[0] + 9, y + 1.2)
            F.text(QB[0] + 12, y, _rotulo_classe(lo, hi), h)
            F.text(QB[2] - 28, y, fa(a), h, al='MR')
            F.text(QB[2] - 3, y, fa(a / A * 100), h, al='MR')
            y -= 3.6
        F.line((QB[0] + 2, y + 1.7), (QB[2] - 2, y + 1.7))
        soma = sum(self.area_classes)
        F.text(QB[0] + 12, y, 'Total (área do imóvel)', h, bold=True)
        F.text(QB[2] - 28, y, fa(soma), h, al='MR', bold=True)
        F.text(QB[2] - 3, y, fa(soma / A * 100), h, al='MR', bold=True)
        y -= 3.6
        F.text(QB[0] + 12, y, 'Diferença (imóvel − classes)', h)
        F.text(QB[2] - 28, y, fa(A - soma), h, al='MR')

    def _convencoes_rural(self, VB):
        F = self.F
        y = _quadro(F, *VB, 'LEGENDA – ' + self.nome_classes.upper()) - 4.0
        it = [(k, f"{_rotulo_classe(lo, hi)}" + (f' – {nome}' if nome else '')) for k, (lo, hi, nome) in enumerate(self.classes)]
        it += [('lin', 'Perímetro do imóvel')] + ([('cn', 'Curvas de nível')] if self.cfg.get('curvas', True) else [])
        dy = min(4.0, (y - VB[1] - 2) / max(len(it) - 1, 1))
        for j, (kind, txt) in enumerate(it):
            bx, by = VB[0] + 4, y - j * dy
            if kind == 'lin':
                F.line((bx, by), (bx + 8, by), 'PERIMETRO')
            elif kind == 'cn':
                F.line((bx, by), (bx + 8, by), 'CN_INTERMEDIARIA')
            else:
                F.hatch([[(bx, by - 1.2), (bx + 8, by - 1.2), (bx + 8, by + 1.2), (bx, by + 1.2)]], 'DECLIVIDADE', CORES[kind % len(CORES)])
                F.rect(bx, by - 1.2, bx + 8, by + 1.2)
            F.text(bx + 11, by, _cabe(txt, 1.35, VB[2] - bx - 13), 1.35)

    def notas_auto(self):
        c = self.cfg
        lv = c.get('levantamento_info', {})
        n = [f"Sistema de referência SIRGAS 2000 – UTM Fuso {val(c, 'fuso')} (MC {val(c, 'mc')}); áreas no plano UTM.",
             f"MDT: malha triangular (TIN) com os {len(self.mdt.pontos)} pontos do levantamento ({val(lv, 'metodo')}, {val(lv, 'data')}), "
             f"{len(self.mdt.tri.triangles)} triângulos, sem interpolação além dos planos entre pontos de campo.",
             "Declividade de cada triângulo = gradiente do plano pelos 3 pontos × 100 (%); áreas por classe = triângulos recortados "
             "pelo perímetro do imóvel.",
             f"Classes: {self.nome_classes}" + (' – Lei 6.766/79, art. 3º, p. ú., III (30 %); Lei 12.651/12, art. 11 (25° a 45°) e art. 4º, V (> 45°).'
                                                if c.get('classes', 'legal') == 'legal' else '.')]
        if c.get('curvas', True):
            n.append(f"Curvas de nível do mesmo MDT, equidistância {fa(float(c.get('equidistancia', 1.0)))} m.")
        n += c.get('notas_extra', [])
        n.append('Peça técnica conforme ' + c.get('normas', 'ABNT NBR 13.133.'))
        return n


# ====================================================================== volumetria
class PranchaVolumetria(PranchaCadastral):
    """cfg: plataforma_cota (m), plataforma (pontos; padrão = perímetro), talude_corte (H/V, ex. 1.0 = 1V:1H),
    talude_aterro (H/V, ex. 1.5), malha (m, padrão 0,25), estaca (m, padrão 5), empolamento/contracao (fatores, opcionais)"""

    def montar(self):
        super().montar()
        _fundo_branco_textos(self)

    def carregar(self):
        super().carregar()
        c = self.cfg
        self.sem_texto_area = True
        if c.get('plataforma_cota') in (None, ''):
            raise ValueError('Informe a cota da plataforma.')
        self.cota = float(c['plataforma_cota'])
        self.mdt = MDT(self.lev['pontos'], excluir=set(c.get('excluir_mdt', [])))
        plat = c.get('plataforma')
        self.PLAT = Polygon([self.xyz(q)[:2] for q in plat]) if plat else self.LOT
        hc, ha = float(c.get('talude_corte', 1.0)), float(c.get('talude_aterro', 1.5))   # H por 1 V
        self.hc, self.ha = hc, ha
        passo = float(c.get('malha', 0.25))
        casco = self.mdt.casco
        # ---------------- método 1: malha de prismas (terreno − projeto) com taludes
        x0, y0, x1, y1 = casco.bounds
        xs = np.arange(x0 + passo / 2, x1, passo)
        ys = np.arange(y0 + passo / 2, y1, passo)
        XX, YY = np.meshgrid(xs, ys)
        ZT = np.ma.filled(self.mdt.iz(XX, YY).astype(float), np.nan)
        from shapely import contains_xy, distance
        dentro = contains_xy(self.PLAT, XX, YY)
        pts = np.c_[XX.ravel(), YY.ravel()]
        from shapely import points as _pts
        dist = distance(self.PLAT, _pts(pts)).reshape(XX.shape)
        zp = np.full(XX.shape, np.nan)
        zp[dentro] = self.cota
        fora = ~dentro & ~np.isnan(ZT)
        zc = self.cota + dist / hc                           # talude de corte sobe a partir da borda
        za = self.cota - dist / ha                           # talude de aterro desce
        corte_t = fora & (ZT > zc)
        aterro_t = fora & (ZT < za)
        zp[corte_t] = zc[corte_t]
        zp[aterro_t] = za[aterro_t]
        dz = ZT - zp                                          # + corte, − aterro
        afet = ~np.isnan(dz)
        if np.isnan(ZT[dentro]).any():
            self.rel['erros'].append('Parte da plataforma fica fora do MDT (sem pontos de campo) – levantar a área ou reduzir a plataforma.')
        borda_mdt = (corte_t | aterro_t) & (dist > 0)
        cel = passo * passo
        self.v_corte = float(np.nansum(np.where(afet & (dz > 0), dz, 0)) * cel)
        self.v_aterro = float(-np.nansum(np.where(afet & (dz < 0), dz, 0)) * cel)
        self.area_int = float(afet.sum() * cel)
        self.malha_vol = (XX, YY, dz, passo)
        # taludes que chegam na borda do MDT (não fecharam no terreno levantado)
        ext = casco.exterior
        perto = np.zeros(XX.shape, bool)
        perto[borda_mdt] = distance(ext, _pts(pts[borda_mdt.ravel()])) < passo * 1.5
        if perto.any():
            self.rel['avisos'].append('Talude chega na borda do MDT em alguns trechos: o volume do talude ali está limitado à área levantada.')
        # ---------------- método 2: seções transversais (média das áreas)
        est = float(c.get('estaca', 5.0))
        mrr = self.PLAT.minimum_rotated_rectangle
        q = list(mrr.exterior.coords)
        e1, e2 = np.array(q[1]) - np.array(q[0]), np.array(q[2]) - np.array(q[1])
        eixo, trans = (e1, e2) if np.linalg.norm(e1) >= np.linalg.norm(e2) else (e2, e1)
        u, w = eixo / np.linalg.norm(eixo), trans / np.linalg.norm(trans)
        ctr = np.array(self.PLAT.centroid.coords[0])
        Lx = max(abs(np.dot(np.array(p) - ctr, u)) for p in casco.exterior.coords) + passo
        Ly = max(abs(np.dot(np.array(p) - ctr, w)) for p in casco.exterior.coords) + passo
        secs = []
        for s in np.arange(-Lx, Lx + est / 2, est):
            ts = np.arange(-Ly, Ly + passo / 2, passo)
            P = ctr + np.outer(np.full_like(ts, s), u) + np.outer(ts, w)
            zt = np.ma.filled(self.mdt.iz(P[:, 0], P[:, 1]).astype(float), np.nan)
            dpl = distance(self.PLAT, _pts(P))
            inn = contains_xy(self.PLAT, P[:, 0], P[:, 1])
            zpp = np.where(inn, self.cota, np.nan)
            zcc, zaa = self.cota + dpl / hc, self.cota - dpl / ha
            zpp = np.where(~inn & (zt > zcc), zcc, zpp)
            zpp = np.where(~inn & (zt < zaa), zaa, zpp)
            d = zt - zpp
            ac = float(np.nansum(np.where(d > 0, d, 0)) * passo)
            aa = float(-np.nansum(np.where(d < 0, d, 0)) * passo)
            secs.append((float(s), ac, aa))
        vc2 = sum((a[1] + b[1]) / 2 * (b[0] - a[0]) for a, b in zip(secs[:-1], secs[1:]))
        va2 = sum((a[2] + b[2]) / 2 * (b[0] - a[0]) for a, b in zip(secs[:-1], secs[1:]))
        self.v_corte2, self.v_aterro2, self.secoes = vc2, va2, secs
        dc = (vc2 - self.v_corte) / self.v_corte * 100 if self.v_corte else 0
        da = (va2 - self.v_aterro) / self.v_aterro * 100 if self.v_aterro else 0
        self.rel['conferencias'].append(f'Corte: prismas {fa(self.v_corte)} m³ × seções {fa(vc2)} m³ ({fa(dc)} %) · '
                                        f'Aterro: prismas {fa(self.v_aterro)} m³ × seções {fa(va2)} m³ ({fa(da)} %).')
        if max(abs(dc), abs(da)) > 5 and min(self.v_corte, self.v_aterro) > 1:
            self.rel['avisos'].append('Diferença acima de 5 % entre os métodos: reduzir o estaqueamento das seções ou conferir o MDT.')

    def _desenhar_extra(self):
        """faixas de corte/aterro vetoriais (contorno preenchido), recortadas na janela da planta; linha de passagem 0,00"""
        F = self.F
        XX, YY, dz, passo = self.malha_vol
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
        lim = max(float(np.nanmax(np.abs(dz))) if np.isfinite(dz).any() else 1.0, 0.01)
        self.lim_dz = lim
        niv = np.linspace(-lim, lim, 13)
        self.niveis_dz = niv
        cm = plt.get_cmap('RdBu_r')
        E0, N0, x0, y0, sc = F.janela
        W = self.WIN.bounds
        jan = box(E0 + (W[0] - x0) * sc, N0 + (W[1] - y0) * sc, E0 + (W[2] - x0) * sc, N0 + (W[3] - y0) * sc)
        cs = plt.contourf(XX, YY, np.ma.masked_invalid(dz), levels=niv)
        for k, path in enumerate(cs.get_paths()):
            rings = [Polygon(r) for r in path.to_polygons() if len(r) >= 4]
            rings = [r for r in rings if r.is_valid and r.area > 1e-6]
            rings.sort(key=lambda r: -r.area)
            polys = []
            for r in rings:                                 # par/ímpar: anel dentro de um polígono vira furo
                dono = next((pp for pp in polys if pp['ext'].contains(r)), None)
                if dono and len(dono['furos']) % 2 == 0 and not any(f.contains(r) for f in dono['furos']):
                    dono['furos'].append(r)
                else:
                    polys.append({'ext': r, 'furos': []})
            meio = (niv[k] + niv[k + 1]) / 2
            rgb = tuple(int(255 * x) for x in cm(0.5 + meio / lim / 2)[:3])
            for pp in polys:
                g = Polygon(pp['ext'].exterior.coords, [f.exterior.coords for f in pp['furos']]).buffer(0).intersection(jan)
                for parte in getattr(g, 'geoms', [g]):
                    if parte.geom_type == 'Polygon' and parte.area > 1e-6:
                        F.hatch_geom(Polygon(F.mmv(list(parte.exterior.coords)), [F.mmv(list(r.coords)) for r in parte.interiors]),
                                     'CORTE_ATERRO', rgb)
        plt.close('all')
        cs = plt.contour(XX, YY, np.ma.masked_invalid(dz), levels=[0.0])
        for sg in cs.allsegs[0]:
            if len(sg) > 1:
                g = LineString([tuple(p) for p in sg]).intersection(jan)
                for parte in getattr(g, 'geoms', [g]):
                    if parte.geom_type == 'LineString' and len(parte.coords) > 1:
                        F.pline(F.mmv(list(parte.coords)), 'PASSAGEM')
        plt.close('all')
        F.pline(F.mmv(list(self.PLAT.exterior.coords)), 'PLATAFORMA', closed=True)

    def _altura_quadro_areas(self):
        return 7.0 + 3.6 * 8 + 3.0

    def _quadro_areas(self, QB):
        F, c = self.F, self.cfg
        y = _quadro(F, *QB, 'QUADRO DE VOLUMES') - 3.4
        h = 1.45
        emp, con = c.get('empolamento'), c.get('contracao')
        L = [('Cota da plataforma', f'{fa(self.cota)} m'), ('Taludes (V:H)', f'corte 1:{fa(self.hc)} · aterro 1:{fa(self.ha)}'),
             ('Área de intervenção', f'{fa(self.area_int)} m²'),
             ('Volume de corte (prismas)', f'{fa(self.v_corte)} m³'), ('Volume de aterro (prismas)', f'{fa(self.v_aterro)} m³'),
             ('Seções: corte / aterro', f'{fa(self.v_corte2)} / {fa(self.v_aterro2)} m³')]
        saldo = self.v_corte - self.v_aterro
        L.append(('Saldo (prismas)', f"{fa(abs(saldo))} m³ – {'bota-fora' if saldo > 0 else 'empréstimo'}"))
        if emp or con:
            L.append(('Corrigido', f"corte × {fa(float(emp or 1), 3)} = {fa(self.v_corte * float(emp or 1))} m³; aterro ÷ {fa(float(con or 1), 3)} = "
                                   f"{fa(self.v_aterro / float(con or 1))} m³"))
        else:
            L.append(('Tipo de volume', 'geométrico (in situ), sem empolamento'))
        for lab, v in L:
            F.text(QB[0] + 3, y, lab, h, bold=lab.startswith(('Volume', 'Saldo')))
            F.text(QB[2] - 3, y, _cabe(v, h, QB[2] - QB[0] - 50), h, al='MR', bold=lab.startswith(('Volume', 'Saldo')))
            y -= 3.6

    def _convencoes_rural(self, VB):
        F = self.F
        y = _quadro(F, *VB, 'LEGENDA – CORTE (+) E ATERRO (−)') - 4.0
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
        lim = getattr(self, 'lim_dz', 1.0)
        niv = getattr(self, 'niveis_dz', np.linspace(-lim, lim, 13))
        cm = plt.get_cmap('RdBu_r')
        faixas = list(range(len(niv) - 2, -1, -1))          # todas as faixas, de cima (corte) para baixo (aterro)
        dy = min(3.2, (y - VB[1] - 2) / max(len(faixas) - 1, 1))
        for j, k in enumerate(faixas):
            a_, b_ = niv[k], niv[k + 1]
            meio = (a_ + b_) / 2
            rgb = tuple(int(255 * x) for x in cm(0.5 + meio / lim / 2)[:3])
            bx, by = VB[0] + 4, y - j * dy
            F.hatch([[(bx, by - 1.1), (bx + 8, by - 1.1), (bx + 8, by + 1.1), (bx, by + 1.1)]], 'CORTE_ATERRO', rgb)
            F.text(bx + 11, by, f"{fa(a_)} a {fa(b_)} m" + (' (corte)' if meio > 0 else ' (aterro)'), 1.3)
        bx = VB[0] + 55
        for j, (lay, txt) in enumerate((('PERIMETRO', 'Perímetro do imóvel'), ('PLATAFORMA', 'Plataforma'), ('PASSAGEM', 'Linha de passagem 0,00 m'))):
            F.line((bx, y - j * 4.0), (bx + 8, y - j * 4.0), lay)
            F.text(bx + 11, y - j * 4.0, txt, 1.35)

    def notas_auto(self):
        c = self.cfg
        lv = c.get('levantamento_info', {})
        n = [f"Sistema de referência SIRGAS 2000 – UTM Fuso {val(c, 'fuso')} (MC {val(c, 'mc')}); cotas do levantamento ({val(lv, 'datum_vertical')}).",
             f"Terreno natural: TIN com os {len(self.mdt.pontos)} pontos do levantamento ({val(lv, 'metodo')}, {val(lv, 'data')}).",
             f"Projeto: plataforma horizontal na cota {fa(self.cota)} m; taludes de corte 1V:{fa(self.hc)}H e de aterro 1V:{fa(self.ha)}H até o terreno.",
             f"Método 1: malha de prismas de {fa(float(c.get('malha', 0.25)))} m (diferença entre superfícies). Método 2: seções transversais a cada "
             f"{fa(float(c.get('estaca', 5.0)))} m (média das áreas). Volumes geométricos (in situ)" +
             (' corrigidos pelos fatores informados.' if c.get('empolamento') or c.get('contracao') else ', sem empolamento/contração.')]
        n += c.get('notas_extra', [])
        n.append('Peça técnica conforme ' + c.get('normas', 'ABNT NBR 13.133.'))
        return n

def _fundo_branco_textos(pr):
    """mapa colorido (declividade/volumetria): textos da planta com fundo branco para não ficarem sobre a cor"""
    for p in pr.F.prims:
        if p['t'] == 'tx' and p['lay'] in ('TEXTO_MEDIDAS', 'TEXTO_AZIMUTE', 'TEXTO_CONFRONTANTES', 'TEXTO_VERTICES', 'VIA_TEXTO',
                                           'TEXTO_AREA', 'TEXTO_LOTES'):
            p['mask'] = True
