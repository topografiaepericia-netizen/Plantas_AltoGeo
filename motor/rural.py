"""Planta topográfica de imóvel RURAL pelas regras do INCRA – Geoprancha.

Vale para qualquer finalidade rural (certificação no SIGEF, usucapião, retificação, desmembramento, outros):
  • vértices com código INCRA (credenciado-tipo-nº) ou, sem credenciado, o nome do levantamento;
  • tipo de vértice (M/P/V), método de posicionamento e tipo de limite (Manual de Limites e Confrontações);
  • coordenadas geodésicas SIRGAS 2000 (latitude, longitude, altitude elipsoidal);
  • azimute geodésico (Puissant), distância horizontal (MTGIR 3.8.4) e área no SGL (MTGIR 3.8.3), em hectares;
  • confrontante de cada trecho: matrícula + CNS quando houver; senão nome + CPF / razão social + CNPJ.
A UTM só posiciona o desenho (quadrícula e coordenadas planas da tabela). Nada é arredondado antes da formatação.
A planilha ODS do SIGEF só é gerada quando o trabalho é para certificação (motor/sigef.py).
"""
import math
import os

import numpy as np
from pyproj import Transformer
from shapely.geometry import LineString, Point, Polygon, box

from motor import calc, geodesia, sigef
from motor.calc import fa
from motor.folha import Folha, legivel, tw
from motor.planialt import AP, RED, Prancha, _cabe, _quadro, _quebra, val

ESCALAS_R = (200, 250, 500, 750, 1000, 1500, 2000, 2500, 5000, 7500, 10000, 15000, 20000)
FOLHAS = (('A2', 594.0, 420.0), ('A1', 841.0, 594.0), ('A0', 1189.0, 841.0))
LIMITE_NOME = {'LA1': 'Cerca', 'LA2': 'Muro', 'LA3': 'Estrada', 'LA4': 'Vala', 'LA5': 'Canal', 'LA6': 'Linha ideal',
               'LA7': 'Limite artificial não tipificado', 'LN1': 'Corpo d’água ou curso d’água', 'LN2': 'Linha de cumeada',
               'LN3': 'Grota', 'LN4': 'Crista de encosta', 'LN5': 'Pé de encosta', 'LN6': 'Limite natural não tipificado'}
METODO_NOME = {'PG1': 'Relativo estático', 'PG2': 'Relativo estático-rápido', 'PG3': 'Relativo semicinemático',
               'PG4': 'Relativo cinemático', 'PG5': 'Relativo a partir de códigos', 'PG6': 'RTK convencional / RTPPP',
               'PG7': 'RTK em rede', 'PG8': 'DGPS', 'PG9': 'Posicionamento por Ponto Preciso', 'PT1': 'Poligonação',
               'PT2': 'Triangulação', 'PT3': 'Trilateração', 'PT4': 'Triangulateração', 'PT5': 'Irradiação',
               'PT6': 'Interseção linear', 'PT7': 'Interseção angular', 'PT8': 'Alinhamento', 'PT9': 'Estação livre',
               'PA1': 'Paralela', 'PA2': 'Interseção de retas', 'PA3': 'Projeção técnica', 'PS1': 'Aerofotogrametria',
               'PS2': 'Radar aerotransportado', 'PS3': 'Laser scanner aerotransportado', 'PS4': 'Sensores orbitais',
               'PB1': 'Base cartográfica com precisão conhecida', 'PB2': 'Base cartográfica sem precisão conhecida'}
TIPO_NOME = {'M': 'Marco', 'P': 'Ponto', 'V': 'Virtual', 'O': 'Vértice antigo (norma anterior)'}


def dms_az(a):
    """azimute sexagesimal com segundos inteiros (mesma formatação na planta, tabela e memorial)"""
    return calc.dms(a)


class PranchaRural(Prancha):
    FOLHAS = FOLHAS

    def _escala_alvo(self):
        ha = self.per['area'] / 10000
        return 2500 if ha <= 50 else 5000 if ha <= 500 else 10000   # escala desejada; folha maior só se precisar

    """cfg: vertices (lista lida do CSV), epsg (UTM do desenho), certificacao (bool), credenciado/proximo/digitos,
    carimbo, responsavel, levantamento_info, titulo, area_titulo (opcional), situacao_img, assinaturas_confrontantes"""

    # ================================================================== dados
    def carregar(self):
        c = self.cfg
        c['rural'] = True
        c['rural_incra'] = True
        c.setdefault('carimbo_titulo', c.get('titulo') or 'PLANTA TOPOGRÁFICA – IMÓVEL RURAL')
        k_ = c.get('carimbo', {})
        if not c.get('local_linha') and k_.get('endereco') and k_.get('municipio'):
            c['local_linha'] = f"{k_['endereco']} – {k_['municipio']}".upper()
        c.setdefault('carimbo_subtitulo', 'GEORREFERENCIADA – REGRAS DO INCRA (SIRGAS 2000)')
        cert = bool(c.get('certificacao'))
        linhas, r = sigef.preparar(c['vertices'], c, certificacao=cert)
        self.rel['erros'] += r['erros']
        self.rel['avisos'] += r['avisos']
        self.rel['conferencias'] += [x for x in r['conferencias'] if not x.startswith('Área no SGL')]
        if r['erros']:
            raise ValueError('; '.join(r['erros'][:6]))
        self.linhas = linhas
        self.epsg = int(c['epsg'])
        fz = self.epsg - 31960 if 31960 < self.epsg < 32000 else self.epsg - 31954
        c.setdefault('fuso', f"{fz} {'S' if self.epsg < 32000 else 'N'}")
        c.setdefault('mc', f'{abs(fz * 6 - 183)}° O')
        tu = Transformer.from_crs(4674, self.epsg, always_xy=True)
        n = len(linhas)
        V = []
        for k, v in enumerate(linhas):
            E, N = tu.transform(v['lon'], v['lat'])
            V.append(dict(v=v['codigo'], E=E, N=N, Z=float(v['h']), conf=self._conf_nome(v), conf_doc=self._conf_doc(v)))
        utm = calc.perimetro(V, self.epsg)                   # só para desenho e conferência de geometria
        self.rel['erros'] += utm['erros']
        lados = []
        geo = [(v['lat'], v['lon'], float(v['h'])) for v in linhas]
        for i, v in enumerate(linhas):
            p, q, u = geo[i], geo[(i + 1) % n], geo[i - 1]
            az = geodesia.azimute_puissant(p, q)
            az_ant = geodesia.azimute_puissant(p, u)
            d = geodesia.distancia_horizontal(p, q)
            lu = utm['lados'][i]
            lados.append(dict(lu, v=v['codigo'], to=linhas[(i + 1) % n]['codigo'], az=az, dist=d, ang=(az_ant - az) % 360,
                              dist_utm=lu['dist'], az_utm=lu['az'], h=float(v['h']), lat=v['lat'], lon=v['lon'],
                              tipo=v['tipo'], metodo=v['metodo'], limite=v['limite'], sigma_p=v.get('sigma_p'),
                              precisao_exigida=v.get('precisao_exigida'), cns=v.get('cns', ''), matricula=v.get('matricula', ''),
                              nome_conf=v.get('descritivo', ''), doc_conf=v.get('doc', '')))
        area = geodesia.area_sgl(geo)
        per = sum(l['dist'] for l in lados)
        self.per = dict(utm, lados=lados, area=area, perimetro=per, area_utm=utm['area'], perimetro_utm=utm['perimetro'])
        self.V = V
        self.LOT = utm['poligono']
        self.via, self.eixo, self.curvas = {}, None, []
        self.rel['conferencias'].append(
            f"Área no SGL (Gauss, MTGIR 3.8.3) {fa(area)} m² ({fa(area / 10000)} ha) – perímetro {fa(per)} m "
            f"(distâncias horizontais MTGIR 3.8.4). No plano UTM, só para comparação: {fa(utm['area'])} m² e {fa(utm['perimetro'])} m.")
        soma = sum(l['ang'] for l in lados)
        if abs(soma - (n - 2) * 180) * 3600 > 1.0:
            self.rel['erros'].append(f'Soma dos ângulos internos {fa(soma, 6)}° difere de {(n - 2) * 180}° – conferir vértices.')
        self.rel['conferencias'].append(f'Azimutes geodésicos por Puissant (conferidos contra a solução exata em até 0,002"); '
                                        f'soma dos ângulos internos {fa(soma, 6)}° = ({n} − 2) × 180°.')
        if c.get('area_titulo'):
            dif = area - float(c['area_titulo'])
            self.rel['conferencias'].append(f"Área do título {fa(float(c['area_titulo']))} m² – diferença {fa(dif)} m² "
                                            f"({fa(dif / float(c['area_titulo']) * 100)} %).")
        sem_doc = [l['v'] for l in lados if not l['matricula'] and not l['doc_conf'] and not self._eh_publico(l['nome_conf'])]
        if sem_doc:
            self.rel['avisos'].append('Confrontante sem matrícula e sem CPF/CNPJ nos trechos que saem de: ' + ', '.join(sem_doc) +
                                      '. Se tiver matrícula, informe matrícula + CNS; se não tiver, nome + CPF ou razão social + CNPJ.')

    @staticmethod
    def _eh_publico(nome):
        return bool(nome) and any(w in nome.lower() for w in ('estrada', 'rodovia', 'rio ', 'córrego', 'corrego', 'arroio', 'sanga',
                                                               'lagoa', 'rua', 'avenida', 'servidão', 'servidao', 'br-', 'sc-'))

    @staticmethod
    def _conf_nome(v):
        return (v.get('descritivo') or '').strip() or (f"Matrícula {v['matricula']}" if v.get('matricula') else AP)

    @staticmethod
    def _conf_doc(v):
        partes = []
        if v.get('matricula'):
            partes.append(f"Mat. {v['matricula']}" + (f" – CNS {v['cns']}" if v.get('cns') else ''))
        if v.get('doc'):
            partes.append(v['doc'])
        return ' – '.join(partes)

    # ================================================================== prancha
    def montar(self):
        n = len(self.V)
        rh = 4.6
        h_tab = 6.0 + 5.2 + n * rh + 7.0
        assin = self.cfg.get('assinaturas_confrontantes', True)
        x0, y0, x1, y1 = self.LOT.bounds
        alvo = self._escala_alvo()
        escolha = None
        # folha pedida pelo profissional: só ela (antes a escolha automática podia parar numa folha menor)
        pedida = str(self.cfg.get('folha') or '').upper()
        nomes = [f[0] for f in self.FOLHAS]
        folhas = self.FOLHAS
        if pedida and pedida in nomes:
            folhas = tuple(f for f in self.FOLHAS if f[0] == pedida)
        elif pedida:
            self.rel['avisos'].append(f'Folha {pedida} não disponível para esta finalidade ({", ".join(nomes)}); usada a automática.')
        for nome, W, H in folhas:
            LX1 = W - 174.0
            base_tab = 10.0 + 47.0 + 5.0 + (43.0 if assin else 0.0)
            topo_tab = base_tab + h_tab
            FR = (25.0, topo_tab + 5.0, LX1, H - 10.0)
            wx, wy = FR[2] - FR[0] - 8, FR[3] - FR[1] - 14 - 8
            if wy < 110:
                continue
            esc = self.cfg.get('escala') or next((e for e in ESCALAS_R if (x1 - x0) * 1000 / e <= 0.8 * wx and (y1 - y0) * 1000 / e <= 0.8 * wy), None)
            if esc:
                escolha = (nome, W, H, LX1, base_tab, topo_tab, FR, esc)
                if esc <= alvo or self.cfg.get('folha') == nome:
                    break
        if not escolha and folhas is not self.FOLHAS:
            self.rel['avisos'].append(f'O imóvel não cabe na folha {pedida} numa escala padrão; usada a folha automática.')
            self.cfg.pop('folha', None)
            return self.montar()
        if not escolha:
            raise ValueError('O imóvel não cabe em folha A0 numa escala padrão.')
        if escolha[7] > alvo:
            self.rel['avisos'].append(f'Escala 1:{escolha[7]} (o desejável para a área seria 1:{alvo}).')
        nome, W, H, LX1, base_tab, topo_tab, FR, esc = escolha
        self.folha_nome, self.cfg['escala'] = nome, esc
        F = Folha(W, H, 'FOLHA 01')
        self.F = F
        self.MOLD = box(25, 10, W - 10, H - 10)
        F.rect(0, 0, W, H, 'PRANCHA_LINHAS')
        F.rect(25, 10, W - 10, H - 10, 'PRANCHA_MOLDURA')
        self.FR, self.BAND = FR, 14.0
        self.RC0, self.RC1 = LX1 + 5.0, W - 10.0
        self._escala_e_janela()
        self._planta_rural()
        self._tabela(base_tab, topo_tab, rh)
        if assin:
            self._assinaturas((25.0, base_tab - 5.0 - 38.0, LX1, base_tab - 5.0))
        self._notas_rural((25.0, 10.0, LX1 - 115.0, 57.0))
        self._convencoes_rural((LX1 - 110.0, 10.0, LX1, 57.0))
        # coluna direita (de baixo para cima: carimbo, quadro de áreas, confrontações; situação no topo)
        topo_kb = base_tab - 5.0 if assin else 100.0          # carimbo alinhado com o quadro de assinaturas
        self.KB = (self.RC0, 10.0, self.RC1, topo_kb)
        self._carimbo(f'01/01 – {nome}')
        qa = (self.RC0, topo_kb + 5.0, self.RC1, topo_kb + 5.0 + self._altura_quadro_areas())
        self._quadro_areas(qa)
        h_conf = 9.0 + 7.5 * len(self._grupos())
        topo_conf = max(topo_tab, qa[3] + 5.0 + h_conf)       # alinhado com o topo da tabela quando couber
        h_sit = self._altura_situacao()
        sse = None
        if h_sit:
            base_sit = H - 10.0 - h_sit                       # quadro da imagem na proporção dela, encostado no topo
            sobra = base_sit - 5.0 - topo_conf
            if sobra >= 55.0:                                 # espaço de sobra: Situação sem escala (vetorial) entre os quadros
                sse = (self.RC0, topo_conf + 5.0, self.RC1, base_sit - 5.0)
            elif sobra > 0:
                topo_conf = base_sit - 5.0
        if self.cfg.get('situacao_lotes') and not sse:       # planta individual de lote: situação da gleba sempre presente
            topo_conf = min(topo_conf, max(qa[3] + 5.0 + h_conf, topo_tab))
            alto = 48.0 if not h_sit or H - 10.0 - (topo_conf + 53.0) < h_sit else max(48.0, H - 10.0 - h_sit - 5.0 - topo_conf - 5.0)
            sse = (self.RC0, topo_conf + 5.0, self.RC1, topo_conf + 5.0 + alto)
        cb = (self.RC0, qa[3] + 5.0, self.RC1, topo_conf)
        self._confrontacoes_rural(cb)
        if sse:
            self._situacao_sem_escala(sse)
            self._situacao_rural((self.RC0, sse[3] + 5.0, self.RC1, H - 10.0))
        else:
            self._situacao_rural((self.RC0, cb[3] + 5.0, self.RC1, H - 10.0))
        self._conferir_layout()

    def _escala_e_janela(self):
        F, FR = self.F, self.FR
        self.esc = self.cfg['escala']
        self.SC = self.esc / 1000.0
        cx, cy = self.LOT.centroid.coords[0]
        x0, y0, x1, y1 = self.LOT.bounds
        F.set_janela((x0 + x1) / 2, (y0 + y1) / 2, (FR[0] + FR[2]) / 2, (FR[1] + self.BAND + FR[3]) / 2, self.SC)
        self.WIN = box(FR[0], FR[1] + self.BAND, FR[2], FR[3])
        self.WIN_IN = self.WIN.buffer(-2.0)

    # ---------------------------------------------------------------- planta
    def _planta_rural(self):
        F, FR = self.F, self.FR
        F.rect(*FR, lay='PRANCHA_MOLDURA')
        F.line((FR[0], FR[1] + self.BAND), (FR[2], FR[1] + self.BAND), 'PRANCHA_MOLDURA')
        LOTm = Polygon(F.mmv(list(self.LOT.exterior.coords)))
        self.LOTm = LOTm
        F.hatch_geom(LOTm, 'PERIMETRO_FUNDO', (253, 236, 236))
        g_mm = 50.0                                            # quadrícula com quadrados grandes (~5 cm no papel)
        gstep = min((x for x in (10, 20, 25, 50, 100, 200, 250, 500, 1000, 2000) if x / self.SC >= g_mm), default=2000)
        self.gstep = gstep
        E0, N0, x0, y0, s = F.janela
        Emin, Emax = E0 + (FR[0] - x0) * s, E0 + (FR[2] - x0) * s
        Nmin, Nmax = N0 + (FR[1] + self.BAND - y0) * s, N0 + (FR[3] - y0) * s
        self.grade = (Emin, Emax, Nmin, Nmax)
        for Eg in np.arange(math.ceil(Emin / gstep) * gstep, Emax, gstep):
            F.line(F.mm(Eg, Nmin), F.mm(Eg, Nmax), 'GRADE_UTM')
        for Ng in np.arange(math.ceil(Nmin / gstep) * gstep, Nmax, gstep):
            F.line(F.mm(Emin, Ng), F.mm(Emax, Ng), 'GRADE_UTM')
        self._desenhar_via()
        F.pline(list(LOTm.exterior.coords), 'PERIMETRO', closed=True)
        F.hard.append(LOTm.exterior)
        for vv, l in zip(self.V, self.per['lados']):
            p = F.mm(vv['E'], vv['N'])
            if l['tipo'] == 'M':                               # marco: círculo cheio; ponto: vazado; virtual: quadrado vazado
                F.circle(p, 0.75, 'VERTICES', fill=(0, 0, 0))
            elif l['tipo'] == 'V':
                F.rect(p[0] - 0.65, p[1] - 0.65, p[0] + 0.65, p[1] + 0.65, 'VERTICES')
            else:
                F.circle(p, 0.7, 'VERTICES', fill=(255, 255, 255))
            F.ocupar(Point(p).buffer(1.0))
        self.CLm = []
        self.P1 = np.array(F.mm(self.V[0]['E'], self.V[0]['N']))
        self.P2 = np.array(F.mm(self.V[1]['E'], self.V[1]['N']))
        self._desenhar_extra()
        self._norte()
        self._rotulos_vertices()
        self._medidas()
        if not getattr(self, 'sem_texto_area', False):
            self._texto_area()
        self._medidas_extra()
        self._confrontantes_rural()
        self._grade_rotulos()
        self.cfg.setdefault('titulo', 'PLANTA TOPOGRÁFICA – IMÓVEL RURAL')
        self._faixa_titulo()

    def _rotulos_vertices(self):
        """nome/código colado ao vértice, sem chamada, fora do imóvel de preferência; mais perto do seu vértice que de outro"""
        F = self.F
        n = len(self.V)
        P_ = [np.array(F.mm(v['E'], v['N'])) for v in self.V]
        for i, v in enumerate(self.V):
            P = P_[i]
            u1 = (P_[i - 1] - P) / np.linalg.norm(P_[i - 1] - P)
            u2 = (P_[(i + 1) % n] - P) / np.linalg.norm(P_[(i + 1) % n] - P)
            bis = -(u1 + u2)
            bis = bis / np.linalg.norm(bis) if np.linalg.norm(bis) > 1e-9 else np.array([u1[1], -u1[0]])
            if self.LOTm.contains(Point(*(P + bis * 0.5))):
                bis = -bis
            base = math.degrees(math.atan2(bis[1], bis[0]))
            feito = False
            for h in (1.8, 1.6, 1.4, 1.25):
                w = tw(v['v'], h, True)
                best = None
                for rk in range(0, 360, 15):
                    a = math.radians(base + (rk if rk <= 180 else rk - 360))
                    d = np.array([math.cos(a), math.sin(a)])
                    for extra in (0.0, 0.5, 1.0, 1.8, 2.8):
                        r = 1.1 + abs(d[0]) * w / 2 + abs(d[1]) * h / 2 + extra
                        cc = P + d * r
                        g = F.caixa(cc[0], cc[1], v['v'], h, 0, 'MC', True, 0.2)
                        dono = min(range(n), key=lambda k: g.distance(Point(*P_[k])))
                        if dono == i and F.livre(g, self.WIN_IN):
                            sc = extra + min(abs(rk), 360 - rk) / 60 + (1.5 if g.intersects(self.LOTm) else 0)
                            if best is None or sc < best[0]:
                                best = (sc, cc)
                            break
                if best:
                    F.text(best[1][0], best[1][1], v['v'], h, 'TEXTO_VERTICES', al='MC', bold=True, pad=0.2)
                    feito = True
                    break
            if not feito:
                self.rel['erros'].append(f"Nome do vértice {v['v']} sem espaço junto ao vértice.")

    def _desenhar_via(self):
        pass

    def _altura_quadro_areas(self):
        return 30.0 if self.cfg.get('area_titulo') else 21.0

    def _desenhar_extra(self):
        pass

    def _medidas_extra(self):
        pass

    def _txt_medida(self, l):
        return f"{fa(l['dist'])} m – Az {dms_az(l['az'])}"     # distância horizontal e azimute geodésico em todos os lados

    def _medida_lado(self, i, h, obliqua):
        if Prancha._medida_lado(self, i, h, obliqua=False):
            return True
        return self._medida_duas_linhas(i, h, obliqua)

    def _medida_duas_linhas(self, i, h, obliqua):
        """distância numa linha e azimute na de baixo, paralelas ao lado (ou oblíquas, em lado muito curto)"""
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
            nr = -nr
        t1, t2 = f"{fa(l['dist'])} m", f"Az {dms_az(l['az'])}"
        w = max(tw(t1, h, True), tw(t2, h, True))
        meu = LineString([tuple(P), tuple(Q)])
        viz = {(i - 1) % n, (i + 1) % n} if seg < 6.0 else set()
        outros = [LineString([F.mm(self.V[k]['E'], self.V[k]['N']), F.mm(self.V[(k + 1) % n]['E'], self.V[(k + 1) % n]['N'])])
                  for k in range(n) if k != i and k not in viz]
        base = legivel(math.degrees(math.atan2(d[1], d[0])))
        angs = (0,) if not obliqua else (45, -45, 60, -60, 30, -30, 90, 0)
        for ang in angs:
            rot = legivel(base + ang)
            up = np.array([-math.sin(math.radians(rot)), math.cos(math.radians(rot))])
            if not obliqua and w + 1.0 > seg:
                return False
            for sg in (1, -1):
                for dist in ((h + 0.9, h + 1.5, h + 2.3) if not obliqua else tuple(np.arange(2.0, 9.0 if seg >= 6.0 else 13.0, 0.5))):
                    c = M + nr * sg * dist
                    c1, c2 = c + up * (h * 0.75), c - up * (h * 0.75)
                    g1 = F.caixa(c1[0], c1[1], t1, h, rot, 'MC', True, 0.35)
                    g2 = F.caixa(c2[0], c2[1], t2, h, rot, 'MC', True, 0.35)
                    ctr = Point(*c)
                    if F.livre(g1, self.WIN_IN) and F.livre(g2, self.WIN_IN) and not g1.intersects(g2.buffer(-0.15)) and \
                            all(ctr.distance(o) > ctr.distance(meu) for o in outros):
                        F.text(c1[0], c1[1], t1, h, 'TEXTO_MEDIDAS', rot=rot, al='MC', bold=True, pad=0.2)
                        F.text(c2[0], c2[1], t2, h, 'TEXTO_AZIMUTE', rot=rot, al='MC', bold=True, pad=0.2)
                        self.duas_linhas = getattr(self, 'duas_linhas', 0) + 1
                        return True
        return False

    def _grupos(self):
        """trechos consecutivos com o mesmo confrontante (um rótulo e uma linha de confrontação por trecho)"""
        L = self.per['lados']
        n = len(L)
        chave = lambda l: (l['conf'], l['conf_doc'])
        ini = next((i for i in range(n) if chave(L[i]) != chave(L[i - 1])), 0)
        grupos, cur = [], [ini]
        for k in range(1, n):
            i = (ini + k) % n
            if chave(L[i]) == chave(L[cur[-1]]):
                cur.append(i)
            else:
                grupos.append(cur)
                cur = [i]
        grupos.append(cur)
        return grupos

    def _confrontantes_rural(self):
        """nome (e, abaixo, matrícula/CNS ou CPF/CNPJ) centralizado no trecho inteiro do confrontante, por fora, paralelo"""
        F = self.F
        n = len(self.V)
        for gr in self._grupos():
            l0 = self.per['lados'][gr[0]]
            pts = [np.array(F.mm(self.V[i]['E'], self.V[i]['N'])) for i in gr] + [np.array(F.mm(self.V[(gr[-1] + 1) % n]['E'], self.V[(gr[-1] + 1) % n]['N']))]
            ln = LineString([tuple(p) for p in pts])
            ok = False
            tentativas = [(hn, larg) for hn in (1.7, 1.5) for larg in (max(ln.length * 0.85, 35), 60, 42)] + [(1.35, 42)]
            for hn, larg in tentativas:
                hd = hn - 0.2
                linhas_txt = [(t, hn, True) for t in _quebra(l0['conf'], hn, larg, bold=True)]
                if l0['conf_doc']:
                    linhas_txt.append((l0['conf_doc'], hd, False))
                nl = len(linhas_txt)
                for frac in (0.5, 0.42, 0.58, 0.34, 0.66, 0.26, 0.74, 0.18, 0.82):
                    m = ln.interpolate(frac, normalized=True)
                    seg = min(range(len(pts) - 1), key=lambda k: LineString([tuple(pts[k]), tuple(pts[k + 1])]).distance(m))
                    P, Q = pts[seg], pts[seg + 1]
                    d = (Q - P) / np.linalg.norm(Q - P)
                    nr = np.array([d[1], -d[0]])
                    M = np.array([m.x, m.y])
                    if self.LOTm.contains(Point(*(M + nr * 0.2))):
                        nr = -nr
                    rot = legivel(math.degrees(math.atan2(d[1], d[0])))
                    up = np.array([-math.sin(math.radians(rot)), math.cos(math.radians(rot))])
                    fora_em_cima = float(np.dot(up, nr)) > 0          # topo do texto voltado para fora do imóvel
                    for off in (3.6, 4.6, 5.8, 7.2, 9.0, 11.0, 13.5, 16.0, 19.0, 22.0):
                        gs = []
                        for k, (s_, h_, b_) in enumerate(linhas_txt):
                            cc = M + nr * (off + ((nl - 1 - k) if fora_em_cima else k) * (hn + 0.8))
                            gs.append((cc, s_, h_, b_, F.caixa(cc[0], cc[1], s_, h_, rot, 'MC', b_, 0.9)))   # folga maior: nome nunca encosta na medida
                        if all(F.livre(g, self.WIN_IN) and not g.intersects(self.LOTm) for *_, g in gs):
                            for cc, s_, h_, b_, g in gs:
                                pend = AP in s_
                                F.text(cc[0], cc[1], s_, h_, 'PRANCHA_PENDENCIAS' if pend else 'TEXTO_CONFRONTANTES', rot=rot, al='MC',
                                       bold=b_, rgb=RED if pend else None)
                            ok = True
                            break
                    if ok:
                        break
                if ok:
                    break
            if not ok:
                self.rel['erros'].append(f"Confrontante do trecho {l0['v']} sem espaço na planta.")

    # ---------------------------------------------------------------- tabela analítica (padrão INCRA)
    def _tabela(self, y0, y1, rh):
        F = self.F
        TB = (25.0, y0, self.RC0 - 5.0, y1)
        y = _quadro(F, *TB, 'TABELA ANALÍTICA – VÉRTICES, AZIMUTES GEODÉSICOS E DISTÂNCIAS (SIRGAS 2000)')
        cols = [('Vértice', 27), ('Tipo', 9), ('Longitude', 29), ('Latitude', 29), ('Alt. h (m)', 15), ('N (UTM)', 22),
                ('E (UTM)', 20), ('Método', 13), ('Para', 27), ('Azimute', 19), ('Distância', 18), ('Limite', 12)]
        cols.append(('Confrontante', TB[2] - TB[0] - sum(w for _, w in cols)))
        hs = 1.5
        th = 5.2
        x = TB[0]
        for name, w in cols:
            F.rect(x, y - th, x + w, y)
            F.text(x + w / 2, y - th / 2, name, hs, al='MC', bold=True)
            x += w
        yy = y - th
        for l in self.per['lados']:
            conf = l['conf'] + (f" – {l['conf_doc']}" if l['conf_doc'] else '')
            vals = [l['v'], l['tipo'], calc.gms4(l['lon'], 'L', 'O'), calc.gms4(l['lat'], 'N', 'S'), fa(l['h']), fa(l['N']), fa(l['E']),
                    l['metodo'], l['to'], dms_az(l['az']), fa(l['dist']) + ' m', l['limite'], conf]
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
        a = self.per['area']
        F.text(TB[0] + 2.5, yy - 3.4, 'Sentido horário a partir do vértice mais ao norte. Coordenadas geodésicas SIRGAS 2000, altitude elipsoidal; '
               'azimutes geodésicos (Puissant), distâncias horizontais e área no SGL (MTGIR 2ª ed., 3.8).', 1.35)
        F.text(TB[2] - 2.5, yy - 3.4, f'Área: {fa(a)} m² ({fa(a / 10000)} ha)     Perímetro: {fa(self.per["perimetro"])} m', 2.2, al='MR', bold=True)

    # ---------------------------------------------------------------- assinaturas dos confrontantes
    def _assinaturas(self, SB):
        F = self.F
        y = _quadro(F, *SB, 'CONFRONTANTES – ASSINATURAS')
        pessoas = []
        for gr in self._grupos():
            l = self.per['lados'][gr[0]]
            if self._eh_publico(l['nome_conf']) and not l['doc_conf']:
                continue
            item = (l['conf'], l['conf_doc'])
            if item not in pessoas:
                pessoas.append(item)
        if not pessoas:
            F.text((SB[0] + SB[2]) / 2, (SB[1] + y) / 2, 'Sem confrontantes particulares.', 1.6, al='MC')
            return
        w = (SB[2] - SB[0]) / len(pessoas)
        for j, (nm, doc) in enumerate(pessoas):
            x0 = SB[0] + j * w
            if j:
                F.line((x0, SB[1]), (x0, y))
            sy = SB[1] + 10.0
            F.line((x0 + 5, sy), (x0 + w - 5, sy))
            F.text(x0 + w / 2, sy - 2.6, _cabe(nm, 1.5, w - 4), 1.5, al='MC', bold=True, rgb=RED if AP in nm else None)
            if doc:
                F.text(x0 + w / 2, sy - 5.2, _cabe(doc, 1.35, w - 4), 1.35, al='MC')
        livre = y - 2 - (SB[1] + 10.0)
        if livre < 18:
            self.rel['erros'].append(f'Assinaturas dos confrontantes com {livre:.1f} mm livres (mínimo ~20 mm).')

    # ---------------------------------------------------------------- notas e convenções
    def notas_auto(self):
        c = self.cfg
        lv = c.get('levantamento_info', {})
        L = self.per['lados']
        fz = self.epsg - 31960 if 31960 < self.epsg < 32000 else self.epsg - 31954
        mc = abs(fz * 6 - 183)
        n = [f"Sistema Geodésico de Referência SIRGAS 2000. Coordenadas geodésicas (latitude, longitude e altitude elipsoidal); "
             f"coordenadas planas UTM fuso {fz} {'S' if self.epsg < 32000 else 'N'} (MC {mc}° O) só para referência e quadrícula.",
             "Azimutes geodésicos calculados pelo problema inverso de Puissant; distâncias horizontais e área calculadas conforme o "
             "Manual Técnico para Georreferenciamento de Imóveis Rurais – 2ª ed. (INCRA, Portaria 2.502/2022), itens 3.8.3 e 3.8.4; "
             "área pela fórmula de Gauss no Sistema Geodésico Local (SGL).",
             f"Levantamento por {val(lv, 'metodo')} em {val(lv, 'data')}; {val(lv, 'base')}; {val(lv, 'precisao')}."]
        usados_m = sorted({l['metodo'] for l in L})
        usados_l = sorted({l['limite'] for l in L})
        n.append('Métodos de posicionamento: ' + '; '.join(f"{m} – {METODO_NOME.get(m, m)}" for m in usados_m) + '.')
        n.append('Tipos de limite: ' + '; '.join(f"{x} – {LIMITE_NOME.get(x, x)}" for x in usados_l) + '.')
        if c.get('certificacao'):
            n.append('Peça complementar: a planta e o memorial oficiais são os gerados pelo SIGEF após a certificação.')
        n += c.get('notas_extra', [])
        n.append(c.get('normas', 'MTGIR 2ª ed. e Manual de Limites e Confrontações (INCRA); ABNT NBR 13.133 e NBR 17.047.'))
        return n

    def _notas_rural(self, NB):
        F = self.F
        y = _quadro(F, *NB, 'NOTAS') - 2.2
        NW = NB[2] - NB[0] - 6
        for k, s in enumerate(self.notas_auto()):
            for ln in _quebra(f'{k + 1}. {s}', 1.35, NW):
                if y < NB[1] + 1.5:
                    self.rel['erros'].append('Notas não cabem no quadro.')
                    return
                F.text(NB[0] + 3, y, ln, 1.35, 'PRANCHA_PENDENCIAS' if AP in ln else 'PRANCHA_TEXTO', al='TL', rgb=RED if AP in ln else None)
                y -= 1.35 * 1.6
            y -= 0.6

    def _convencoes_rural(self, VB):
        F = self.F
        y = _quadro(F, *VB, 'CONVENÇÕES') - 4.0
        tipos = {l['tipo'] for l in self.per['lados']}
        it = [('lin', 'Perímetro do imóvel')]
        it += [(t, f'Vértice tipo {t} – {TIPO_NOME[t]}') for t in ('M', 'P', 'V', 'O') if t in tipos]
        it += [('area', 'Área do imóvel'), ('grid', f'Quadrícula UTM ({self.gstep} m)')]
        dy = min(4.2, (y - VB[1] - 2) / max(len(it) - 1, 1))
        for k, (kind, txt) in enumerate(it):
            bx, by = VB[0] + 4, y - k * dy
            if kind == 'lin':
                F.line((bx, by), (bx + 10, by), 'PERIMETRO')
            elif kind == 'M':
                F.circle((bx + 5, by), 0.75, 'VERTICES', fill=(0, 0, 0))
            elif kind in ('P', 'O'):
                F.circle((bx + 5, by), 0.7, 'VERTICES', fill=(255, 255, 255))
            elif kind == 'V':
                F.rect(bx + 4.35, by - 0.65, bx + 5.65, by + 0.65, 'VERTICES')
            elif kind == 'area':
                F.hatch([[(bx, by - 1.3), (bx + 10, by - 1.3), (bx + 10, by + 1.3), (bx, by + 1.3)]], 'PERIMETRO_FUNDO', (253, 236, 236))
                F.rect(bx, by - 1.3, bx + 10, by + 1.3, 'PERIMETRO')
            elif kind == 'grid':
                F.line((bx, by), (bx + 10, by), 'GRADE_UTM')
                F.line((bx + 5, by - 1.5), (bx + 5, by + 1.5), 'GRADE_UTM')
            F.text(bx + 13, by, _cabe(txt, 1.45, VB[2] - bx - 15), 1.45)

    # ---------------------------------------------------------------- coluna direita
    def _situacao_sem_escala(self, SB):
        """croqui vetorial do imóvel com as vias e os confrontantes, sem escala, norte para cima"""
        F = self.F
        lotes = self.cfg.get('situacao_lotes')
        y = _quadro(F, *SB, self.cfg.get('titulo_situacao', 'SITUAÇÃO – SEM ESCALA'))
        x0, y0, x1, y1 = SB[0] + 6, SB[1] + 9, SB[2] - 6, y - 6
        P = [(v['E'], v['N']) for v in self.V]
        if lotes:                                              # gleba com os lotes numerados; lote atual destacado
            from shapely.ops import unary_union as _uu
            G = _uu([Polygon(l['coords']) for l in lotes])
            bx0, by0, bx1, by1 = G.bounds
            cx, cy = (bx0 + bx1) / 2, (by0 + by1) / 2
            k = min((x1 - x0) / ((bx1 - bx0) * 1.25 or 1), (y1 - y0) / ((by1 - by0) * 1.25 or 1))
            mx, my = (x0 + x1) / 2, (y0 + y1) / 2
            T = lambda p: (mx + (p[0] - cx) * k, my + (p[1] - cy) * k)
            for l in lotes:
                poly = [T(p) for p in l['coords']]
                if l.get('atual'):
                    F.hatch([poly], 'PERIMETRO_FUNDO', (250, 205, 205))
                F.pline(poly, 'PERIMETRO' if l.get('atual') else 'DIVISA_LOTES', closed=True)
                c = Polygon(poly).representative_point()
                F.text(c.x, c.y, l['nome'], 1.5 if l.get('atual') else 1.3, 'TEXTO_LOTES', al='MC', bold=bool(l.get('atual')), ocupa=False)
            F.pline([T(p) for p in G.exterior.coords], 'PERIMETRO', closed=True)
            F.text((SB[0] + SB[2]) / 2, SB[1] + 3.5, 'Croqui sem escala – norte para cima', 1.3, al='MC', ocupa=False)
            return
        bx0, by0, bx1, by1 = self.LOT.bounds
        cx, cy = (bx0 + bx1) / 2, (by0 + by1) / 2
        k = min((x1 - x0) / ((bx1 - bx0) * 1.9 or 1), (y1 - y0) / ((by1 - by0) * 1.9 or 1))
        mx, my = (x0 + x1) / 2, (y0 + y1) / 2
        T = lambda p: (mx + (p[0] - cx) * k, my + (p[1] - cy) * k)
        janela = box(x0 - 4, y0 - 4, x1 + 4, y1 + 4)
        for nome, ln in getattr(self, 'via', {}).items():
            g = LineString([T(p) for p in ln]).intersection(janela)
            for parte in (getattr(g, 'geoms', None) or [g]):
                if not parte.is_empty and parte.geom_type == 'LineString':
                    F.pline(list(parte.coords), 'MEIO_FIO' if 'meio_fio' in nome else 'ALINHAMENTO_PREDIAL')
        poly = [T(p) for p in P]
        F.hatch([poly], 'PERIMETRO_FUNDO', (253, 236, 236))
        F.pline(poly, 'PERIMETRO', closed=True)
        n = len(self.V)
        usados = []
        for gr in self._grupos():                              # confrontante de cada trecho, por fora, sem documento
            l0 = self.per['lados'][gr[0]]
            a_ = np.array(poly[gr[0]])
            b_ = np.array(poly[(gr[-1] + 1) % n])
            m = (a_ + b_) / 2
            d = b_ - a_
            if np.linalg.norm(d) < 1e-6:
                continue
            d = d / np.linalg.norm(d)
            nr = np.array([d[1], -d[0]])
            if Polygon(poly).contains(Point(*(m + nr * 0.3))):
                nr = -nr
            rot = legivel(math.degrees(math.atan2(d[1], d[0])))
            txt = _cabe(l0['conf'], 1.25, min(60, max(25, float(np.linalg.norm(b_ - a_)) * 1.3)))
            for off in (3.0, 5.0, 7.0):
                c = m + nr * off
                g = F.caixa(c[0], c[1], txt, 1.25, rot, 'MC', False)
                if janela.contains(g) and not g.intersects(Polygon(poly)) and all(not g.intersects(o) for o in usados):
                    F.text(c[0], c[1], txt, 1.25, 'TEXTO_CONFRONTANTES', rot=rot, al='MC', ocupa=False)
                    usados.append(g)
                    break
        F.text((SB[0] + SB[2]) / 2, SB[1] + 3.5, 'Croqui sem escala – norte para cima', 1.3, al='MC', ocupa=False)

    def _altura_situacao(self):
        img = self._garantir_situacao(1.6)
        if not img or not os.path.exists(os.path.join(self.base, img)):
            return None
        from PIL import Image
        with Image.open(os.path.join(self.base, img)) as im:
            W, H = im.size
        return (self.RC1 - self.RC0 - 5.0) * H / W + 7.0 + 8.5     # imagem + título + legenda

    def _situacao_rural(self, LB):
        F, c = self.F, self.cfg
        y = _quadro(F, *LB, 'PLANTA DE SITUAÇÃO E LOCALIZAÇÃO')
        x0, y0, x1, y1 = LB[0] + 2.5, LB[1] + 6, LB[2] - 2.5, y - 2.5
        img = self._garantir_situacao((x1 - x0) / max(y1 - y0, 1e-6))
        if img and os.path.exists(os.path.join(self.base, img)):
            from PIL import Image
            path = os.path.join(self.base, img)
            with Image.open(path) as im:                     # imagem inteira (sem cortar o imóvel), centrada no quadro
                W, H = im.size
                out = os.path.join(self.saida_dir, 'Situacao_Localizacao.jpg')
                im.convert('RGB').save(out, quality=93)
            bw, bh = x1 - x0, y1 - y0
            k = min(bw / W, bh / H)
            iw, ih = W * k, H * k
            ix, iy = x0 + (bw - iw) / 2, y0 + (bh - ih) / 2
            F.image(out, ix, iy, iw, ih)
            F.rect(ix, iy, ix + iw, iy + ih, 'SITUACAO')
            F.text((LB[0] + LB[2]) / 2, LB[1] + 3, c.get('situacao_legenda', 'Imagem de satélite – sem escala'), 1.35, al='MC')
        else:
            F.text((x0 + x1) / 2, (y0 + y1) / 2, AP + ' – imagem de satélite', 1.6, 'PRANCHA_PENDENCIAS', al='MC', rgb=RED)
            self.rel['pendencias'].append('Imagem da Planta de Situação e Localização: o satélite não carregou agora – gere de novo ou envie a imagem.')

    def _confrontacoes_rural(self, CB):
        F = self.F
        y = _quadro(F, *CB, 'CONFRONTAÇÕES') - 3.4
        n = len(self.V)
        W = CB[2] - CB[0] - 6
        for gr in self._grupos():
            L = [self.per['lados'][i] for i in gr]
            dist = sum(l['dist'] for l in L)
            # ponto cardeal pelo azimute médio da normal externa do trecho (ponderado pela distância)
            sx = sum(l['dist'] * math.sin(math.radians(l['normal_az'])) for l in L)
            sy = sum(l['dist'] * math.cos(math.radians(l['normal_az'])) for l in L)
            card = calc.cardeal(math.degrees(math.atan2(sx, sy)) % 360)
            s1 = f"{card}: {L[0]['v']} a {self.per['lados'][(gr[-1] + 1) % n]['v']} – {fa(dist)} m" + (f' ({len(L)} segmentos)' if len(L) > 1 else '')
            s2 = L[0]['conf'] + (f" – {L[0]['conf_doc']}" if L[0]['conf_doc'] else '')
            if y < CB[1] + 5:
                self.rel['erros'].append('Confrontações não cabem no quadro.')
                return
            F.text(CB[0] + 3, y, _cabe(s1, 1.5, W), 1.5, bold=True)
            s2 = _cabe(s2, 1.4, W)
            F.text(CB[0] + 3, y - 2.8, s2, 1.4, 'PRANCHA_PENDENCIAS' if AP in s2 else 'PRANCHA_TEXTO', rgb=RED if AP in s2 else None)
            y -= 7.5

    def _quadro_areas(self, QB):
        F, c = self.F, self.cfg
        y = _quadro(F, *QB, 'QUADRO DE ÁREAS') - 3.6
        a = self.per['area']
        linhas = [('Área levantada (SGL – INCRA)', f'{fa(a)} m² ({fa(a / 10000)} ha)', True),
                  ('Perímetro', f"{fa(self.per['perimetro'])} m", False)]
        if c.get('area_titulo'):
            at = float(c['area_titulo'])
            linhas += [('Área do título / matrícula', f'{fa(at)} m² ({fa(at / 10000)} ha)', False),
                       ('Diferença', f'{fa(a - at)} m² ({fa((a - at) / at * 100)} %)', False)]
        for lab, v, b in linhas:
            F.text(QB[0] + 3, y, lab, 1.55, bold=b)
            F.text(QB[2] - 3, y, v, 1.6, al='MR', bold=b)
            y -= 4.4

    def _linhas_carimbo(self, k_, a, folha):
        return [('MUNICÍPIO:', val(k_, 'municipio'), 'CCIR/SNCR:', k_.get('ccir') or '–'),
                ('MATRÍCULA:', (k_.get('matricula') or 'Sem registro') if k_.get('sem_registro') else val(k_, 'matricula'),
                 'CNS:', k_.get('cns') or '–'),
                ('ÁREA:', f'{fa(a)} m² ({fa(a / 10000)} ha)', 'PERÍMETRO:', f"{fa(self.per['perimetro'])} m"),
                ('ART/TRT nº:', val(k_, 'art'), 'ESCALA:', f'1:{self.esc}'),
                ('DATA:', val(k_, 'data'), 'LEVANTAM.:', val(k_, 'data_levantamento')),
                ('FOLHA:', folha, 'SISTEMA:', 'SIRGAS 2000')]

    # ================================================================== saída
    def gerar(self, saida_dir, nome):
        import json
        from motor.folha import salvar_dxf
        os.makedirs(saida_dir, exist_ok=True)
        self.saida_dir = saida_dir
        self.carregar()
        self.montar()
        pdf = os.path.join(saida_dir, nome + '.pdf')
        dxf = os.path.join(saida_dir, nome + '.dxf')
        self.F.pdf(pdf)
        E0, N0, x0, y0, s = self.F.janela
        salvar_dxf([self.F], dxf, s, [(E0 - x0 * s, N0 - y0 * s)])
        json.dump(self.rel, open(os.path.join(saida_dir, nome + '_conferencias.json'), 'w'), ensure_ascii=False, indent=1)
        return pdf, dxf, self.rel
