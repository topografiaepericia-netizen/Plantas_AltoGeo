"""Desmembramento e unificação (área urbana, plano UTM) – Geoprancha.

DESMEMBRAMENTO (Lei 6.766/79, art. 2º, § 2º, e lei municipal)
  • planta geral: gleba (situação atual, croqui) e lotes propostos com área de cada um; quadro de áreas fechando com a gleba;
  • planta individual de cada lote (padrão aprovado Porto das Águas): só o perímetro do lote, vizinhos e vias como confrontantes,
    situação da gleba com os lotes numerados; memorial individual com a área da matrícula de origem.
  • confrontantes dos lotes: lado comum com outro lote → "LOTE xx"; lado sobre a divisa da gleba → confrontante daquele lado.
UNIFICAÇÃO (Lei 6.015/73, arts. 234 e 235)
  • matrículas contíguas; perímetro unificado; divisas internas extintas em tracejado; soma das áreas = área unificada.
Nada é recalculado nem ajustado: se as áreas não fecharem, a diferença é apontada (retificação prévia).
"""
import copy
import os

import numpy as np
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import unary_union

from motor import calc
from motor.cadastral import FIN, PranchaCadastral
from motor.calc import fa
from motor.folha import legivel, tw
from motor.planialt import AP, _quadro, leitor

import math

FIN.setdefault('lote', ('PLANTA INDIVIDUAL', 'DESMEMBRAMENTO – LEVANTAMENTO TOPOGRÁFICO GEORREFERENCIADO', False,
                        'Lei 6.766/79, art. 2º, § 2º; lei municipal de parcelamento; ABNT NBR 13.133 e NBR 17.047.'))
FIN.setdefault('desmembramento', ('PLANTA DE DESMEMBRAMENTO', 'SITUAÇÃO ATUAL E PROPOSTA – GEORREFERENCIADA', False,
                                  'Lei 6.766/79, art. 2º, § 2º; lei municipal de parcelamento; ABNT NBR 13.133 e NBR 17.047.'))
FIN.setdefault('unificacao', ('PLANTA DE UNIFICAÇÃO', 'SITUAÇÃO ANTERIOR E PROPOSTA – GEORREFERENCIADA', False,
                              'Lei 6.015/73, arts. 234 e 235; ABNT NBR 13.133 e NBR 17.047.'))
TOL = 1e-3          # m – mesma posição / lado comum


def _xy(PT, item):
    if isinstance(item, str):
        if item not in PT:
            raise ValueError(f'ponto {item} não existe no levantamento')
        p = PT[item]
        return (p['E'], p['N'])
    return (float(item[0]), float(item[1]))


def _horario(coords):
    return not Polygon(coords).exterior.is_ccw


def _sobre(seg, linhas):
    """índice da linha (lado) que contém o segmento inteiro, ou None"""
    for k, ln in enumerate(linhas):
        if ln.distance(Point(seg.coords[0])) < TOL and ln.distance(Point(seg.coords[1])) < TOL:
            return k
    return None


# ====================================================================== prancha geral (desmembramento / unificação)
class PranchaGeral(PranchaCadastral):
    """cfg extra: partes = [{nome, coords:[(E,N)], area_registro (opc.)}], modo 'desmembramento' | 'unificacao'"""

    def carregar(self):
        super().carregar()
        self.sem_texto_area = True
        self.partes = self.cfg['partes']

    def _desenhar_extra(self):
        F = self.F
        modo = self.cfg['finalidade']
        borda = LineString(list(self.LOT.exterior.coords))
        for p in self.partes:
            ring = list(p['coords']) + [p['coords'][0]]
            for a, b in zip(ring[:-1], ring[1:]):              # só as divisas internas (o perímetro já está desenhado)
                seg = LineString([a, b])
                if borda.distance(Point(a)) < TOL and borda.distance(Point(b)) < TOL and borda.buffer(TOL).contains(seg):
                    continue
                F.line(F.mm(*a), F.mm(*b), 'DIVISA_EXTINTA' if modo == 'unificacao' else 'DIVISA_LOTES')
                F.hard.append(LineString([F.mm(*a), F.mm(*b)]))   # medida e nomes não cruzam a divisa interna
        vg = [(v['E'], v['N']) for v in self.V]
        feitos = set()
        for p in self.partes:                                 # vértices das divisas internas (que não são vértices do perímetro)
            for q in p['coords']:
                k = (round(q[0], 3), round(q[1], 3))
                if k in feitos or any(math.dist(q, w) < TOL for w in vg):
                    continue
                feitos.add(k)
                F.circle(F.mm(*q), 0.6, 'VERTICES', fill=(255, 255, 255))
                F.ocupar(Point(F.mm(*q)).buffer(2.0))
        for p in self.partes:                                 # rótulo da parte no centro (nome + área)
            pm = Polygon(F.mmv(p['coords']))
            c = pm.representative_point()
            area = Polygon(p['coords']).area
            l1 = p['nome'].upper()
            l2 = f'{fa(area)} m²' + (f" (registro {fa(p['area_registro'])} m²)" if modo == 'unificacao' and p.get('area_registro') else '')
            ok = False
            for h in (2.0, 1.7, 1.5, 1.3):
                for dy in (0, 2, -2, 4, -4, 6, -6):
                    g1 = F.caixa(c.x, c.y + h * 0.7 + dy, l1, h, 0, 'MC', True)
                    g2 = F.caixa(c.x, c.y - h * 0.7 + dy, l2, h * 0.8, 0, 'MC', False)
                    if pm.buffer(-0.5).contains(g1) and pm.buffer(-0.5).contains(g2) and F.livre(g1, self.WIN_IN) and F.livre(g2, self.WIN_IN):
                        F.text(c.x, c.y + h * 0.7 + dy, l1, h, 'TEXTO_LOTES', al='MC', bold=True, mask=True)
                        F.text(c.x, c.y - h * 0.7 + dy, l2, h * 0.8, 'TEXTO_LOTES', al='MC', mask=True)
                        ok = True
                        break
                if ok:
                    break
            if not ok:
                self.rel['erros'].append(f"Rótulo de {p['nome']} não coube dentro da área.")

    def _medidas_extra(self):
        """distâncias das divisas internas entre lotes (desmembramento) – as medidas externas já estão nos lados da gleba"""
        if self.cfg['finalidade'] != 'desmembramento':
            return
        F = self.F
        borda = LineString(list(self.LOT.exterior.coords)).buffer(TOL)
        feitos = set()
        for p in self.partes:
            ring = list(p['coords']) + [p['coords'][0]]
            for a, b in zip(ring[:-1], ring[1:]):
                chave = tuple(sorted([(round(a[0], 3), round(a[1], 3)), (round(b[0], 3), round(b[1], 3))]))
                if chave in feitos or borda.contains(LineString([a, b])):
                    continue
                feitos.add(chave)
                P, Q = np.array(F.mm(*a)), np.array(F.mm(*b))
                L = float(np.linalg.norm(Q - P))
                if L < 3:
                    continue
                d = (Q - P) / L
                nr = np.array([d[1], -d[0]])
                rot = legivel(math.degrees(math.atan2(d[1], d[0])))
                s = f'{fa(math.dist(a, b))} m'
                h = 1.3
                for off in (1.2, -1.2, 1.8, -1.8):
                    for sh in (0, 2, -2, 4, -4):
                        c = (P + Q) / 2 + nr * off + d * sh
                        g = F.caixa(c[0], c[1], s, h, rot, 'MC', True, 0.15)
                        if F.livre(g, self.WIN_IN) and tw(s, h, True) < L - 1:
                            F.text(c[0], c[1], s, h, 'TEXTO_DIVISAS', rot=rot, al='MC', bold=True, pad=0.15)
                            break
                    else:
                        continue
                    break
                else:
                    self.rel['avisos'].append(f'Divisa interna de {s} sem espaço para a cota (consta na planta individual do lote).')

    def _altura_quadro_areas(self):
        return 7.0 + 3.6 + 3.3 * len(self.partes) + 3.3 * 4 + 3.0

    def _quadro_areas(self, QB):
        F, c = self.F, self.cfg
        y = _quadro(F, *QB, 'QUADRO DE ÁREAS') - 3.4
        modo = c['finalidade']
        a = self.per['area']
        h = 1.45
        if modo == 'desmembramento':
            F.text(QB[0] + 3, y, 'Lote', h, bold=True)
            F.text(QB[0] + 60, y, 'Testada (m)', h, al='MR', bold=True)
            F.text(QB[2] - 3, y, 'Área (m²)', h, al='MR', bold=True)
            y -= 3.6
            soma = 0.0
            for p in self.partes:
                ar = Polygon(p['coords']).area
                soma += ar
                F.text(QB[0] + 3, y, p['nome'], h)
                F.text(QB[0] + 60, y, fa(p['testada']) if p.get('testada') is not None else '–', h, al='MR')
                F.text(QB[2] - 3, y, fa(ar), h, al='MR')
                y -= 3.3
            linhas = [('Soma dos lotes', fa(soma)), ('Área da gleba (levantada)', fa(a))]
            if c.get('area_titulo'):
                linhas.append(('Área da matrícula de origem', fa(float(c['area_titulo']))))
            linhas.append(('Diferença (gleba − lotes)', fa(a - soma)))
        else:
            F.text(QB[0] + 3, y, 'Matrícula', h, bold=True)
            F.text(QB[0] + 85, y, 'Registro (m²)', h, al='MR', bold=True)
            F.text(QB[2] - 3, y, 'Levantada (m²)', h, al='MR', bold=True)
            y -= 3.6
            soma_r, soma = 0.0, 0.0
            for p in self.partes:
                ar = Polygon(p['coords']).area
                soma += ar
                soma_r += p.get('area_registro') or 0
                F.text(QB[0] + 3, y, p['nome'], h)
                F.text(QB[0] + 85, y, fa(p['area_registro']) if p.get('area_registro') else AP, h, al='MR')
                F.text(QB[2] - 3, y, fa(ar), h, al='MR')
                y -= 3.3
            linhas = [('Soma das matrículas (registro)', fa(soma_r)), ('Área unificada (levantada)', fa(a)),
                      ('Diferença (unificada − registro)', fa(a - soma_r))]
        F.line((QB[0] + 2, y + 1.6), (QB[2] - 2, y + 1.6))
        for lab, v in linhas:
            F.text(QB[0] + 3, y - 0.4, lab, h, bold=lab.startswith('Diferença'))
            F.text(QB[2] - 3, y - 0.4, v + ' m²', h, al='MR', bold=lab.startswith('Diferença'))
            y -= 3.3


# ====================================================================== orquestração
class Parcelamento:
    """gera planta geral + (desmembramento) plantas individuais dos lotes; devolve relatório e a lista de peças"""

    def __init__(self, cfg, base_dir):
        self.cfg = cfg
        self.base = base_dir
        self.rel = dict(erros=[], avisos=[], pendencias=[], presumidos=[], conferencias=[])

    def _ler(self):
        c = self.cfg
        lev = leitor.ler(os.path.join(self.base, c['levantamento']))
        PT = {}
        for p in lev['pontos']:
            PT.setdefault(p['n'], p)
        self.PT = PT
        gleba = [_xy(PT, q) for q in c['perimetro']]
        if not _horario(gleba):
            raise ValueError('O perímetro geral tem de estar em sentido horário.')
        self.G = Polygon(gleba)
        partes = []
        for p in c['partes']:
            coords = [_xy(PT, q) for q in p['pontos']]
            if len(coords) < 3:
                raise ValueError(f"{p['nome']}: precisa de pelo menos 3 vértices")
            if not _horario(coords):
                coords = coords[::-1]
                p['pontos'] = p['pontos'][::-1]
                self.rel['avisos'].append(f"{p['nome']}: vértices informados em sentido anti-horário – invertidos para horário.")
            pol = Polygon(coords)
            if not pol.is_valid:
                raise ValueError(f"{p['nome']}: polígono inválido (lados se cruzam) – conferir a ordem dos pontos")
            partes.append(dict(p, coords=coords, area=pol.area))
        self.partes = partes
        # ------------- conferências geométricas (nada é ajustado)
        soma = sum(p['area'] for p in partes)
        uniao = unary_union([Polygon(p['coords']) for p in partes])
        sobre = sum(Polygon(a['coords']).intersection(Polygon(b['coords'])).area for i, a in enumerate(partes) for b in partes[i + 1:])
        fora = uniao.difference(self.G).area
        falta = self.G.difference(uniao).area
        if sobre > 0.005:
            self.rel['erros'].append(f'Partes sobrepostas em {fa(sobre)} m² – conferir os vértices.')
        if fora > 0.005:
            self.rel['erros'].append(f'Partes saem do perímetro geral em {fa(fora)} m².')
        if falta > 0.005:
            self.rel['erros'].append(f'Sobra área do perímetro geral sem parte definida: {fa(falta)} m².')
        if uniao.geom_type != 'Polygon':
            self.rel['erros'].append('As partes não formam uma área contínua (imóveis não contíguos).')
        self.rel['conferencias'].append(f'Soma das partes {fa(soma)} m² × perímetro geral {fa(self.G.area)} m² – diferença {fa(self.G.area - soma)} m².')
        return lev

    # ---------------------------------------------------------------- confrontantes automáticos de cada lote
    def _confrontantes_lote(self, i):
        c = self.cfg
        gleba_l = [LineString([_xy(self.PT, c['perimetro'][k]), _xy(self.PT, c['perimetro'][(k + 1) % len(c['perimetro'])])])
                   for k in range(len(c['perimetro']))]
        gconf = c.get('confrontantes', [])
        p = self.partes[i]
        out, testada = [], 0.0
        ring = p['coords'] + [p['coords'][0]]
        for a, b in zip(ring[:-1], ring[1:]):
            seg = LineString([a, b])
            k = _sobre(seg, gleba_l)
            if k is not None:
                cf = dict(gconf[k]) if k < len(gconf) else {}
                if cf.get('via') or (cf.get('nome') and any(w in cf['nome'].lower() for w in ('rua', 'avenida', 'servidão', 'servidao', 'estrada', 'rodovia', 'travessa'))):
                    testada += seg.length
                out.append(cf or {'nome': None})
                continue
            viz = None
            for j, q in enumerate(self.partes):
                if j != i and LineString(q['coords'] + [q['coords'][0]]).buffer(TOL).contains(seg):
                    viz = q
                    break
            if viz:
                out.append({'nome': f"{viz['nome'].upper()} (desmembramento)"})
            else:
                out.append({'nome': None})
                self.rel['erros'].append(f"{p['nome']}: o lado {fa(seg.length)} m não coincide com outro lote nem com a divisa da gleba – "
                                         'conferir os pontos.')
        return out, testada

    # ---------------------------------------------------------------- geração
    def gerar(self, saida):
        os.makedirs(saida, exist_ok=True)
        c = self.cfg
        modo = c['finalidade']
        self._ler()
        if self.rel['erros']:
            raise ValueError('; '.join(self.rel['erros']))
        pecas = []
        # ---- lotes: confrontantes, testada e conferências da lei
        if modo == 'desmembramento':
            minimo = float(c.get('lote_minimo') or 125.0)
            testada_min = float(c.get('testada_minima') or 5.0)
            fonte = c.get('lei_parcelamento') or 'Lei 6.766/79, art. 4º, II (na falta de lei municipal)'
            for i, p in enumerate(self.partes):
                p['conf'], p['testada'] = self._confrontantes_lote(i)
                if p['area'] < minimo - 0.005:
                    self.rel['erros'].append(f"{p['nome']}: {fa(p['area'])} m² abaixo do lote mínimo de {fa(minimo)} m² ({fonte}).")
                if p['testada'] < testada_min - 0.005:
                    self.rel['erros'].append(f"{p['nome']}: testada de {fa(p['testada'])} m abaixo da mínima de {fa(testada_min)} m ({fonte}).")
            self.rel['conferencias'].append(f'Lote mínimo {fa(minimo)} m² e testada mínima {fa(testada_min)} m conferidos ({fonte}).')
            if c.get('area_titulo') and abs(float(c['area_titulo']) - self.G.area) > 0.005:
                self.rel['avisos'].append(f"Área da gleba levantada ({fa(self.G.area)} m²) difere da matrícula ({fa(float(c['area_titulo']))} m²): "
                                          'o desmembramento exige retificação de área antes (Lei 6.015/73, art. 213).')
        else:
            soma_r = sum(p.get('area_registro') or 0 for p in self.partes)
            if any(not p.get('area_registro') for p in self.partes):
                self.rel['pendencias'].append('Área de registro de cada matrícula (quadro da unificação).')
            elif abs(soma_r - self.G.area) > 0.005:
                self.rel['avisos'].append(f'Soma das matrículas ({fa(soma_r)} m²) difere da área unificada levantada ({fa(self.G.area)} m²): '
                                          'é preciso retificar antes de unificar (Lei 6.015/73, art. 213).')
            self.rel['avisos'].append('Unificação: confirmar que os imóveis são do mesmo proprietário (Lei 6.015/73, art. 234).')
        # ---- planta geral
        cg = copy.deepcopy(c)
        cg['partes'] = [dict(nome=p['nome'], coords=p['coords'], area_registro=p.get('area_registro'), testada=p.get('testada')) for p in self.partes]
        cg['titulo_situacao'] = 'SITUAÇÃO ATUAL – SEM ESCALA' if modo == 'desmembramento' else 'SITUAÇÃO ANTERIOR – SEM ESCALA'
        if modo == 'desmembramento':
            cg['notas_extra'] = cg.get('notas_extra', []) + [
                'Desmembramento com aproveitamento do sistema viário existente, sem abertura nem prolongamento de vias (Lei 6.766/79, art. 2º, § 2º).']
        else:
            cg['notas_extra'] = cg.get('notas_extra', []) + ['Divisas internas extintas pela unificação em linha tracejada.']
        pg = PranchaGeral(cg, self.base)
        pdf, dxf, rg = pg.gerar(saida, 'prancha')
        self._juntar(rg, 'Planta geral')
        self.geral = pg
        pecas.append(dict(nome='Planta geral', pdf='prancha.pdf', dxf='prancha.dxf'))
        # ---- plantas individuais (desmembramento)
        self.lotes = []
        if modo == 'desmembramento':
            situ = [dict(nome=p['nome'].replace('Lote', '').replace('LOTE', '').strip() or p['nome'], coords=p['coords']) for p in self.partes]
            for i, p in enumerate(self.partes):
                cl = copy.deepcopy(c)
                cl.update(finalidade='lote', perimetro=p['pontos'], confrontantes=p['conf'], escala=None, folha=None, nomes_campo=True,
                          titulo=f"PLANTA INDIVIDUAL – {p['nome'].upper()}", carimbo_titulo=f"PLANTA INDIVIDUAL – {p['nome'].upper()}",
                          memorial_subtitulo=f"{p['nome'].upper()} – DESMEMBRAMENTO",
                          situacao_lotes=[dict(s, atual=(k == i)) for k, s in enumerate(situ)],
                          titulo_situacao='SITUAÇÃO DA GLEBA – SEM ESCALA', rotulo_area=f"ÁREA DO {p['nome'].upper()}", area_origem=c.get('area_titulo') or self.G.area)
                cl.pop('area_titulo', None)
                cl['notas_extra'] = c.get('notas_extra', []) + [
                    f"Lote resultante do desmembramento da matrícula {c.get('carimbo', {}).get('matricula') or AP}, de área total "
                    f"{fa(float(c.get('area_titulo') or self.G.area))} m²."]
                pl = PranchaLote(cl, self.base)
                nome = f"lote_{i + 1:02d}"
                pl.gerar(saida, nome)
                self._juntar(pl.rel, p['nome'])
                self.lotes.append((p['nome'], nome, pl))
                pecas.append(dict(nome=p['nome'], pdf=nome + '.pdf', dxf=nome + '.dxf'))
        self.pecas = pecas
        return self.rel

    def _juntar(self, r, onde):
        for k in ('erros', 'avisos', 'pendencias'):
            for x in r.get(k, []):
                if x.startswith('Leitura:') and onde != 'Planta geral':
                    continue                                  # avisos de leitura do arquivo só uma vez
                t = f'{onde}: {x}'
                if t not in self.rel[k]:
                    self.rel[k].append(t)
        self.rel['conferencias'] += [f'{onde}: {x}' for x in r.get('conferencias', [])[:2]]


class PranchaLote(PranchaCadastral):
    """planta individual de lote (padrão Porto das Águas): quadro com a área da matrícula de origem"""

    def _altura_quadro_areas(self):
        return 25.0

    def _quadro_areas(self, QB):
        F, c = self.F, self.cfg
        y = _quadro(F, *QB, 'QUADRO DE ÁREAS') - 3.6
        a = self.per['area']
        for lab, v, b in (('Área do lote', f'{fa(a)} m²', True), ('Perímetro do lote', f"{fa(self.per['perimetro'])} m", False),
                          ('Área total da matrícula de origem', f"{fa(float(c['area_origem']))} m²", False)):
            F.text(QB[0] + 3, y, lab, 1.55, bold=b)
            F.text(QB[2] - 3, y, v, 1.6, al='MR', bold=b)
            y -= 4.4
