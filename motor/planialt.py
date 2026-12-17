"""Motor da prancha planialtimétrica – Gerador de Plantas ALTO GEO (folha 01 planta, folha 02 perfil e vistas 3D; A3 a A0).

Uso:  python -m motor.planialt config.json
Entrada: levantamento (DXF/TXT/KML/KMZ, via leitor.py) + config JSON com os dados que o agrimensor informou.
Saída:  PDF + DXF iguais, relatório de conferências e lista de pendências.
Nada é inventado: o que não vier no levantamento ou no config sai como [A PREENCHER] em vermelho.
"""
import json
import math
import os
import sys

import numpy as np
from shapely import affinity
from shapely.geometry import LineString, MultiPoint, Point, Polygon, box
from shapely.ops import linemerge, unary_union

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import leitor                                   # noqa: E402
from motor import calc                          # noqa: E402
from motor.calc import fa                       # noqa: E402
from motor.folha import Folha, legivel, salvar_dxf, tw   # noqa: E402
from motor.mdt import MDT                       # noqa: E402

AP = '[A PREENCHER]'
RED = (220, 0, 0)
ESCALAS = (100, 200, 250, 500, 750, 1000, 1500, 2000, 2500, 5000)
FOLHAS_P = {'A3': (420.0, 297.0), 'A2': (594.0, 420.0), 'A1': (841.0, 594.0), 'A0': (1189.0, 841.0)}
LARG_COLUNA = {'A3': 122.0, 'A2': 140.0, 'A1': 160.0, 'A0': 180.0}

EMPRESA = ['CRISTIANO CAVALHEIRO ASSESSORIA TOPOGRAFIA E PERÍCIA RURAL LTDA', 'CNPJ nº 51.081.090/0001-23',
           'Rua 222, nº 357, Meia Praia, Itapema/SC', 'Rua General Portinho, nº 2087, Centro, Cachoeira do Sul/RS',
           'Fone: (47) 98898-8745 / (51) 99920-7592', 'topografiaepericia@gmail.com']
RT = ('CRISTIANO TEIXEIRA CAVALHEIRO – Eng. Agrimensor', 'CREA/RS 172826 / CRT/RS 02260316085')


def val(d, k, default=AP):
    v = d.get(k)
    return v if v not in (None, '') else default


class Prancha:
    def __init__(self, cfg, base_dir='.'):
        self.cfg = cfg
        self.base = base_dir
        self.rel = dict(erros=[], avisos=[], pendencias=[], presumidos=list(cfg.get('presumidos', [])), conferencias=[])

    # ================================================================== dados
    def carregar(self):
        c = self.cfg
        lev = leitor.ler(os.path.join(self.base, c['levantamento']))
        self.lev = lev
        self.rel['avisos'] += ['Leitura: ' + a for a in lev['avisos']]
        self.epsg = int(c.get('epsg') or lev['crs'].split(':')[1])
        self.PT = {}
        for p in lev['pontos']:
            self.PT.setdefault(p['n'], p)
        # perímetro (nomes de pontos ou coordenadas), sentido horário a partir da frente
        V = []
        for k, item in enumerate(c['perimetro']):
            E, N, Z = self.xyz(item)
            conf = c['confrontantes'][k] if k < len(c.get('confrontantes', [])) else {}
            V.append(dict(v=f'V{k + 1:02d}', campo=item if isinstance(item, str) else '', E=E, N=N, Z=Z,
                          conf=val(conf, 'nome'), conf_doc=conf.get('doc', '')))
        self.per = calc.perimetro(V, self.epsg)
        self.V = V
        self.LOT = self.per['poligono']
        self.rel['erros'] += self.per['erros']
        self.rel['conferencias'].append(
            f"Área (Gauss) {fa(self.per['area'])} m² | perímetro {fa(self.per['perimetro'])} m | "
            f"soma dos ângulos {self.per['soma_ang']:.6f}° = {(len(V) - 2) * 180}° | fechamento {self.per['fechamento']:.2e} m")
        for s in calc.pontos_suspeitos(lev['pontos']):
            self.rel['avisos'].append(f'Pontos {s[0]} e {s[1]} a {s[2]:.2f} m com desnível de {s[3]:.2f} m – conferir.')
        exc = set(c.get('excluir_mdt', []))
        for s in calc.picos([p for p in lev['pontos'] if p['n'] not in exc]):
            self.rel['avisos'].append(f'Ponto {s[0]} (cota {fa(s[1])}) foge da média dos vizinhos ({fa(s[2])}) – manter ou excluir?')
        # via
        via = c.get('via') or {}
        self.via = {k: [self.xyz(q)[:2] for q in via[k]] for k in ('alinhamento', 'meio_fio', 'meio_fio_oposto', 'alinhamento_oposto') if via.get(k)}
        self.eixo = None
        if 'alinhamento' in self.via and 'alinhamento_oposto' in self.via:
            self.eixo = linha_media(self.via['alinhamento'], self.via['alinhamento_oposto'])
        # MDT e curvas
        reg = [self.LOT]
        if 'alinhamento' in self.via and 'alinhamento_oposto' in self.via:
            reg.append(Polygon(self.via['alinhamento'] + self.via['alinhamento_oposto'][::-1]).buffer(0))
        area_util = unary_union(reg)
        # pontos muito longe do terreno e da via (ex.: só para medir a esquina) não entram no MDT – listados para conferência
        dist_max = c.get('mdt_distancia_max', 15.0)
        longe = [p['n'] for p in lev['pontos'] if p['n'] not in exc and p.get('Z') is not None
                 and area_util.distance(Point(p['E'], p['N'])) > dist_max]
        if longe:
            self.rel['avisos'].append(f'Pontos a mais de {fa(dist_max)} m do terreno/via fora do MDT (confirmar): ' + ', '.join(sorted(set(longe))))
        self.mdt = MDT(lev['pontos'], excluir=exc | set(longe))
        for a, b, za, zb in sorted(set(self.mdt.descartados)):
            self.rel['avisos'].append(f'Ponto {a} (cota {fa(za)}) na mesma posição de {b} (cota {fa(zb)}): usado só {b} no MDT – conferir.')
        self.REGIAO = area_util.intersection(self.mdt.casco)
        eq = c.get('equidistancia', 0.5)
        self.curvas = self.mdt.curvas(self.REGIAO, eq, c.get('mestra', 2.5))
        if self.mdt.cruzamentos:
            self.rel['erros'].append(f'{self.mdt.cruzamentos} cruzamento(s) de curvas de nível – conferir pontos com cota duvidosa.')
        self.rel['conferencias'].append(f'MDT: {len(self.mdt.pontos)} pontos, {len(self.mdt.tri.triangles)} triângulos; '
                                        f'{len(self.curvas)} trechos de curva sem cruzamento')

    def xyz(self, item):
        if isinstance(item, str):
            p = self.PT[item]
            return p['E'], p['N'], p.get('Z')
        return float(item[0]), float(item[1]), (float(item[2]) if len(item) > 2 else None)

    # ================================================================== prancha
    def _folha_escolhida(self):
        """folha pedida pelo profissional (A3 a A0) ou automática: A3, e folha maior quando a tabela analítica
        não deixa espaço para a planta (regra do caso Vortex)"""
        pedida = str(self.cfg.get('folha') or '').upper()
        if pedida in FOLHAS_P:
            return pedida
        if pedida:
            self.rel['avisos'].append(f'Folha {pedida} não disponível no planialtimétrico (A3, A2, A1 ou A0); usada a automática.')
        for nome in ('A3', 'A2', 'A1', 'A0'):
            W, H = FOLHAS_P[nome]
            if H - 10.0 - (10.0 + self._altura_tabela() + 5.0) >= 170.0:
                return nome
        return 'A0'

    def _altura_tabela(self):
        return max(47.0, 6.0 + (len(self.V) + 1) * 4.6 + 8.0)

    def montar(self):
        nome = self._folha_escolhida()
        W, H = FOLHAS_P[nome]
        self.folha_nome, self.W, self.H = nome, W, H
        F = Folha(W, H, 'FOLHA 01')
        self.F = F
        self.MOLD = box(25, 10, W - 10, H - 10)
        F.rect(0, 0, W, H, 'PRANCHA_LINHAS')
        F.rect(25, 10, W - 10, H - 10, 'PRANCHA_MOLDURA')
        self.RC1 = W - 10.0
        self.RC0 = self.RC1 - LARG_COLUNA[nome]
        self.TB = (25.0, 10.0, self.RC0 - 5.0, 10.0 + self._altura_tabela())
        self.FR = (25.0, self.TB[3] + 5.0, self.RC0 - 5.0, H - 10.0)
        self.BAND = 17.0
        self._caixas_coluna()
        self._escala_e_janela()
        self._planta()
        self._tabela()
        self._situacao()
        self._confrontacoes()
        self._convencoes()
        self._notas()
        self.n_folhas = 2 if self.cfg.get('folha2', True) else 1
        self._carimbo(f'01/{self.n_folhas:02d} - {nome}')
        self._conferir_layout()
        if self.n_folhas == 2:
            from motor import folha2
            folha2.montar(self)

    def _caixas_coluna(self):
        """quadros da coluna da direita, de baixo para cima; a sobra das folhas maiores vai para notas,
        convenções, confrontações e, principalmente, para a imagem de situação"""
        RC0, RC1, H = self.RC0, self.RC1, self.H
        extra = H - 297.0
        self.KB = (RC0, 10.0, RC1, 96.0)
        nb1 = 101.0 + 46.0 + extra * 0.22
        self.NB = (RC0, 101.0, RC1, nb1)
        vb1 = nb1 + 5.0 + 33.0 + extra * 0.08
        self.VB = (RC0, nb1 + 5.0, RC1, vb1)
        cb1 = vb1 + 5.0 + 23.0 + extra * 0.12
        self.CB = (RC0, vb1 + 5.0, RC1, cb1)
        self.LB = (RC0, cb1 + 5.0, RC1, H - 10.0)

    # ---------------------------------------------------------------- escala e janela
    def _escala_e_janela(self):
        F, FR = self.F, self.FR
        wx, wy = FR[2] - FR[0] - 8, FR[3] - FR[1] - self.BAND - 8
        x0, y0, x1, y1 = self.LOT.bounds
        esc = self.cfg.get('escala')
        if not esc:
            esc = next(e for e in ESCALAS if (x1 - x0) * 1000 / e <= 0.75 * wx and (y1 - y0) * 1000 / e <= 0.75 * wy)
        self.esc = esc
        self.SC = esc / 1000.0
        # centro: terreno + via em frente ao terreno
        zona = self.LOT.buffer(0.001)
        for ln in self.via.values():
            g = LineString(ln).intersection(self.LOT.buffer(8))
            if not g.is_empty:
                zona = zona.union(g.buffer(0.001))
        cx = (zona.bounds[0] + zona.bounds[2]) / 2
        cy = (zona.bounds[1] + zona.bounds[3]) / 2
        mx, my = (FR[0] + FR[2]) / 2, (FR[1] + self.BAND + FR[3]) / 2
        F.set_janela(cx, cy, mx, my, self.SC)
        self.WIN = box(FR[0], FR[1] + self.BAND, FR[2], FR[3])
        self.WIN_IN = self.WIN.buffer(-2.0)

    # ---------------------------------------------------------------- planta
    def _planta(self):
        F, c, SC = self.F, self.cfg, self.SC
        FR, WIN = self.FR, self.WIN
        F.rect(*FR, lay='PRANCHA_MOLDURA')
        F.line((FR[0], FR[1] + self.BAND), (FR[2], FR[1] + self.BAND), 'PRANCHA_MOLDURA')
        clip = lambda pts: _clip(F.mmv(pts), WIN)
        LOTm = Polygon(F.mmv(list(self.LOT.exterior.coords)))
        self.LOTm = LOTm
        hard = F.hard
        # passeios e pista
        v = self.via
        if 'alinhamento' in v and 'meio_fio' in v:
            F.hatch_geom(Polygon(F.mmv(v['alinhamento'] + v['meio_fio'][::-1])).buffer(0).intersection(WIN), 'PASSEIO', (228, 228, 228))
        if 'meio_fio_oposto' in v and 'alinhamento_oposto' in v:
            F.hatch_geom(Polygon(F.mmv(v['meio_fio_oposto'] + v['alinhamento_oposto'][::-1])).buffer(0).intersection(WIN), 'PASSEIO', (228, 228, 228))
        if 'meio_fio' in v and 'meio_fio_oposto' in v:
            F.hatch_geom(Polygon(F.mmv(v['meio_fio'] + v['meio_fio_oposto'][::-1])).buffer(0).intersection(WIN), 'PISTA', (244, 244, 244))
        F.hatch_geom(LOTm, 'PERIMETRO_FUNDO', (253, 236, 236))
        # grade UTM contínua
        gstep = {100: 5, 200: 10, 250: 10, 500: 20, 750: 25, 1000: 50, 1500: 50, 2000: 100, 2500: 100, 5000: 200}[self.esc]
        self.gstep = gstep
        E0, N0, x0, y0, s = F.janela
        Emin, Emax = E0 + (FR[0] - x0) * s, E0 + (FR[2] - x0) * s
        Nmin, Nmax = N0 + (FR[1] + self.BAND - y0) * s, N0 + (FR[3] - y0) * s
        self.grade = (Emin, Emax, Nmin, Nmax)
        for Eg in np.arange(math.ceil(Emin / gstep) * gstep, Emax, gstep):
            F.line(F.mm(Eg, Nmin), F.mm(Eg, Nmax), 'GRADE_UTM')
        for Ng in np.arange(math.ceil(Nmin / gstep) * gstep, Nmax, gstep):
            F.line(F.mm(Emin, Ng), F.mm(Emax, Ng), 'GRADE_UTM')
        # curvas de nível
        for cv in self.curvas:
            for seg in clip(cv['coords']):
                F.pline(seg, 'CN_MESTRA' if cv['mestra'] else 'CN_INTERMEDIARIA', z=cv['z'])
        self.CLm = [(cv, LineString(F.mmv(cv['coords']))) for cv in self.curvas]
        # linhas da via
        for k, lay in (('alinhamento', 'ALINHAMENTO_PREDIAL'), ('alinhamento_oposto', 'ALINHAMENTO_PREDIAL'),
                       ('meio_fio', 'MEIO_FIO'), ('meio_fio_oposto', 'MEIO_FIO')):
            if k in v:
                for seg in clip(v[k]):
                    F.pline(seg, lay)
                    hard.append(LineString(seg))
        if self.eixo:
            for seg in clip(self.eixo):
                F.pline(seg, 'EIXO_VIA')
                hard.append(LineString(seg))
        # perímetro e vértices
        F.pline(list(LOTm.exterior.coords), 'PERIMETRO', closed=True)
        hard.append(LOTm.exterior)
        for vv in self.V:
            p = F.mm(vv['E'], vv['N'])
            F.circle(p, 0.7, 'VERTICES')
            F.ocupar(Point(p).buffer(1.0))
        # pontos levantados
        esp = {c.get('rn'), c.get('dreno')} | set(c.get('excluir_mdt', []))
        vxy = [(vv['E'], vv['N']) for vv in self.V]
        self.SP = []
        for o in self.mdt.pontos:
            if o['n'] in esp or min(math.dist((o['E'], o['N']), q) for q in vxy) < 0.05:
                continue
            p = F.mm(o['E'], o['N'])
            if not self.WIN_IN.contains(Point(p)):
                continue
            s_ = 0.35
            F.line((p[0] - s_, p[1]), (p[0] + s_, p[1]), 'PONTOS')
            F.line((p[0], p[1] - s_), (p[0], p[1] + s_), 'PONTOS')
            F.ocupar(Point(p).buffer(0.5))
            self.SP.append((o, p))
        # RN e dreno
        self.RNp = self.DRp = None
        if c.get('rn'):
            o = self.PT[c['rn']]
            p = F.mm(o['E'], o['N'])
            F.circle(p, 1.1, 'RN')
            ang = np.linspace(0, math.pi, 13)
            F.hatch([[(p[0] + 1.1 * math.cos(a), p[1] + 1.1 * math.sin(a)) for a in ang]], 'RN', RED)
            F.line((p[0] - 1.6, p[1]), (p[0] + 1.6, p[1]), 'RN')
            F.ocupar(Point(p).buffer(1.8))
            self.RNp = (o, p)
        if c.get('dreno'):
            o = self.PT[c['dreno']]
            p = F.mm(o['E'], o['N'])
            F.pline([(p[0] - 0.8, p[1] + 0.5), (p[0], p[1] - 0.6), (p[0] + 0.8, p[1] + 0.5)], 'DRENAGEM', closed=True)
            F.ocupar(Point(p).buffer(1.2))
            self.DRp = (o, p)
        # testada (lado V01-V02) e normal para a rua
        P1 = np.array(F.mm(self.V[0]['E'], self.V[0]['N']))
        P2 = np.array(F.mm(self.V[1]['E'], self.V[1]['N']))
        self.u = (P2 - P1) / np.linalg.norm(P2 - P1)
        nr = np.array([-self.u[1], self.u[0]])
        if LOTm.contains(Point(*((P1 + P2) / 2 + nr * 0.5))):
            nr = -nr
        self.nrm = nr
        self.P1, self.P2 = P1, P2
        self._norte()
        self._recuo_e_cotas_via()
        self._secao()
        self._esquina()
        self._rotulos_vertices()
        self._medidas()
        self._rn_dreno()
        self._textos_via()
        self._texto_area()
        self._confrontantes_planta()
        self._cotas_curvas()
        self._cotas_pontos()
        self._grade_rotulos()
        self._faixa_titulo()

    # ---------------------------------------------------------------- norte
    def _norte(self):
        F, FR = self.F, self.FR
        gam = self.per['convergencia']
        gs = round(abs(gam) * 3600)
        gtxt = f"{'−' if gam < 0 else ''}{gs // 3600}°{gs % 3600 // 60:02d}'{gs % 60:02d}\""
        t1, t2 = 'Norte da Quadrícula UTM', f'Conv. meridiana γ = {gtxt}'
        wt = max(tw(t1, 1.5), tw(t2, 1.5))
        mx, my = 12.0, 10.0                                   # afastada da moldura: nunca colada no topo nem no canto
        topo, base = FR[3] - my - 20, FR[1] + self.BAND + my + 8
        dx = (FR[2] - FR[0]) / 4
        cands = [(FR[2] - mx - wt / 2, topo), (FR[2] - mx - wt / 2 - dx * 0.5, topo), (FR[0] + mx + wt / 2, topo),
                 (FR[2] - mx - wt / 2, topo - 25), (FR[0] + mx + wt / 2, topo - 25),
                 (FR[2] - mx - wt / 2, base), (FR[0] + mx + wt / 2, base), (FR[2] - mx - wt / 2 - dx, topo)]
        for cx, cy in cands:
            g = box(cx - wt / 2 - 1.5, cy - 8, cx + wt / 2 + 1.5, cy + 20)
            if F.livre(g, self.WIN_IN) and not g.intersects(self.LOTm.buffer(3)):
                break
        else:
            cx, cy = cands[0]
            g = box(cx - wt / 2 - 1.5, cy - 8, cx + wt / 2 + 1.5, cy + 20)
            self.rel['erros'].append('Sem espaço livre para a seta NQ.')
        F.hatch([[(cx, cy + 13), (cx - 3, cy), (cx, cy + 3)]], 'NORTE', (0, 0, 0))
        F.pline([(cx, cy + 13), (cx + 3, cy), (cx, cy + 3), (cx, cy + 13)], 'NORTE')
        F.text(cx, cy + 16.5, 'NQ', 3.0, 'NORTE', al='MC', bold=True)
        F.text(cx, cy - 3.0, t1, 1.5, 'NORTE', al='MC')
        F.text(cx, cy - 5.6, t2, 1.5, 'NORTE', al='MC')
        F.ocupar(g)

    # ---------------------------------------------------------------- via: cotas, recuo, afastamento
    def hit(self, base, line_m):
        r = LineString([tuple(base - self.nrm * 60), tuple(base + self.nrm * 120)])
        g = r.intersection(line_m)
        if g.is_empty:
            return None
        if g.geom_type != 'Point':
            g = min(g.geoms, key=lambda q: q.distance(Point(*base)))
        return np.array([g.x, g.y])

    def _cadeia(self, pts, h=1.5):
        """cadeia de cotas perpendicular à testada; valores em metros reais"""
        F = self.F
        F.line(tuple(pts[0]), tuple(pts[-1]), 'VIA_COTA')
        tk = (self.u + self.nrm) / math.sqrt(2) * 0.8
        for p in pts:
            F.line(tuple(p - tk), tuple(p + tk), 'VIA_COTA')
        rot = legivel(math.degrees(math.atan2(self.nrm[1], self.nrm[0])))
        for a, b in zip(pts[:-1], pts[1:]):
            val_m = float(np.linalg.norm(b - a)) * self.SC
            s = fa(val_m)
            mm = (a + b) / 2
            seg = float(np.linalg.norm(b - a))
            d = (b - a) / seg
            ok = False
            for hh in (h, 1.25, 1.1):
                for al in (0, 0.5, -0.5, 1.0, -1.0, 1.5, -1.5, 2.0, -2.0, 2.5, -2.5):
                    if abs(al) > seg / 2 - 0.3 and al:
                        continue
                    for side in (-1.3, 1.3, -2.2, 2.2, -3.1, 3.1, -4.0, 4.0, -5.0, 5.0):
                        cc = mm + d * al + self.u * side
                        g = F.caixa(cc[0], cc[1], s, hh, rot, 'MC', pad=0.15)
                        if F.livre(g, self.WIN_IN):
                            F.text(cc[0], cc[1], s, hh, 'VIA_COTA', rot=rot, al='MC', mask=True, pad=0.15)
                            ok = True
                            break
                    if ok:
                        break
                if ok:
                    break
            if not ok:
                self.rel['erros'].append(f'Cota da via {s} m sem espaço.')
        seg = LineString([tuple(pts[0]), tuple(pts[-1])])
        F.ocupar(seg.buffer(0.3))
        F.hard.append(seg)

    def _recuo_e_cotas_via(self):
        F, c, v = self.F, self.cfg, self.via
        self.larguras = {}
        if not all(k in v for k in ('alinhamento', 'meio_fio', 'meio_fio_oposto', 'alinhamento_oposto')):
            return
        L = {k: LineString(F.mmv(v[k])) for k in v}
        Ex = LineString(F.mmv(self.eixo))
        base = np.array(F.mm(*c['via']['cota_em'])) if c['via'].get('cota_em') else (self.P1 + self.P2) / 2
        pts = [self.hit(base, L['alinhamento']), self.hit(base, L['meio_fio']), self.hit(base, Ex),
               self.hit(base, L['meio_fio_oposto']), self.hit(base, L['alinhamento_oposto'])]
        if any(p is None for p in pts):
            self.rel['erros'].append('Cadeia de cotas da via: a perpendicular não cruza todas as linhas da via.')
            return
        d = [float(np.linalg.norm(b - a)) * self.SC for a, b in zip(pts[:-1], pts[1:])]
        self.larguras = dict(passeio=d[0], pista=d[1] + d[2], passeio_oposto=d[3],
                             caixa=float(np.linalg.norm(pts[4] - pts[0])) * self.SC,
                             eixo_testada=float(np.linalg.norm(pts[2] - pts[0])) * self.SC)
        self._cadeia(pts)
        # recuo viário e afastamento (Consulta de Viabilidade) medidos do eixo
        rc = c.get('recuo') or {}
        self.RV_AREA = None
        if rc.get('dist_eixo'):
            exl = LineString(self.eixo)

            def off(dist):
                cand = [exl.offset_curve(dist), exl.offset_curve(-dist)]
                g = min(cand, key=lambda q: q.distance(self.LOT.centroid))
                return g if g.geom_type == 'LineString' else linemerge(g)
            RV = off(rc['dist_eixo'])
            rv_poly = self.LOT.intersection(exl.buffer(rc['dist_eixo'], cap_style=2))
            self.RV_AREA = rv_poly.area
            F.hatch_geom(Polygon(F.mmv(list(rv_poly.exterior.coords))) if rv_poly.geom_type == 'Polygon' else rv_poly, 'RECUO_FUNDO', (250, 230, 250))
            lines = [(RV, 'RECUO_VIARIO', f"RECUO VIÁRIO – {fa(rc['dist_eixo'])} m DO EIXO")]
            if rc.get('afastamento'):
                lines.append((off(rc['afastamento']), 'AFASTAMENTO', f"AFASTAMENTO DA EDIFICAÇÃO – {fa(rc['afastamento'])} m DO EIXO"))
            self.RV_FULL = [l[0] for l in lines]
            for gl, lay, txt in lines:
                gi = gl.intersection(self.LOT)
                for part in ([gi] if gi.geom_type == 'LineString' else [q for q in getattr(gi, 'geoms', []) if q.geom_type == 'LineString']):
                    pm = F.mmv(list(part.coords))
                    F.pline(pm, lay)
                    F.hard.append(LineString(pm))
                    self._rotulo_sobre(LineString(pm), txt, 1.25, 'RECUO_TEXTO')
            base2 = (self.P1 + self.P2) / 2 - self.u * 2.5 * 1.0
            k = [self.hit(base2, Ex), self.hit(base2, L['alinhamento'])] + [self.hit(base2, LineString(F.mmv(list(g.coords)))) for g in self.RV_FULL]
            if all(p is not None for p in k):
                self._cadeia(k)

    def _rotulo_sobre(self, ls, txt, h, lay):
        """texto paralelo a uma linha, ao lado dela, dentro do terreno"""
        F = self.F
        for fr in np.arange(0.5, 0.0, -0.04).tolist() + np.arange(0.54, 1.0, 0.04).tolist():
            p = ls.interpolate(fr, normalized=True)
            p1 = ls.interpolate(max(0, fr - 0.03), normalized=True)
            p2 = ls.interpolate(min(1, fr + 0.03), normalized=True)
            rot = legivel(math.degrees(math.atan2(p2.y - p1.y, p2.x - p1.x)))
            dd = np.array([math.cos(math.radians(rot)), math.sin(math.radians(rot))])
            pp = np.array([-dd[1], dd[0]])
            for off in (1.3, -1.3, 1.8, -1.8):
                cc = np.array([p.x, p.y]) + pp * off
                g = F.caixa(cc[0], cc[1], txt, h, rot, 'MC')
                if self.LOTm.buffer(-0.3).contains(g) and F.livre(g):
                    F.text(cc[0], cc[1], txt, h, lay, rot=rot, al='MC', mask=True)
                    return True
        self.rel['erros'].append(f'Rótulo "{txt}" sem espaço.')
        return False

    # ---------------------------------------------------------------- seção A-A
    def _secao(self):
        F, c = self.F, self.cfg
        sc = c.get('secao')
        self.SEC = None
        V = self.V
        if sc and len(V) >= 4:
            a = np.array([V[0]['E'], V[0]['N']]) + (np.array([V[1]['E'], V[1]['N']]) - np.array([V[0]['E'], V[0]['N']])) * sc['testada_frac']
            b = np.array([V[3]['E'], V[3]['N']]) + (np.array([V[2]['E'], V[2]['N']]) - np.array([V[3]['E'], V[3]['N']])) * sc['fundos_frac']
        elif c.get('folha2', True):
            # seção não marcada: do meio da testada, perpendicular a ela, até os fundos (posição presumida, ajustável pelo chat)
            a = (np.array([V[0]['E'], V[0]['N']]) + np.array([V[1]['E'], V[1]['N']])) / 2
            t = np.array([V[1]['E'] - V[0]['E'], V[1]['N'] - V[0]['N']])
            nrm = np.array([-t[1], t[0]]) / np.linalg.norm(t)
            if not self.LOT.buffer(1e-6).contains(Point(*(a + nrm * 0.05))):
                nrm = -nrm
            h = LineString([tuple(a + nrm * 1e-3), tuple(a + nrm * 1e5)]).intersection(self.LOT.exterior)
            pts = [h] if h.geom_type == 'Point' else [q for q in getattr(h, 'geoms', []) if q.geom_type == 'Point']
            if not pts:
                return
            q = min(pts, key=lambda q: q.distance(Point(*a)))
            b = np.array([q.x, q.y])
            self.rel['presumidos'].append('Seção A-A presumida: do meio da testada até os fundos, perpendicular à frente '
                                          '(para mudar, informe secao.testada_frac e secao.fundos_frac).')
        else:
            return
        sd = (a - b) / np.linalg.norm(a - b)
        ini = b
        fim = a
        if 'alinhamento_oposto' in self.via:
            h = LineString([tuple(b), tuple(b + sd * 200)]).intersection(LineString(self.via['alinhamento_oposto']))
            if not h.is_empty:
                fim = np.array([h.x, h.y]) if h.geom_type == 'Point' else np.array(h.geoms[0].coords[0])
        self.SEC = LineString([tuple(fim), tuple(ini)])
        pa, pb = np.array(F.mm(*fim)), np.array(F.mm(*ini))
        F.pline([tuple(pa), tuple(pb)], 'SECAO')
        F.hard.append(LineString([tuple(pa), tuple(pb)]))
        dm = (pa - pb) / np.linalg.norm(pa - pb)
        for end, sg in ((pa, 1), (pb, -1)):
            cc = end + dm * sg * 2.2
            F.circle(tuple(cc), 1.4, 'SECAO_TEXTO')
            F.line(tuple(end), tuple(end + dm * sg * 0.8), 'SECAO')
            F.text(cc[0], cc[1], 'A', 1.6, 'SECAO_TEXTO', al='MC', bold=True, ocupa=False)
            F.ocupar(Point(*cc).buffer(1.9))

    # ---------------------------------------------------------------- distância até a esquina
    def _esquina(self):
        F, c = self.F, self.cfg
        es = c.get('esquina')
        self.D_ESQ = None
        if not es:
            return
        Ce = np.array(self.xyz(es['ponto'])[:2])
        V1 = np.array([self.V[0]['E'], self.V[0]['N']])
        self.D_ESQ = float(np.linalg.norm(Ce - V1))
        pA = self.P1
        pC = np.array(F.mm(*Ce))
        dv = (pC - pA) / np.linalg.norm(pC - pA)
        inside = self.WIN.buffer(-3).contains(Point(*pC))
        if inside:
            pB = pC
        else:
            e = LineString([tuple(pA), tuple(pC)]).intersection(self.WIN.buffer(-3).exterior)
            pB = np.array([e.x, e.y]) if e.geom_type == 'Point' else np.array(e.geoms[0].coords[0])
        tk = (self.u + self.nrm) / math.sqrt(2) * 0.8
        F.line(tuple(pA - tk), tuple(pA + tk), 'DIST_ESQUINA')
        pr = np.array([-dv[1], dv[0]])
        ah = 2.2
        F.hatch([[tuple(pB), tuple(pB - dv * ah + pr * ah * 0.33), tuple(pB - dv * ah - pr * ah * 0.33)]], 'DIST_ESQUINA', (40, 40, 40))
        if not inside:
            zc = pB - dv * 9.0
            zz = [tuple(zc + dv * a + pr * o) for a, o in ((-3.0, 0), (-1.5, 0), (-0.8, 2.4), (0.8, -2.4), (1.5, 0), (3.0, 0))]
            F.pline(zz, 'DIST_ESQUINA')
            F.ocupar(LineString(zz).buffer(0.4))
        rot = legivel(math.degrees(math.atan2(dv[1], dv[0])))
        rua = es.get('rua', '')
        L1 = (f'{fa(self.D_ESQ)} m ATÉ A ESQUINA', 1.9, True)
        L2 = ('(do V01, pelo alinhamento predial, até o meio-fio', 1.3, False)
        L3 = (f'da {titulo(rua)})' if rua else 'da via transversal)', 1.3, False)
        side = -self.nrm if np.dot(-self.nrm, pr) else -self.nrm
        ok = False
        wmax = max(tw(s, h, b) for s, h, b in (L1, L2, L3))
        _sp = np.arange(8.0 + wmax / 2, float(np.linalg.norm(pB - pA)) - wmax / 2 - 12, 0.5)
        for sh in sorted(_sp, key=lambda q: abs(q - (_sp[0] + _sp[-1]) / 2)) if len(_sp) else []:
            gs = []
            for (s, h, b), off in zip((L1, L2, L3), (1.9, 4.6, 6.6)):
                cc = pA + dv * sh + side * off
                gs.append((cc, F.caixa(cc[0], cc[1], s, h, rot, 'MC', b), s, h, b))
            if all(F.livre(g, self.WIN_IN) for _, g, *_ in gs):
                for cc, g, s, h, b in gs:
                    F.text(cc[0], cc[1], s, h, 'DIST_ESQUINA', rot=rot, al='MC', bold=b)
                ok = True
                break
        if not ok:
            self.rel['erros'].append('Texto da distância até a esquina sem espaço.')
        F.hard.append(LineString([tuple(pA), tuple(pB)]))

    # ---------------------------------------------------------------- nomes dos vértices (colados, sem chamada)
    def _rotulos_vertices(self):
        F = self.F
        n = len(self.V)
        h = self.cfg.get('h_vertices', 1.8)
        for i, v in enumerate(self.V):
            P = np.array(F.mm(v['E'], v['N']))
            A = np.array(F.mm(self.V[i - 1]['E'], self.V[i - 1]['N']))
            B = np.array(F.mm(self.V[(i + 1) % n]['E'], self.V[(i + 1) % n]['N']))
            u1 = (A - P) / np.linalg.norm(A - P)
            u2 = (B - P) / np.linalg.norm(B - P)
            bis = u1 + u2
            bis = bis / np.linalg.norm(bis) if np.linalg.norm(bis) > 1e-9 else np.array([-u1[1], u1[0]])
            best = None
            for sg in (1, -1):
                for dist in (2.4, 3.0, 3.8, 4.8):
                    for rk in (0, 25, -25, 50, -50, 80, -80, 110, -110, 140, -140, 180):
                        a = math.radians(rk)
                        d = np.array([bis[0] * math.cos(a) - bis[1] * math.sin(a), bis[0] * math.sin(a) + bis[1] * math.cos(a)]) * sg
                        cc = P + d * dist
                        g = F.caixa(cc[0], cc[1], v['v'], h, 0, 'MC', True, 0.2)
                        if F.livre(g, self.WIN_IN):
                            score = dist + abs(rk) / 200 + (0 if sg == 1 else 0.3)
                            if best is None or score < best[0]:
                                best = (score, cc)
            if best:
                F.text(best[1][0], best[1][1], v['v'], h, 'TEXTO_VERTICES', al='MC', bold=True, pad=0.2)
            else:
                self.rel['erros'].append(f"Nome do vértice {v['v']} sem espaço junto ao vértice.")

    # ---------------------------------------------------------------- medidas dos lados (TODAS)
    def _medidas(self):
        """todos os lados com medida, mesmo tamanho; ordem: paralela normal -> todas menores -> oblíqua no lado"""
        F = self.F
        n = len(self.V)
        lados = self.per['lados']
        hs = self.cfg.get('h_medidas', 1.8)
        for h in [hs] + [x for x in (1.6, 1.4, 1.2) if x < hs]:
            snap = (len(F.prims), len(F.occ))
            res = [self._medida_lado(i, h, obliqua=False) for i in range(n)]
            if all(res):
                self.h_med = h
                return
            F.prims, F.occ = F.prims[:snap[0]], F.occ[:snap[1]]
        # menor tamanho: paralela onde couber, oblíqua no resto
        self.h_med = h
        for i in range(n):
            if not self._medida_lado(i, h, obliqua=False):
                if self._medida_lado(i, h, obliqua=True):
                    self.rel['avisos'].append(f"Medida do lado {lados[i]['v']}–{lados[i]['to']} escrita oblíqua (lado curto).")
                else:
                    self.rel['erros'].append(f"BLOQUEIO: lado {lados[i]['v']}–{lados[i]['to']} sem medida no desenho.")
        self.medidas_ok = not any('sem medida' in e for e in self.rel['erros'])

    def _txt_medida(self, l):
        return f"{fa(l['dist'])} m"

    def _medida_lado(self, i, h, obliqua):
        F = self.F
        n = len(self.V)
        l = self.per['lados'][i]
        P = np.array(F.mm(self.V[i]['E'], self.V[i]['N']))
        Q = np.array(F.mm(self.V[(i + 1) % n]['E'], self.V[(i + 1) % n]['N']))
        seg = float(np.linalg.norm(Q - P))
        d = (Q - P) / seg
        nr = np.array([d[1], -d[0]])
        M = (P + Q) / 2
        if self.LOTm.contains(Point(*(M + nr * 0.2))):
            nr = -nr                                       # nr aponta para fora
        s = self._txt_medida(l)
        w = tw(s, h, True)
        rot = legivel(math.degrees(math.atan2(d[1], d[0])))
        if not obliqua:
            if w + 1.0 > seg:                              # não cabe entre os vértices
                return False
            lim = (seg - w) / 2 - 0.5
            for off in (-(h / 2 + 0.7), -(h / 2 + 1.3), h / 2 + 0.7, h / 2 + 1.3, -(h / 2 + 2.0)):
                for sh in sorted(set([0.0] + [x for x in np.arange(-lim, lim + 0.01, 0.5)]), key=abs):
                    cc = M + nr * off + d * sh
                    g = F.caixa(cc[0], cc[1], s, h, rot, 'MC', True, 0.25)
                    if F.livre(g, self.WIN_IN):
                        F.text(cc[0], cc[1], s, h, 'TEXTO_MEDIDAS', rot=rot, al='MC', bold=True, pad=0.25)
                        return True
            return False
        # oblíqua: junto ao meio do lado, por fora, inclinada; mais perto do seu lado que de qualquer outro
        viz = {(i - 1) % n, (i + 1) % n} if seg < 6.0 else set()   # lado curto: os vizinhos encostam nele
        outros = [LineString([F.mm(self.V[k]['E'], self.V[k]['N']), F.mm(self.V[(k + 1) % n]['E'], self.V[(k + 1) % n]['N'])])
                  for k in range(n) if k != i and k not in viz]
        meu = LineString([tuple(P), tuple(Q)])
        for ang in (45, -45, 60, -60, 30, -30, 90, 0):
            r2 = legivel(rot + ang)
            dd = np.array([math.cos(math.radians(r2)), math.sin(math.radians(r2))])
            for dist in np.arange(1.2, 8.0 if seg >= 6.0 else 12.0, 0.4):
                for sg in (1, -1):
                    cc = M + nr * sg * dist + dd * 0
                    g = F.caixa(cc[0], cc[1], s, h, r2, 'MC', True, 0.25)
                    ctr = Point(*cc)
                    if F.livre(g, self.WIN_IN) and all(ctr.distance(o) > ctr.distance(meu) for o in outros):
                        F.text(cc[0], cc[1], s, h, 'TEXTO_MEDIDAS', rot=r2, al='MC', bold=True, pad=0.25)
                        return True
        return False

    # ---------------------------------------------------------------- RN e dreno
    def _rn_dreno(self):
        F, c = self.F, self.cfg
        itens = []
        if self.RNp:
            o, p = self.RNp
            itens.append((p, ['RN – REFERÊNCIA DE NÍVEL', f"Alt. {fa(o['Z'])} m ({o['n']})"], 'RN_TEXTO'))
        if self.DRp:
            o, p = self.DRp
            itens.append((p, [c.get('dreno_nome', 'DRENO').upper(), f"Alt. {fa(o['Z'])} m ({o['n']})"], 'DRENAGEM'))
        for p, lines, lay in itens:
            h = 1.4
            wmax = max(tw(t, h, True) for t in lines)
            ok = False
            for dist in (6, 8, 10, 12, 15, 18, 22, 26, 30, 35):
                for ang in (200, 220, 240, 180, 160, 260, 150, 120, 90, 270, 30, 330, 0, 60, 285, 300, 315, 345, 15, 45, 75, 105, 135, 195, 255):
                    a = math.radians(ang)
                    cc = np.array(p) + np.array([math.cos(a), math.sin(a)]) * dist
                    g = box(cc[0] - wmax / 2 - 0.6, cc[1] - 2.4, cc[0] + wmax / 2 + 0.6, cc[1] + 2.4)
                    lead = LineString([p, tuple(cc)])
                    dentro = self.LOTm.contains(Point(p)) and self.LOTm.exterior.distance(Point(p)) > 2.0
                    if F.livre(g, self.WIN_IN) and (self.LOTm.contains(g) and not lead.intersects(self.LOTm.exterior) if dentro
                                                    else not g.intersects(self.LOTm)):
                        e = g.exterior.intersection(lead)
                        ep = (e.x, e.y) if e.geom_type == 'Point' else e.geoms[0].coords[0]
                        st = np.array(p) + (np.array(ep) - np.array(p)) / np.linalg.norm(np.array(ep) - np.array(p)) * 1.4
                        F.line(tuple(st), ep, lay)
                        F.text(cc[0], cc[1] + 1.1, lines[0], h, lay, al='MC', bold=True, mask=True, ocupa=False)
                        F.text(cc[0], cc[1] - 1.1, lines[1], h, lay, al='MC', bold=True, mask=True, ocupa=False)
                        F.ocupar(g)
                        F.ocupar(LineString([tuple(st), ep]).buffer(0.2))
                        ok = True
                        break
                if ok:
                    break
            if not ok:
                self.rel['erros'].append(f'Rótulo {lines[0]} sem espaço.')

    # ---------------------------------------------------------------- textos da via
    def _textos_via(self):
        F, c, v = self.F, self.cfg, self.via
        if not ('alinhamento' in v and 'alinhamento_oposto' in v):
            return
        rot = legivel(math.degrees(math.atan2(self.u[1], self.u[0])))
        M = (self.P1 + self.P2) / 2
        L = {k: LineString(F.mmv(v[k])) for k in v}

        def off_of(line):
            p = self.hit(M, line)
            return float(np.dot(p - M, self.nrm)) if p is not None else None

        def ao_longo(s, h, off, bold=False, lay='VIA_TEXTO'):
            for sh in (0, -12, 12, -20, 20, -28, 28, -36, 36, -44, 44, -52, 52):
                cc = M + self.u * sh + self.nrm * off
                g = F.caixa(cc[0], cc[1], s, h, rot, 'MC', bold, 0.5)
                if F.livre(g, self.WIN_IN):
                    F.text(cc[0], cc[1], s, h, lay, rot=rot, al='MC', bold=bold)
                    return True
            self.rel['erros'].append(f'Texto "{s}" da via sem espaço.')
            return False
        oa, om, oe, om2, oa2 = (off_of(L['alinhamento']), off_of(L['meio_fio']), off_of(LineString(F.mmv(self.eixo))),
                                off_of(L['meio_fio_oposto']), off_of(L['alinhamento_oposto']))
        nome = val(c['via'], 'nome')
        ao_longo(nome, 2.0, (oe + om2) / 2, bold=True)
        ao_longo('PASSEIO', 1.4, (oa + om) / 2)
        ao_longo('PASSEIO', 1.4, (om2 + oa2) / 2)
        ao_longo('EIXO DA RUA', 1.3, oe - 0.9 if oe - 0.9 > om else oe + 0.9)
        # ALINHAMENTO PREDIAL do lado de fora da via (lado dos imóveis)
        for k, sgn in (('alinhamento_oposto', 1), ('alinhamento', -1)):
            base_off = (oa2 if sgn > 0 else oa) + sgn * 1.3
            for sh in (-30, -24, -18, 18, 24, 30, -36, 36, -42, 42):
                cc = M + self.u * sh + self.nrm * base_off
                g = F.caixa(cc[0], cc[1], 'ALINHAMENTO PREDIAL', 1.3, rot, 'MC')
                if F.livre(g, self.WIN_IN) and not g.intersects(self.LOTm):
                    F.text(cc[0], cc[1], 'ALINHAMENTO PREDIAL', 1.3, 'VIA_TEXTO', rot=rot, al='MC')
                    break

    # ---------------------------------------------------------------- área no centro do terreno
    def _texto_area(self):
        F = self.F
        rural = self.cfg.get('rural')
        a = self.per['area']
        l2 = f'{fa(a)} m²' + (f' ({fa(a / 10000)} ha)' if rural else '')
        lines = [(self.cfg.get('rotulo_area', 'ÁREA LEVANTADA'), 1.6), (l2, 2.3), (f"Perímetro: {fa(self.per['perimetro'])} m", 1.4)]
        wA = max(tw(s, h, True) for s, h in lines) / 2 + 0.6
        hA = 3.9
        CEN = np.array(self.LOTm.centroid.coords[0])
        lv = np.array(self.P2 - self.P1)
        rots = [0.0, legivel(math.degrees(math.atan2(lv[1], lv[0]))), legivel(math.degrees(math.atan2(lv[1], lv[0])) + 90)]
        best = None
        for dx in np.arange(-25, 25.01, 0.5):
            for dy in np.arange(-25, 25.01, 0.5):
                cx, cy = CEN[0] + dx, CEN[1] + dy
                for rr in rots:
                    g = affinity.rotate(box(cx - wA, cy - hA, cx + wA, cy + hA), rr, origin=(cx, cy))
                    if self.LOTm.buffer(-0.8).contains(g) and F.livre(g):
                        ncv = sum(1 for _, cl in self.CLm if g.intersects(cl))
                        sc = math.hypot(dx, dy) + 1.5 * ncv
                        if best is None or sc < best[0]:
                            best = (sc, cx, cy, rr, g)
        if not best:
            self.rel['erros'].append('Texto da área sem espaço dentro do terreno.')
            return
        _, cx, cy, rr, g = best
        dd = np.array([math.cos(math.radians(rr)), math.sin(math.radians(rr))])
        pp = np.array([-dd[1], dd[0]])
        for (s, h), off in zip(lines, (2.4, 0.0, -2.4)):
            cc = np.array([cx, cy]) + pp * off
            F.text(cc[0], cc[1], s, h, 'TEXTO_AREA', rot=rr, al='MC', bold=True, mask=True, ocupa=False)
        F.ocupar(g)

    # ---------------------------------------------------------------- confrontantes (fora, centralizados, paralelos)
    def _confrontantes_planta(self):
        F = self.F
        n = len(self.V)
        rua = val(self.cfg.get('via', {}), 'nome', None)
        for i, l in enumerate(self.per['lados']):
            if rua and l['conf'] == rua:
                continue                                    # a rua já está escrita na via
            P = np.array(F.mm(self.V[i]['E'], self.V[i]['N']))
            Q = np.array(F.mm(self.V[(i + 1) % n]['E'], self.V[(i + 1) % n]['N']))
            d = (Q - P) / np.linalg.norm(Q - P)
            nr = np.array([d[1], -d[0]])
            M = (P + Q) / 2
            if self.LOTm.contains(Point(*(M + nr * 0.2))):
                nr = -nr
            rot = legivel(math.degrees(math.atan2(d[1], d[0])))
            linhas = _quebra(l['conf'], 1.6, float(np.linalg.norm(Q - P)) * 0.95)
            if l.get('conf_doc'):
                linhas.append(l['conf_doc'])
            ok = False
            for off in (3.6, 4.4, 5.4, 6.6, 8.0):
                for sh in (0, 3, -3, 6, -6):
                    gs = []
                    for k, s in enumerate(linhas):
                        cc = M + nr * (off + k * 2.4) + d * sh
                        gs.append((cc, s, F.caixa(cc[0], cc[1], s, 1.6, rot, 'MC', False, 0.6)))
                    if all(F.livre(g, self.WIN_IN) for *_, g in gs):
                        for cc, s, g in gs:
                            col = RED if s == AP else None
                            F.text(cc[0], cc[1], s, 1.6, 'TEXTO_CONFRONTANTES' if not col else 'PRANCHA_PENDENCIAS', rot=rot, al='MC', rgb=col)
                        ok = True
                        break
                if ok:
                    break
            if not ok:
                self.rel['erros'].append(f"Confrontante do lado {l['v']}–{l['to']} sem espaço.")

    # ---------------------------------------------------------------- valores das curvas SOBRE as curvas
    def _cotas_curvas(self):
        F = self.F
        nlab = 0
        for cv, ls0 in self.CLm:
            z = cv['z']
            mst = cv['mestra']
            ls = ls0.intersection(self.WIN.buffer(-3))
            if ls.is_empty or ls.geom_type != 'LineString' or ls.length < 6:
                continue
            h = 1.3 if mst else 1.05
            s = fa(z)
            alvo = [0.5] if not mst or ls.length < 40 else [0.3, 0.7]
            for fr in alvo:
                ordem = sorted(np.arange(1.5, ls.length - 1.5, 0.4), key=lambda q: abs(q - ls.length * fr))
                for dd in ordem:
                    p1, p2, p = ls.interpolate(dd - 0.8), ls.interpolate(dd + 0.8), ls.interpolate(dd)
                    rot = legivel(math.degrees(math.atan2(p2.y - p1.y, p2.x - p1.x)))
                    g = F.caixa(p.x, p.y, s, h, rot, 'MC', False, 0.3)
                    if F.livre(g, self.WIN_IN) and all(not g.intersects(o) for _, o in self.CLm if o is not ls0):
                        F.text(p.x, p.y, s, h, 'CN_COTA', rot=rot, al='MC', mask=True)
                        nlab += 1
                        break
        self.rel['conferencias'].append(f'{nlab} valores de curva escritos sobre as curvas')

    # ---------------------------------------------------------------- cotas coladas aos pontos
    def _cotas_pontos(self):
        F = self.F
        pts_m = [p for _, p in self.SP]
        posi = [(0.55, 0.55, 'BL'), (0.55, -0.55, 'TL'), (-0.55, 0.55, 'BR'), (-0.55, -0.55, 'TR'),
                (0.75, 0, 'ML'), (-0.75, 0, 'MR'), (0, 0.75, 'BC'), (0, -0.75, 'TC')]
        ok = falha = 0
        for o, p in sorted(self.SP, key=lambda t: -t[1][1]):
            s = fa(o['Z'])
            done = False
            for h in (1.15, 0.95):
                for dx, dy, al in posi:
                    x, y = p[0] + dx, p[1] + dy
                    g = F.caixa(x, y, s, h, 0, al, False, 0.1)
                    ctr = g.centroid
                    dono = ctr.distance(Point(p))
                    if F.livre(g, self.WIN_IN) and all(ctr.distance(Point(q)) > dono for q in pts_m if q is not p):
                        F.text(x, y, s, h, 'PONTOS_COTA', al=al, mask=True, pad=0.1)
                        done = True
                        break
                if done:
                    break
            if done:
                ok += 1
            else:
                falha += 1
        self.rel['conferencias'].append(f'Cotas dos pontos: {ok} coladas ao próprio ponto; {falha} sem espaço')
        if falha:
            self.rel['avisos'].append(f'{falha} ponto(s) ficaram sem a cota escrita por falta de espaço (cota consta no DXF).')

    # ---------------------------------------------------------------- rótulos da grade
    def _grade_rotulos(self):
        F = self.F
        Emin, Emax, Nmin, Nmax = self.grade
        g = self.gstep
        for Eg in np.arange(math.ceil(Emin / g) * g, Emax, g):
            x, _ = F.mm(Eg, Nmin)
            if self.FR[0] + 4 < x < self.FR[2] - 4:
                y = self.FR[1] + self.BAND + 1.5
                bx = F.caixa(x + 1.2, y, f'E {fa(Eg, 0)}', 1.5, 90, 'ML')
                if F.livre(bx, self.WIN, linhas=False):
                    F.text(x + 1.2, y, f'E {fa(Eg, 0)}', 1.5, 'GRADE_TEXTO', rot=90, al='ML')
        for Ng in np.arange(math.ceil(Nmin / g) * g, Nmax, g):
            _, y = F.mm(Emin, Ng)
            if self.FR[1] + self.BAND + 4 < y < self.FR[3] - 4:
                x = self.FR[2] - 1.5
                bx = F.caixa(x, y + 1.2, f'N {fa(Ng, 0)}', 1.5, 0, 'MR')
                if F.livre(bx, self.WIN, linhas=False):
                    F.text(x, y + 1.2, f'N {fa(Ng, 0)}', 1.5, 'GRADE_TEXTO', al='MR')

    # ---------------------------------------------------------------- faixa de título e escala gráfica
    def _faixa_titulo(self):
        F, c, FR = self.F, self.cfg, self.FR
        B = self.BAND                                         # textos sempre dentro da faixa, sem encostar nas linhas
        F.text(FR[0] + 4, FR[1] + B - 4.6, c.get('titulo', 'PLANTA PLANIALTIMÉTRICA CADASTRAL GEORREFERENCIADA'), 3.0, 'PRANCHA_TITULOS', bold=True)
        F.text(FR[0] + 4, FR[1] + min(4.6, B * 0.33), val(c, 'local_linha'), 1.8, rgb=RED if c.get('local_linha') is None else None)
        passo_m = {100: 1, 200: 2, 250: 3, 500: 5, 750: 10, 1000: 10, 1500: 20, 2000: 20, 2500: 25, 5000: 50,
                   7500: 100, 10000: 100, 15000: 200, 20000: 250}[self.esc]
        L = passo_m / self.SC
        gx, gy = FR[0] + 192, FR[1] + min(4.2, self.BAND * 0.3)
        if gx + 4 * L + 5 > FR[2]:                       # quadro da planta mais estreito: escala encostada à direita
            gx = FR[2] - 4 * L - 8
            fim_tit = FR[0] + 4 + max(tw(c.get('titulo', ''), 3.0, True), tw(str(c.get('local_linha') or ''), 1.8))
            if gx < fim_tit + 4:
                self.rel['erros'].append('Título encosta na escala gráfica.')
        F.text(gx, FR[1] + self.BAND - 4.6, f'ESCALA 1:{self.esc}', 2.6, 'PRANCHA_TITULOS', bold=True)
        for k in range(4):
            x0 = gx + k * L
            if k % 2 == 0:
                F.hatch([[(x0, gy), (x0 + L, gy), (x0 + L, gy + 1.4), (x0, gy + 1.4)]], 'ESCALA_GRAFICA', (0, 0, 0))
            F.rect(x0, gy, x0 + L, gy + 1.4, 'ESCALA_GRAFICA')
            F.text(x0, gy - 2.0, str(k * passo_m), 1.3, 'ESCALA_GRAFICA', al='MC')
        F.text(gx + 4 * L, gy - 2.0, str(4 * passo_m), 1.3, 'ESCALA_GRAFICA', al='MC')
        F.text(gx + 4 * L + 2.5, gy + 0.7, 'm', 1.4, 'ESCALA_GRAFICA')
        if gx + 4 * L + 5 > FR[2]:
            self.rel['erros'].append('Escala gráfica fora da moldura.')

    # ================================================================== tabela analítica
    def _tabela(self):
        F = self.F
        TB = self.TB
        y = _quadro(F, *TB, 'TABELA ANALÍTICA – PERÍMETRO DO TERRENO')
        cols = [('Vértice', 11), ('Latitude', 23), ('Longitude', 23), ('Coord. N (Y)', 19), ('Coord. E (X)', 17), ('Altitude', 12), ('Para', 9),
                ('Azimute', 15), ('Rumo', 19), ('Distância', 14), ('Âng. int.', 15), ('Fator K', 16)]
        cols.append(('Confrontante', TB[2] - TB[0] - sum(w for _, w in cols)))
        n = len(self.V)
        avail = y - TB[1] - 8
        rh = min(5.6, avail / (n + 1))
        hs = min(1.45, rh * 0.3)
        x = TB[0]
        for name, w in cols:
            F.rect(x, y - rh, x + w, y)
            F.text(x + w / 2, y - rh / 2, name, hs, al='MC', bold=True)
            x += w
        yy = y - rh
        for l in self.per['lados']:
            z = '–' if l['Z'] is None else fa(l['Z'])
            conf = l['conf'] + (f" – {l['conf_doc']}" if l.get('conf_doc') else '')
            vals = [l['v'], calc.gms4(l['lat'], 'N', 'S'), calc.gms4(l['lon'], 'L', 'O'), fa(l['N']), fa(l['E']), z, l['to'],
                    calc.dms(l['az']), calc.rumo(l['az']), fa(l['dist']) + ' m', calc.dms(l['ang']), f"{l['k']:.8f}".replace('.', ','), conf]
            x = TB[0]
            for (name, w), s in zip(cols, vals):
                F.rect(x, yy - rh, x + w, yy)
                if name == 'Confrontante':
                    s = _cabe(s, hs, w - 2)
                    F.text(x + 1.2, yy - rh / 2, s, hs, 'PRANCHA_PENDENCIAS' if AP in s else 'PRANCHA_TEXTO', rgb=RED if AP in s else None)
                else:
                    F.text(x + w / 2, yy - rh / 2, s, hs, al='MC')
                    if tw(s, hs) > w - 0.8:
                        self.rel['erros'].append(f'Tabela: "{s}" não cabe na coluna {name}.')
                x += w
            yy -= rh
        c = self.cfg
        F.text(TB[0] + 2.5, yy - 3.4, f"Sentido horário a partir de V01. SIRGAS 2000 / UTM {val(c, 'fuso')} (MC {val(c, 'mc')}). "
               f"Coordenadas, azimutes, distâncias e área no plano UTM.", 1.35)
        a = self.per['area']
        F.text(TB[2] - 2.5, yy - 3.4, f"Área: {fa(a)} m²" + (f' ({fa(a / 10000)} ha)' if c.get('rural') else '') +
               f"     Perímetro: {fa(self.per['perimetro'])} m", 2.2, al='MR', bold=True)
        if yy - 6 < TB[1]:
            self.rel['erros'].append('Tabela analítica não cabe no quadro (usar folha A2 – regra do caso Vortex).')

    # ================================================================== coluna direita
    def _situacao(self):
        F, c = self.F, self.cfg
        LB = self.LB
        y = _quadro(F, *LB, 'PLANTA DE SITUAÇÃO E LOCALIZAÇÃO')
        x0, y0, x1, y1 = LB[0] + 2.5, LB[1] + 6, LB[2] - 2.5, y - 2.5
        img = self._garantir_situacao((x1 - x0) / max(y1 - y0, 1e-6))
        if img and os.path.exists(os.path.join(self.base, img)):
            from PIL import Image
            path = os.path.join(self.base, img)
            with Image.open(path) as im:
                W, H = im.size
                ar_box = (x1 - x0) / (y1 - y0)
                if W / H > ar_box:                    # corta as laterais, mantém o centro
                    nw = int(H * ar_box)
                    im2 = im.crop(((W - nw) // 2, 0, (W - nw) // 2 + nw, H))
                else:
                    nh = int(W / ar_box)
                    im2 = im.crop((0, (H - nh) // 2, W, (H - nh) // 2 + nh))
                out = os.path.join(self.saida_dir, 'Situacao_Localizacao.jpg')
                im2.convert('RGB').save(out, quality=93)
            F.image(out, x0, y0, x1 - x0, y1 - y0)
            F.rect(x0, y0, x1, y1, 'SITUACAO')
            F.text((LB[0] + LB[2]) / 2, LB[1] + 3, c.get('situacao_legenda', 'Imagem de satélite – sem escala'), 1.35, al='MC')
        else:
            F.text((x0 + x1) / 2, (y0 + y1) / 2, AP + ' – imagem de satélite', 1.6, 'PRANCHA_PENDENCIAS', al='MC', rgb=RED)
            self.rel['pendencias'].append('Imagem da Planta de Situação e Localização: o satélite não carregou agora – gere de novo ou envie a imagem.')

    def _garantir_situacao(self, proporcao=1.6):
        """usa a imagem enviada pelo profissional; sem ela, baixa o satélite do perímetro automaticamente (uma vez por trabalho)"""
        c = self.cfg
        img = c.get('situacao_img')
        if img and os.path.exists(os.path.join(self.base, img)):
            return img
        if c.get('_situacao_auto_tentou'):
            return None
        c['_situacao_auto_tentou'] = True
        from motor import croqui as croq
        rural = getattr(self, 'RURAL', False) or 'rural' in type(self).__name__.lower()
        cam = croq.situacao_perimetro(self.per.get('lados', []), os.path.join(self.base, 'situacao_auto.jpg'), proporcao, rural)
        if not cam:
            return None
        c['situacao_img'] = 'situacao_auto.jpg'
        c.setdefault('situacao_legenda', 'Imagem de satélite: Esri, Maxar, Earthstar Geographics – sem escala')
        return c['situacao_img']

    def _confrontacoes(self):
        F = self.F
        CB = self.CB
        y = _quadro(F, *CB, 'CONFRONTAÇÕES') - 3.0
        n = len(self.per['lados'])
        dy = min(3.4, (y - CB[1] - 1.5) / max(n, 1))
        for k, l in enumerate(self.per['lados']):
            pc = calc.cardeal(l['normal_az'])
            if k == 0:
                pc += ' (frente)'
            s = f"{pc}: {l['v']} a {l['to']} – {fa(l['dist'])} m – {l['conf']}" + (f" – {l['conf_doc']}" if l.get('conf_doc') else '')
            s = _cabe(s, 1.45, self.RC1 - self.RC0 - 5)
            F.text(self.RC0 + 3, y, s, 1.45, 'PRANCHA_PENDENCIAS' if AP in s else 'PRANCHA_TEXTO', rgb=RED if AP in s else None)
            y -= dy

    def _convencoes(self):
        F = self.F
        VB = self.VB
        y = _quadro(F, *VB, 'CONVENÇÕES') - 3.4
        it = [('lin', 'PERIMETRO', 'Perímetro do terreno'), ('vert', None, 'Vértice do perímetro')]
        if 'alinhamento' in self.via:
            it += [('lin', 'ALINHAMENTO_PREDIAL', 'Alinhamento predial'), ('pas', None, 'Passeio'), ('lin', 'MEIO_FIO', 'Meio-fio')]
        if self.eixo:
            it.append(('lin', 'EIXO_VIA', 'Eixo da rua'))
        eq, ms = self.cfg.get('equidistancia', 0.5), self.cfg.get('mestra', 2.5)
        it += [('lin', 'CN_MESTRA', f'Curva mestra ({fa(ms)} m)'), ('lin', 'CN_INTERMEDIARIA', f'Curva interm. ({fa(eq)} m)'),
               ('pt', None, 'Ponto levantado / alt.')]
        if self.RNp:
            it.append(('rn', None, 'RN – Referência de nível'))
        if self.DRp:
            it.append(('dr', None, self.cfg.get('dreno_nome', 'Dreno').capitalize()))
        if self.larguras:
            it.append(('cota', None, 'Cotas da via (m)'))
        it.append(('grid', None, f'Quadrícula UTM ({self.gstep} m)'))
        if self.D_ESQ:
            it.append(('esq', None, 'Distância até a esquina'))
        if getattr(self, 'RV_AREA', None) is not None:
            rc = self.cfg['recuo']
            it.append(('rv', None, f"Recuo viário ({fa(rc['dist_eixo'])} m do eixo)"))
            if rc.get('afastamento'):
                it.append(('lin', 'AFASTAMENTO', f"Afast. edificação ({fa(rc['afastamento'])} m)"))
        if self.SEC is not None:
            it.append(('lin', 'SECAO', 'Seção A-A (perfil – fl. 02)'))
        cw = (self.RC1 - self.RC0) / 3
        nrow = math.ceil(len(it) / 3)
        dy = min(3.6, (y - VB[1] - 1.5) / max(nrow - 1, 1)) if nrow > 1 else 3.6
        for k, (kind, lay, txt) in enumerate(it):
            col, row = k % 3, k // 3
            bx, by = self.RC0 + col * cw + 3, y - row * dy
            if kind == 'lin':
                F.line((bx, by), (bx + 9, by), lay)
            elif kind == 'vert':
                F.line((bx, by), (bx + 9, by), 'PERIMETRO')
                F.circle((bx + 4.5, by), 0.7, 'VERTICES', fill=(255, 255, 255))
            elif kind == 'pas':
                F.hatch([[(bx, by - 1.2), (bx + 9, by - 1.2), (bx + 9, by + 1.2), (bx, by + 1.2)]], 'PASSEIO', (228, 228, 228))
                F.rect(bx, by - 1.2, bx + 9, by + 1.2)
            elif kind == 'pt':
                F.line((bx + 1.5, by), (bx + 3.5, by), 'PONTOS')
                F.line((bx + 2.5, by - 1), (bx + 2.5, by + 1), 'PONTOS')
                F.text(bx + 4.2, by, '38,55', 1.1, 'PONTOS_COTA')
            elif kind == 'rn':
                F.circle((bx + 4.5, by), 1.1, 'RN')
                F.hatch([[(bx + 4.5 + 1.1 * math.cos(a), by + 1.1 * math.sin(a)) for a in np.linspace(0, math.pi, 13)]], 'RN', RED)
                F.line((bx + 2.9, by), (bx + 6.1, by), 'RN')
            elif kind == 'dr':
                F.pline([(bx + 3.7, by + 0.5), (bx + 4.5, by - 0.6), (bx + 5.3, by + 0.5)], 'DRENAGEM', closed=True)
            elif kind == 'cota':
                F.line((bx, by), (bx + 9, by), 'VIA_COTA')
                for xx in (bx, bx + 9):
                    F.line((xx - 0.6, by - 0.6), (xx + 0.6, by + 0.6), 'VIA_COTA')
            elif kind == 'grid':
                F.line((bx, by), (bx + 9, by), 'GRADE_UTM')
                F.line((bx + 4.5, by - 1.5), (bx + 4.5, by + 1.5), 'GRADE_UTM')
            elif kind == 'esq':
                F.line((bx, by), (bx + 8, by), 'DIST_ESQUINA')
                F.hatch([[(bx + 9, by), (bx + 7.3, by + 0.55), (bx + 7.3, by - 0.55)]], 'DIST_ESQUINA', (40, 40, 40))
            elif kind == 'rv':
                F.hatch([[(bx, by - 1.1), (bx + 9, by - 1.1), (bx + 9, by + 1.1), (bx, by + 1.1)]], 'RECUO_FUNDO', (250, 230, 250))
                F.line((bx, by + 1.1), (bx + 9, by + 1.1), 'RECUO_VIARIO')
            F.text(bx + 11, by, _cabe(txt, 1.4, cw - 13), 1.4)
        if y - (nrow - 1) * dy - 1.5 < VB[1]:
            self.rel['erros'].append('Convenções não cabem no quadro.')

    def _notas(self):
        F, c = self.F, self.cfg
        NB = self.NB
        y = _quadro(F, *NB, 'NOTAS') - 2.2
        notas = list(self.notas_auto())
        NW = self.RC1 - self.RC0 - 6
        for k, s in enumerate(notas):
            linhas = _quebra(f'{k + 1}. {s}', 1.35, NW)
            for ln in linhas:
                if y < NB[1] + 1.5:
                    self.rel['erros'].append('Notas não cabem no quadro.')
                    return
                F.text(self.RC0 + 3, y, ln, 1.35, 'PRANCHA_PENDENCIAS' if AP in ln else 'PRANCHA_TEXTO', al='TL', rgb=RED if AP in ln else None)
                y -= 1.35 * 1.6
            y -= 0.7

    def notas_auto(self):
        c = self.cfg
        lv = c.get('levantamento_info', {})
        n = [f"Projeção UTM – Datum SIRGAS 2000 – Fuso {val(c, 'fuso')} (MC {val(c, 'mc')}). Coordenadas, azimutes, distâncias e área no plano UTM.",
             f"Levantamento por {val(lv, 'metodo')} em {val(lv, 'data')}; {val(lv, 'base')}; {val(lv, 'precisao')}."]
        if self.RNp:
            o = self.RNp[0]
            n.append(f"Altitudes ortométricas – {val(lv, 'datum_vertical')}. RN: ponto {o['n']} – Alt. {fa(o['Z'])} m.")
        n.append(f"Curvas de nível de {fa(c.get('equidistancia', 0.5))} m (mestras a cada {fa(c.get('mestra', 2.5))} m) geradas por MDT "
                 f"(malha triangular) dos pontos de campo, restritas ao terreno e à via; traçado arredondado pelos mesmos pontos, sem alterar posição nem cota.")
        if self.larguras:
            L = self.larguras
            s = (f"Via na testada: passeio {fa(L['passeio'])} m, pista {fa(L['pista'])} m, passeio oposto {fa(L['passeio_oposto'])} m, "
                 f"caixa {fa(L['caixa'])} m; eixo da rua na linha média entre os alinhamentos prediais.")
            rc = c.get('recuo')
            if rc and self.RV_AREA is not None:
                s += (f" Conforme {val(rc, 'fonte')}: recuo de {fa(rc['dist_eixo'])} m" +
                      (f" e afastamento da edificação de {fa(rc['afastamento'])} m" if rc.get('afastamento') else '') +
                      f" do eixo. Área do terreno no recuo viário: {fa(self.RV_AREA)} m².")
            n.append(s)
        if self.D_ESQ:
            n.append(f"Distância do V01 até a esquina: {fa(self.D_ESQ)} m, pelo alinhamento predial, até o meio-fio da {titulo(c['esquina'].get('rua', 'via transversal'))}.")
        n += c.get('notas_extra', [])
        n.append(c.get('normas', 'ABNT NBR 13.133 e ABNT NBR 17.047.'))
        return n

    def _carimbo(self, folha):
        F, c = self.F, self.cfg
        RC0, RC1 = self.RC0, self.RC1
        mid = (RC0 + RC1) / 2
        KB = getattr(self, 'KB', (RC0, 10.0, RC1, 96.0))
        F.rect(*KB, lay='PRANCHA_MOLDURA')
        top = KB[3]
        lh = 5.6
        rt = c.get('responsavel')                                # planta vendida: dados do profissional comprador, sem ALTO GEO
        if rt:
            nome_rt = val(rt, 'nome')
            contato = ' – '.join(x for x in (rt.get('telefone'), rt.get('email'), rt.get('contato')) if x)
            linhas_rt = [x for x in (rt.get('empresa'),) if x] + [f"{nome_rt} – {val(rt, 'titulo')}", val(rt, 'registro')] + \
                [x for x in (rt.get('endereco'), contato) if x]
            x_txt = RC0 + 3
            logo = os.path.join(self.base, rt['logo_arquivo']) if rt.get('logo_arquivo') else None
            if logo and os.path.exists(logo):                   # logomarca do profissional (cadastro), à esquerda do bloco
                from PIL import Image
                with Image.open(logo) as im:
                    iw, ih = im.size
                hl = 11.0
                wl = min(42.0, hl * iw / ih)
                hl = wl * ih / iw
                F.image(logo, RC0 + 2.5, top - 2.0 - hl - (11.0 - hl) / 2, wl, hl, 'LOGO')
                x_txt = RC0 + 2.5 + wl + 3
            for k, s_ in enumerate(linhas_rt[:5]):
                s_ = _cabe(s_, 1.15, RC1 - x_txt - 2)
                F.text(x_txt, top - 2.6 - k * 2.25, s_, 1.15, 'PRANCHA_PENDENCIAS' if AP in s_ else 'PRANCHA_TEXTO',
                       bold=(k == 0), rgb=RED if AP in s_ else None)
            rt_assin = (nome_rt, ' – '.join(x for x in (val(rt, 'titulo'), val(rt, 'registro')) if x))
        else:
            lw = F.logo(RC0 + 3, top - 3 - lh, lh)
            slogan = 'SUA CONFIANÇA EM CADA MEDIDA'
            hs = 1.3 * (lw * 0.98) / tw(slogan, 1.3)                 # slogan quase na largura do logo
            F.text(RC0 + 3, top - 3 - lh - 2.2, slogan, hs, 'LOGO', rgb=(107, 107, 107))
            ix = RC0 + 3 + lw + 3
            for k, s in enumerate(EMPRESA):
                F.text(ix, top - 2.3 - k * 2.2, _cabe(s, 1.15, RC1 - ix - 1.5), 1.15, bold=(k == 0))
            rt_assin = RT
        y = top - 15
        F.line((RC0, y), (RC1, y))
        t = c.get('carimbo_titulo', 'LEVANTAMENTO TOPOGRÁFICO PLANIALTIMÉTRICO CADASTRAL')
        F.text(mid, y - 3.3, t, min(2.2, 2.2 * (RC1 - RC0 - 4) / tw(t, 2.2, True)), 'PRANCHA_TITULOS', al='MC', bold=True)
        F.text(mid, y - 6.9, c.get('carimbo_subtitulo', 'GEORREFERENCIADO'), 1.5, al='MC', bold=True)
        y -= 9.0
        F.line((RC0, y), (RC1, y))
        fh = 3.7
        k_ = c.get('carimbo', {})
        a = self.per['area']

        def campo(x0, x1, rot, valor, xoff):
            F.rect(x0, y - fh, x1, y)
            F.text(x0 + 2, y - fh / 2, rot, 1.3, bold=True)
            v_ = _cabe(valor, 1.3, x1 - x0 - xoff - 1)
            F.text(x0 + xoff, y - fh / 2, v_, 1.3, 'PRANCHA_PENDENCIAS' if AP in v_ else 'PRANCHA_TEXTO', rgb=RED if AP in v_ else None)
        prop = val(k_, 'proprietario')
        if k_.get('proprietario_doc'):
            prop += ' – ' + k_['proprietario_doc']
        campo(RC0, RC1, c.get('rotulo_proprietario', 'PROPRIETÁRIO(A)') + ':', prop, 24)
        y -= fh
        campo(RC0, RC1, 'ENDEREÇO:', val(k_, 'endereco'), 24)
        y -= fh
        linhas = self._linhas_carimbo(k_, a, folha) if hasattr(self, '_linhas_carimbo') else [('MUNICÍPIO:', val(k_, 'municipio'), 'INSCR. IMOB.:', val(k_, 'inscricao')),
                  ('MATRÍCULA:', val(k_, 'matricula'), 'CNS:', val(k_, 'cns')),
                  ('ÁREA:', f'{fa(a)} m² (levantada)', 'PERÍMETRO:', f"{fa(self.per['perimetro'])} m"),
                  ('ART/TRT nº:', val(k_, 'art'), 'ESCALA:', f'1:{self.esc}'),
                  ('DATA:', val(k_, 'data'), 'LEVANTAM.:', val(k_, 'data_levantamento')),
                  ('FOLHA:', folha, '', '')]
        for a1, b1, a2, b2 in linhas:
            campo(RC0, mid, a1, b1, 19)
            campo(mid, RC1, a2, b2, 19)
            y -= fh
        F.line((mid, y), (mid, KB[1]))
        F.text((RC0 + mid) / 2, y - 2.6, c.get('rotulo_proprietario', 'PROPRIETÁRIO(A)'), 1.5, 'PRANCHA_TITULOS', al='MC', bold=True)
        F.text((mid + RC1) / 2, y - 2.6, 'RESPONSÁVEL TÉCNICO', 1.5, 'PRANCHA_TITULOS', al='MC', bold=True)
        sy = KB[1] + 7.0
        livre = y - 4.5 - sy
        self.rel['conferencias'].append(f'Espaço livre para assinatura digital: {livre:.1f} mm')
        if livre < 18:
            self.rel['erros'].append(f'Campo de assinatura com {livre:.1f} mm (mínimo ~20 mm).')
        F.line((RC0 + 5, sy), (mid - 5, sy))
        F.text((RC0 + mid) / 2, sy - 2.2, _cabe(val(k_, 'proprietario'), 1.2, mid - RC0 - 4), 1.2, al='MC',
               rgb=RED if not k_.get('proprietario') else None)
        if k_.get('proprietario_doc'):
            F.text((RC0 + mid) / 2, sy - 4.3, k_['proprietario_doc'], 1.1, al='MC')
        F.line((mid + 5, sy), (RC1 - 5, sy))
        for k_, (txt_, hh_) in enumerate(((rt_assin[0], 1.2), (rt_assin[1], 1.1))):
            txt_ = _cabe(txt_, hh_, RC1 - mid - 4)
            F.text((mid + RC1) / 2, sy - 2.2 - k_ * 2.1, txt_, hh_, al='MC', rgb=RED if AP in txt_ else None)

    # ================================================================== conferência final do layout
    def _conferir_layout(self):
        F = self.F
        txt = [(p, F.caixa(p['x'], p['y'], p['s'], p['h'], p['rot'], p['al'], p['bold'], 0.0)) for p in F.prims if p['t'] == 'tx']
        moldura = getattr(self, 'MOLD', box(25, 10, 410, 287))
        sob = 0
        for i in range(len(txt)):
            pi_, gi = txt[i]
            if not moldura.buffer(0.01).contains(gi):
                self.rel['erros'].append(f'Texto fora da moldura: "{pi_["s"][:40]}"')
            for j in range(i + 1, len(txt)):
                pj, gj = txt[j]
                if gi.intersects(gj) and gi.intersection(gj).area > 0.05:
                    sob += 1
                    self.rel['erros'].append(f'Textos sobrepostos: "{pi_["s"][:30]}" × "{pj["s"][:30]}"')
        # linhas: nada pode sair da moldura (exceto a borda da folha)
        fora = sum(1 for p in F.prims if p['t'] == 'pl' and p['lay'] != 'PRANCHA_LINHAS'
                   and not moldura.buffer(0.05).contains(LineString(p['pts']) if len(p['pts']) > 1 else Point(p['pts'][0])))
        if fora:
            self.rel['erros'].append(f'{fora} linha(s) saindo da moldura.')
        # textos da planta sobre linhas de via/perímetro (linhas que texto não pode cruzar)
        cruz = []
        for p_, g_ in txt:
            if p_.get('mask') or p_['lay'] in ('PRANCHA_TEXTO', 'PRANCHA_TITULOS', 'ESCALA_GRAFICA') or not self.WIN.contains(g_.centroid):
                continue
            if any(g_.buffer(-0.15).intersects(l) for l in F.hard):
                cruz.append(p_['s'][:30])
        if cruz:
            self.rel['avisos'].append('Texto encostando em linha: ' + '; '.join(cruz[:6]) + ('…' if len(cruz) > 6 else ''))
        self.rel['conferencias'].append(f'Conferência de layout: {len(txt)} textos, {sob} sobreposições, {len(cruz)} textos sobre linhas, '
                                        f'{fora} linhas fora da moldura')
        npend = sum(1 for p in F.prims if p['t'] == 'tx' and AP in p['s'])
        if npend:
            self.rel['pendencias'].append(f'{npend} campo(s) [A PREENCHER] na prancha.')
        # medidas: uma por lado
        nmed = sum(1 for p in F.prims if p['t'] == 'tx' and p['lay'] == 'TEXTO_MEDIDAS')
        if nmed != len(self.V):
            self.rel['erros'].append(f'BLOQUEIO: {nmed} medidas no desenho para {len(self.V)} lados.')
        else:
            self.rel['conferencias'].append(f'Todos os {nmed} lados com a medida no desenho (letra {fa(self.h_med, 1)} mm, igual em todos)')

    # ================================================================== saída
    def gerar(self, saida_dir, nome):
        os.makedirs(saida_dir, exist_ok=True)
        self.saida_dir = saida_dir
        self.carregar()
        self.montar()
        pdf = os.path.join(saida_dir, nome + '.pdf')
        dxf = os.path.join(saida_dir, nome + '.dxf')
        folhas = [self.F] + ([self.F2] if getattr(self, 'F2', None) is not None else [])
        self.F.pdf(pdf, extra_pages=tuple(folhas[1:]))
        E0, N0, x0, y0, s = self.F.janela
        Xs, Ys = E0 - x0 * s, N0 - y0 * s
        janelas = [(Xs + k * (self.W + 50.0) * s, Ys) for k in range(len(folhas))]   # folha 02 ao lado da 01 no DXF
        salvar_dxf(folhas, dxf, s, janelas)
        rel = os.path.join(saida_dir, nome + '_conferencias.json')
        json.dump(self.rel, open(rel, 'w'), ensure_ascii=False, indent=1)
        return pdf, dxf, self.rel


# ====================================================================== utilitários
def linha_media(a, b, passo=0.5):
    la, lb = LineString(a), LineString(b)
    out = []
    for d in np.arange(0, la.length + 1e-6, passo):
        p = la.interpolate(d)
        q = lb.interpolate(lb.project(p))
        out.append(((p.x + q.x) / 2, (p.y + q.y) / 2))
    return list(LineString(out).simplify(0.01).coords)


def _clip(pts, win):
    g = LineString(pts).intersection(win)
    if g.is_empty:
        return []
    if g.geom_type == 'LineString':
        return [list(g.coords)]
    return [list(s.coords) for s in getattr(g, 'geoms', []) if s.geom_type == 'LineString']


def _quadro(F, x0, y0, x1, y1, titulo_, th=6.0):
    F.rect(x0, y0, x1, y1, 'PRANCHA_MOLDURA')
    F.line((x0, y1 - th), (x1, y1 - th))
    F.text((x0 + x1) / 2, y1 - th / 2, titulo_, 2.2, 'PRANCHA_TITULOS', al='MC', bold=True)
    return y1 - th


def _quebra(s, h, largura, bold=False):
    out, cur = [], ''
    for w in s.split():
        t = (cur + ' ' + w).strip()
        if tw(t, h, bold) > largura and cur:
            out.append(cur)
            cur = w
        else:
            cur = t
    if cur:
        out.append(cur)
    return out


def _cabe(s, h, largura):
    if tw(s, h) <= largura:
        return s
    while s and tw(s + '…', h) > largura:
        s = s[:-1]
    return s + '…'


def titulo(s):
    pequenas = {'de', 'da', 'do', 'das', 'dos', 'e'}
    return ' '.join(w.lower() if w.lower() in pequenas and k else w.capitalize() for k, w in enumerate(s.split()))


if __name__ == '__main__':
    cfgp = sys.argv[1]
    cfg = json.load(open(cfgp))
    pr = Prancha(cfg, os.path.dirname(os.path.abspath(cfgp)))
    pdf, dxf, rel = pr.gerar(os.path.join(os.path.dirname(os.path.abspath(cfgp)), cfg.get('saida', 'saida')), cfg.get('nome', 'Planta'))
    print(pdf, dxf)
    for k in ('erros', 'avisos', 'pendencias', 'conferencias'):
        print(f'--- {k} ({len(rel[k])})')
        for s in rel[k]:
            print('  ', s)
