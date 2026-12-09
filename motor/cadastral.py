"""Plantas URBANAS de um perímetro, no plano UTM (Prefeitura / Registro de Imóveis) – Geoprancha.

finalidade:
  planimetrico  – Levantamento topográfico planimétrico cadastral (ABNT NBR 13.133 / 17.047)
  usucapiao     – Planta para fins de usucapião (Lei 6.015/73, art. 216-A; Provimento CNJ 149/2023)
  retificacao   – Planta de retificação de área (Lei 6.015/73, arts. 212 e 213)
Mesmo layout aprovado da planta rural (planta, tabela analítica, assinaturas dos confrontantes, notas e convenções
à esquerda; situação, confrontações, quadro de áreas e carimbo à direita), começando em A3.
Coordenadas, azimutes, distâncias e área no plano UTM – iguais na planta, na tabela e no memorial.
"""
import re
from shapely.geometry import LineString
from motor import calc
from motor.planialt import leitor
from motor.calc import fa
from motor.planialt import AP, RED, _cabe, _quadro, _quebra, linha_media, val
from motor.rural import PranchaRural
from motor.folha import tw

FIN = {
    'planimetrico': ('LEVANTAMENTO TOPOGRÁFICO PLANIMÉTRICO CADASTRAL', 'GEORREFERENCIADO – SIRGAS 2000', False,
                     'ABNT NBR 13.133 e ABNT NBR 17.047.'),
    'usucapiao': ('PLANTA PARA FINS DE USUCAPIÃO', 'LEVANTAMENTO TOPOGRÁFICO PLANIMÉTRICO GEORREFERENCIADO', True,
                  'Lei 6.015/73, art. 216-A; Provimento CNJ nº 149/2023; ABNT NBR 13.133 e NBR 17.047.'),
    'retificacao': ('PLANTA DE RETIFICAÇÃO DE ÁREA', 'LEVANTAMENTO TOPOGRÁFICO PLANIMÉTRICO GEORREFERENCIADO', True,
                    'Lei 6.015/73, arts. 212 e 213; ABNT NBR 13.133 e NBR 17.047.'),
}


class PranchaCadastral(PranchaRural):
    FOLHAS = (('A3', 420.0, 297.0), ('A2', 594.0, 420.0), ('A1', 841.0, 594.0), ('A0', 1189.0, 841.0))

    def _escala_alvo(self):
        a = self.per['area']
        return 250 if a <= 1500 else 500 if a <= 6000 else 1000 if a <= 25000 else 2000 if a <= 100000 else 5000

    # ================================================================== dados (perímetro escolhido no levantamento)
    def carregar(self):
        c = self.cfg
        fin = c.get('finalidade', 'planimetrico')
        if fin not in FIN:
            raise ValueError(f'Finalidade desconhecida: {fin}')
        tit, sub, assin, normas = FIN[fin]
        c.setdefault('titulo', tit)
        c.setdefault('carimbo_titulo', tit)
        c.setdefault('carimbo_subtitulo', sub)
        c.setdefault('assinaturas_confrontantes', assin)
        c.setdefault('normas', normas)
        c.setdefault('memorial_subtitulo', {'planimetrico': 'LEVANTAMENTO PLANIMÉTRICO CADASTRAL GEORREFERENCIADO',
                                            'usucapiao': 'PARA FINS DE USUCAPIÃO',
                                            'retificacao': 'PARA FINS DE RETIFICAÇÃO DE ÁREA',
                                            'unificacao': 'IMÓVEL RESULTANTE DA UNIFICAÇÃO'}.get(fin, sub))
        if fin == 'usucapiao':
            c.setdefault('rotulo_proprietario', 'REQUERENTE')
        k_ = c.get('carimbo', {})
        if not c.get('local_linha') and k_.get('endereco') and k_.get('municipio'):
            c['local_linha'] = f"{k_['endereco']} – {k_['municipio']}".upper()
        lev = leitor.ler(self._arq(c['levantamento']))
        self.lev = lev
        self.rel['avisos'] += ['Leitura: ' + a for a in lev['avisos']]
        self.epsg = int(c.get('epsg') or lev['crs'].split(':')[1])
        self.PT = {}
        for p in lev['pontos']:
            self.PT.setdefault(p['n'], p)
        V = []
        for k, item in enumerate(c['perimetro']):
            E, N, Z = self.xyz(item)
            cf = c['confrontantes'][k] if k < len(c.get('confrontantes', [])) else {}
            nome = (cf.get('nome') or '').strip()
            doc = (cf.get('doc') or '').strip()
            mat, cns = (cf.get('matricula') or '').strip(), (cf.get('cns') or '').strip()
            partes = ([f'Mat. {mat}' + (f' – CNS {cns}' if cns else '')] if mat else []) + ([doc] if doc else [])
            nome_v = item if isinstance(item, str) and c.get('nomes_campo') else f'V{k + 1:02d}'
            V.append(dict(v=nome_v, campo=item if isinstance(item, str) else '', E=E, N=N, Z=Z,
                          conf=nome or (f'Matrícula {mat}' if mat else AP), conf_doc=' – '.join(partes)))
        self.per = calc.perimetro(V, self.epsg)
        for l, v, item in zip(self.per['lados'], V, c['perimetro']):
            cf = c['confrontantes'][V.index(v)] if V.index(v) < len(c.get('confrontantes', [])) else {}
            l.update(tipo='P', metodo='', limite='', nome_conf=(cf.get('nome') or ''), doc_conf=(cf.get('doc') or ''),
                     matricula=(cf.get('matricula') or ''), cns=(cf.get('cns') or ''), h=l.get('Z'))
        self.V = V
        self.LOT = self.per['poligono']
        self.rel['erros'] += self.per['erros']
        self.rel['conferencias'].append(
            f"Área (Gauss, plano UTM) {fa(self.per['area'])} m² | perímetro {fa(self.per['perimetro'])} m | "
            f"soma dos ângulos {self.per['soma_ang']:.6f}° = {(len(V) - 2) * 180}° | fechamento {self.per['fechamento']:.2e} m")
        via = c.get('via') or {}
        self.via = {k: [self.xyz(q)[:2] for q in via[k]] for k in ('alinhamento', 'meio_fio', 'meio_fio_oposto', 'alinhamento_oposto') if via.get(k)}
        self.eixo = linha_media(self.via['alinhamento'], self.via['alinhamento_oposto']) \
            if 'alinhamento' in self.via and 'alinhamento_oposto' in self.via else None
        self.curvas = []
        a = self.per['area']
        if c.get('area_titulo'):
            at = float(c['area_titulo'])
            self.rel['conferencias'].append(f'Área do título {fa(at)} m² – diferença {fa(a - at)} m² ({fa((a - at) / at * 100)} %).')
        if fin == 'usucapiao' and a > 250:
            self.rel['avisos'].append(f'Área de {fa(a)} m² acima de 250 m²: não cabe usucapião especial urbana (CF, art. 183) – '
                                      'confirmar a modalidade (extraordinária ou ordinária).')
        if fin == 'lote' and not self.via:
            self.rel['avisos'].append('Rua e passeio na testada não desenhados: informe a via (alinhamento predial e meio-fio, com as cotas da '
                                      'planta assinada) para a planta individual seguir o padrão.')
        if fin == 'retificacao' and not c.get('area_titulo'):
            self.rel['pendencias'].append('Área do título/matrícula para o quadro de comparação da retificação.')
        sem = [l['v'] for l in self.per['lados'] if not l['matricula'] and not l['doc_conf'] and not self._eh_publico(l['nome_conf'])]
        if sem and assin:
            self.rel['avisos'].append('Confrontante sem matrícula e sem CPF/CNPJ nos lados que saem de: ' + ', '.join(sem) +
                                      '. Se tiver matrícula, informe matrícula + CNS; se não tiver, nome + CPF ou razão social + CNPJ.')

    def _arq(self, nome):
        import os
        return os.path.join(self.base, nome)

    # ================================================================== desenho
    def _desenhar_via(self):
        """linhas da via recortadas na janela da planta (nada sai da moldura) e marcadas como linhas que texto não cruza"""
        from motor.planialt import _clip
        F = self.F
        for k, lay in (('alinhamento', 'ALINHAMENTO_PREDIAL'), ('alinhamento_oposto', 'ALINHAMENTO_PREDIAL'),
                       ('meio_fio', 'MEIO_FIO'), ('meio_fio_oposto', 'MEIO_FIO')):
            if k in self.via:
                for seg in _clip(F.mmv(self.via[k]), self.WIN):
                    F.pline(seg, lay)
                    F.hard.append(LineString(seg))
        if self.eixo:
            for seg in _clip(F.mmv(self.eixo), self.WIN):
                F.pline(seg, 'EIXO_VIA')
                F.hard.append(LineString(seg))

    def _txt_medida(self, l):
        return f"{fa(l['dist'])} m – Az {calc.dms(l['az'])}"

    # ---------------------------------------------------------------- tabela analítica (plano UTM – mesmas células da conferência)
    def _tabela(self, y0, y1, rh):
        F = self.F
        TB = (25.0, y0, self.RC0 - 5.0, y1)
        y = _quadro(F, *TB, 'TABELA ANALÍTICA – PERÍMETRO DO IMÓVEL')
        cols = [('Vértice', 12), ('Latitude', 25), ('Longitude', 25), ('Coord. N (Y)', 20), ('Coord. E (X)', 18), ('Altitude', 12),
                ('Para', 10), ('Azimute', 16), ('Rumo', 20), ('Distância', 15), ('Âng. int.', 16), ('Fator K', 16)]
        cols.append(('Confrontante', TB[2] - TB[0] - sum(w for _, w in cols)))
        hs = 1.45
        th = 5.2
        x = TB[0]
        for name, w in cols:
            F.rect(x, y - th, x + w, y)
            F.text(x + w / 2, y - th / 2, name, hs, al='MC', bold=True)
            x += w
        yy = y - th
        for l in self.per['lados']:
            z = '–' if l['Z'] is None else fa(l['Z'])
            conf = l['conf'] + (f" – {l['conf_doc']}" if l.get('conf_doc') else '')
            vals = [l['v'], calc.gms4(l['lat'], 'N', 'S'), calc.gms4(l['lon'], 'L', 'O'), fa(l['N']), fa(l['E']), z, l['to'],
                    calc.dms(l['az']), calc.rumo(l['az']), fa(l['dist']) + ' m', calc.dms(l['ang']), f"{l['k']:.8f}".replace('.', ','), conf]
            x = TB[0]
            for (name, w), s in zip(cols, vals):
                F.rect(x, yy - rh, x + w, yy)
                if name == 'Confrontante':                 # nome inteiro: quebra em duas linhas (letra menor) em vez de cortar
                    lay_, cor_ = ('PRANCHA_PENDENCIAS', RED) if AP in s else ('PRANCHA_TEXTO', None)
                    if tw(s, hs) <= w - 2:
                        F.text(x + 1.2, yy - rh / 2, s, hs, lay_, rgb=cor_)
                    else:
                        h2 = 1.2
                        ls_ = _quebra(s, h2, w - 2)
                        if len(ls_) > 2:
                            ls_ = [ls_[0], _cabe(' '.join(ls_[1:]), h2, w - 2)]
                        for k_, t_ in enumerate(ls_):
                            F.text(x + 1.2, yy - rh / 2 + (0.8 - 1.6 * k_) * (len(ls_) > 1), t_, h2, lay_, rgb=cor_)
                else:
                    F.text(x + w / 2, yy - rh / 2, s, hs, al='MC')
                    if tw(s, hs) > w - 0.8:
                        self.rel['erros'].append(f'Tabela: "{s}" não cabe na coluna {name}.')
                x += w
            yy -= rh
        c = self.cfg
        F.text(TB[0] + 2.5, yy - 3.4, f"Sentido horário a partir de {self.per['lados'][0]['v']}. SIRGAS 2000 / UTM {val(c, 'fuso')} (MC {val(c, 'mc')}). "
               f"Coordenadas, azimutes, distâncias e área no plano UTM.", 1.35)
        F.text(TB[2] - 2.5, yy - 3.4, f"Área: {fa(self.per['area'])} m²     Perímetro: {fa(self.per['perimetro'])} m", 2.2, al='MR', bold=True)

    # ---------------------------------------------------------------- notas, convenções, quadros, carimbo
    def notas_auto(self):
        c = self.cfg
        lv = c.get('levantamento_info', {})
        n = [f"Sistema de referência SIRGAS 2000 – Projeção UTM – Fuso {val(c, 'fuso')} (MC {val(c, 'mc')}). Coordenadas, azimutes, "
             f"distâncias e área no plano UTM.",
             f"Levantamento por {val(lv, 'metodo')} em {val(lv, 'data')}; {val(lv, 'base')}" + (f"; {lv['precisao']}" if lv.get('precisao') else '') + '.']
        fin = c.get('finalidade')
        if fin == 'retificacao':
            n.append('Os confrontantes assinam a planta e o memorial em anuência (Lei 6.015/73, art. 213, II); na falta de assinatura, '
                     'serão notificados pelo Oficial do Registro de Imóveis (art. 213, §§ 2º e 3º).')
        if fin == 'usucapiao':
            n.append('Planta assinada pelo responsável técnico, pelo(a) requerente e pelos confinantes (Lei 6.015/73, art. 216-A, II).')
        n += c.get('notas_extra', [])
        nm = re.sub(r'^\s*(conforme|de acordo com)\s+', '', c.get('normas', 'ABNT NBR 13.133 e NBR 17.047.'), flags=re.I)
        n.append('Peça técnica conforme ' + nm)
        return n

    def _convencoes_rural(self, VB):
        F = self.F
        y = _quadro(F, *VB, 'CONVENÇÕES') - 4.0
        it = [('lin', 'Perímetro do imóvel'), ('P', 'Vértice do perímetro'), ('area', 'Área do imóvel'), ('grid', f'Quadrícula UTM ({self.gstep} m)')]
        if self.via:
            it += [('alin', 'Alinhamento predial'), ('mf', 'Meio-fio')]
        if self.eixo:
            it.append(('eixo', 'Eixo da via'))
        dy = min(4.2, (y - VB[1] - 2) / max(len(it) - 1, 1))
        for k, (kind, txt) in enumerate(it):
            bx, by = VB[0] + 4, y - k * dy
            if kind == 'lin':
                F.line((bx, by), (bx + 10, by), 'PERIMETRO')
            elif kind == 'P':
                F.circle((bx + 5, by), 0.7, 'VERTICES', fill=(255, 255, 255))
            elif kind == 'area':
                F.hatch([[(bx, by - 1.3), (bx + 10, by - 1.3), (bx + 10, by + 1.3), (bx, by + 1.3)]], 'PERIMETRO_FUNDO', (253, 236, 236))
                F.rect(bx, by - 1.3, bx + 10, by + 1.3, 'PERIMETRO')
            elif kind == 'grid':
                F.line((bx, by), (bx + 10, by), 'GRADE_UTM')
                F.line((bx + 5, by - 1.5), (bx + 5, by + 1.5), 'GRADE_UTM')
            elif kind == 'alin':
                F.line((bx, by), (bx + 10, by), 'ALINHAMENTO_PREDIAL')
            elif kind == 'mf':
                F.line((bx, by), (bx + 10, by), 'MEIO_FIO')
            elif kind == 'eixo':
                F.line((bx, by), (bx + 10, by), 'EIXO_VIA')
            F.text(bx + 13, by, _cabe(txt, 1.45, VB[2] - bx - 15), 1.45)

    def _quadro_areas(self, QB):
        F, c = self.F, self.cfg
        y = _quadro(F, *QB, 'QUADRO DE ÁREAS') - 3.6
        a = self.per['area']
        linhas = [('Área levantada', f'{fa(a)} m²', True), ('Perímetro', f"{fa(self.per['perimetro'])} m", False)]
        if c.get('area_titulo'):
            at = float(c['area_titulo'])
            linhas += [('Área do título / matrícula', f'{fa(at)} m²', False), ('Diferença', f'{fa(a - at)} m² ({fa((a - at) / at * 100)} %)', False)]
        for lab, v, b in linhas:
            F.text(QB[0] + 3, y, lab, 1.55, bold=b)
            F.text(QB[2] - 3, y, v, 1.6, al='MR', bold=b)
            y -= 4.4

    def _linhas_carimbo(self, k_, a, folha):
        return [('MUNICÍPIO:', val(k_, 'municipio'), 'INSCR. IMOB.:', k_.get('inscricao') or '–'),
                ('MATRÍCULA:', (k_.get('matricula') or 'Sem registro') if k_.get('sem_registro') else val(k_, 'matricula'),
                 'CNS:', k_.get('cns') or '–'),
                ('ÁREA:', f'{fa(a)} m²', 'PERÍMETRO:', f"{fa(self.per['perimetro'])} m"),
                ('ART/TRT nº:', val(k_, 'art'), 'ESCALA:', f'1:{self.esc}'),
                ('DATA:', val(k_, 'data'), 'LEVANTAM.:', val(k_, 'data_levantamento')),
                ('FOLHA:', folha, 'SISTEMA:', 'SIRGAS 2000 / UTM')]
