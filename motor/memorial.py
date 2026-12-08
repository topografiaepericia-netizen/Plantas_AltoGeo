"""Memorial descritivo (PDF + Word) – Gerador de Plantas ALTO GEO.

Regra de ouro: o memorial usa SEMPRE os números da prancha correspondente. Aqui nada é recalculado:
os valores vêm do mesmo objeto Prancha (pr.per, pr.cfg) e passam pelas mesmas funções de formatação
da tabela analítica (calc.fa, calc.dms, calc.rumo, calc.gms4). Dado faltante sai como [A PREENCHER] em vermelho.

Um único roteiro de blocos (títulos, parágrafos, tabelas, assinaturas) alimenta o Word e o PDF,
então os dois arquivos têm exatamente o mesmo texto.
"""
import io
import json
import os

from . import calc
from .calc import fa

AP = '[A PREENCHER]'
AZUL = (0x3E, 0x5A, 0x75)
CLARO = (0xE8, 0xED, 0xF2)
CINZA_LOGO = (0xF0, 0xF0, 0xF0)
EMPRESA_RODAPE = ('ALTO GEO – CRISTIANO CAVALHEIRO ASSESSORIA TOPOGRAFIA E PERÍCIA RURAL LTDA  •  CNPJ 51.081.090/0001-23',
                  'Rua 222, nº 357, Meia Praia, Itapema/SC  •  (47) 98898-8745 / (51) 99920-7592  •  topografiaepericia@gmail.com')
RT_ALTO = ('CRISTIANO TEIXEIRA CAVALHEIRO', 'Engenheiro Agrimensor – Responsável Técnico', 'CREA/RS 172826 • CRT/RS 02260316085')


def _v(d, k):
    x = (d or {}).get(k)
    return x if x not in (None, '') else AP


# ================================================================== roteiro (blocos)
def roteiro(pr):
    """monta os blocos do memorial a partir da prancha já gerada"""
    c = pr.cfg
    if c.get('rural_incra'):
        return roteiro_rural(pr)
    k = c.get('carimbo', {})
    lv = c.get('levantamento_info', {})
    per = pr.per
    L = per['lados']
    area, perim = per['area'], per['perimetro']
    rt = c.get('responsavel')
    finalidade = c.get('finalidade_memorial') or AP          # informada pelo profissional (ex.: "Para projeto arquitetônico")

    B = []
    B.append(('cab', 'MEMORIAL DESCRITIVO', c.get('memorial_subtitulo', 'LEVANTAMENTO PLANIALTIMÉTRICO GEORREFERENCIADO')))

    # 1. identificação
    prop = _v(k, 'proprietario') + (f" – {k['proprietario_doc']}" if k.get('proprietario_doc') else '')
    mat = (k.get('matricula') or 'Imóvel sem registro') if k.get('sem_registro') else _v(k, 'matricula')
    B.append(('h', '1. IDENTIFICAÇÃO'))
    extra = [('Área do título / matrícula', f"{fa(float(c['area_titulo']))} m²")] if c.get('area_titulo') else []
    if c.get('finalidade') == 'unificacao' and c.get('partes'):
        extra.append(('Origem', 'Unificação de ' + ', '.join(p['nome'] for p in c['partes'])))
    if c.get('area_origem'):
        extra.append(('Área total da matrícula de origem', f"{fa(float(c['area_origem']))} m²"))
    B.append(('ficha', [
        ('Finalidade', finalidade),
        ('Requerente' if c.get('rotulo_proprietario') == 'REQUERENTE' else 'Proprietário(a)', prop),
        ('Endereço', _v(k, 'endereco')),
        ('Município / UF', _v(k, 'municipio')),
        ('Matrícula / Registro de Imóveis', mat),
        ('CNS do cartório', k.get('cns') or ('–' if k.get('sem_registro') else _v(k, 'cns'))),
        ('Inscrição imobiliária', _v(k, 'inscricao')),
        ('Área levantada', f'{fa(area)} m²' + (f' ({fa(area / 10000)} ha)' if c.get('rural') else '')),
        ('Perímetro levantado', f'{fa(perim)} m'),
    ] + extra))

    # 2. referências técnicas
    B.append(('h', '2. REFERÊNCIAS TÉCNICAS'))
    txt = (f"O levantamento foi executado por {_v(lv, 'metodo')}, em {_v(lv, 'data')}, a partir de {_v(lv, 'base')}, "
           f"com {_v(lv, 'precisao')}. As coordenadas estão referenciadas ao Sistema Geodésico Brasileiro, Datum SIRGAS 2000, "
           f"e representadas no sistema de Projeção Universal Transversa de Mercator (UTM), Fuso {_v(c, 'fuso')}, "
           f"Meridiano Central {_v(c, 'mc')}. Os azimutes, distâncias, área e perímetro foram calculados no plano de projeção UTM "
           f"e são os mesmos da planta que acompanha este memorial.")
    if getattr(pr, 'RNp', None):
        o = pr.RNp[0]
        txt += f" As altitudes são ortométricas, em metros, referidas ao {_v(lv, 'datum_vertical')}; RN no ponto {o['n']} (alt. {fa(o['Z'])} m)."
    txt += f" Normas atendidas: {c.get('normas', 'ABNT NBR 13.133 e ABNT NBR 17.047.')}"
    B.append(('p', txt))

    # 3. situação atual (só fatos que já estão na prancha)
    B.append(('h', '3. SITUAÇÃO ATUAL'))
    s = f"Imóvel situado em {_v(k, 'endereco')}, Município de {_v(k, 'municipio')}, objeto da matrícula {mat}"
    if k.get('cns'):
        s += f" (CNS {k['cns']})"
    s += f", cadastrado na Prefeitura sob a inscrição imobiliária {_v(k, 'inscricao')}."
    B.append(('p', s))
    if getattr(pr, 'larguras', None):
        Lg = pr.larguras
        s = (f"Na testada, a via apresenta passeio de {fa(Lg['passeio'])} m, pista de {fa(Lg['pista'])} m e passeio oposto de "
             f"{fa(Lg['passeio_oposto'])} m, com caixa de {fa(Lg['caixa'])} m, medidas perpendicularmente à testada; "
             f"o eixo da via está na linha média entre os alinhamentos prediais.")
        rc = c.get('recuo')
        if rc and getattr(pr, 'RV_AREA', None) is not None:
            s += (f" Conforme {_v(rc, 'fonte')}, o recuo viário é de {fa(rc['dist_eixo'])} m do eixo" +
                  (f" e o afastamento da edificação de {fa(rc['afastamento'])} m do eixo" if rc.get('afastamento') else '') +
                  f"; a área do terreno atingida pelo recuo viário é de {fa(pr.RV_AREA)} m².")
        B.append(('p', s))
    if getattr(pr, 'D_ESQ', None):
        B.append(('p', f"O vértice {L[0]['v']} dista {fa(pr.D_ESQ)} m da esquina, medidos pelo alinhamento predial até o meio-fio da "
                       f"{(c.get('esquina') or {}).get('rua', 'via transversal')}."))

    # 4. descrição do perímetro
    B.append(('h', '4. DESCRIÇÃO DO PERÍMETRO'))
    B.append(('resumo', [('Área levantada', f'{fa(area)} m²'), ('Perímetro', f'{fa(perim)} m'), ('Vértices', str(len(L)))]))
    B.append(('h2', 'Confrontações'))
    for i, l in enumerate(L):
        pc = calc.cardeal(l['normal_az']).capitalize()
        conf = l['conf'] + (f" – {l['conf_doc']}" if l.get('conf_doc') else '')
        B.append(('item', [(f"{pc}{' (frente)' if i == 0 else ''}", True),
                           (f": {fa(l['dist'])} m, confrontando com {conf} (vértices {l['v']} a {l['to']});", False)]))
    B.append(('h2', 'Descrição'))
    v0 = L[0]
    runs = [('Inicia-se a descrição deste perímetro no vértice ', False), (v0['v'], True),
            (f", de coordenadas N {fa(v0['N'])} m e E {fa(v0['E'])} m (latitude {calc.gms4(v0['lat'], 'N', 'S')} e longitude "
             f"{calc.gms4(v0['lon'], 'L', 'O')}); ", False)]
    for i, l in enumerate(L):
        conf = l['conf'] + (f" – {l['conf_doc']}" if l.get('conf_doc') else '')
        runs.append((f"deste, segue confrontando com {conf}, com azimute de {calc.dms(l['az'])} (rumo {calc.rumo(l['az'])}) e distância de "
                     f"{fa(l['dist'])} m, até o vértice ", False))
        runs.append((l['to'], True))
        if i == len(L) - 1:
            runs.append((f", ponto inicial da descrição deste perímetro, perfazendo a área de {fa(area)} m² e o perímetro de {fa(perim)} m.", False))
        else:
            nx = L[i + 1]
            runs.append((f", de coordenadas N {fa(nx['N'])} m e E {fa(nx['E'])} m; ", False))
    B.append(('pr', runs))

    B.append(('h2', 'Tabela de coordenadas'))
    cab = ['Vértice', 'Coord. N (m)', 'Coord. E (m)', 'Latitude', 'Longitude', 'Altitude', 'Para', 'Azimute', 'Dist. (m)']
    lin = [[l['v'], fa(l['N']), fa(l['E']), calc.gms4(l['lat'], 'N', 'S'), calc.gms4(l['lon'], 'L', 'O'),
            '–' if l['Z'] is None else fa(l['Z']), l['to'], calc.dms(l['az']), fa(l['dist'])] for l in L]
    B.append(('tabela', cab, lin, [8, 12.5, 11.5, 15.5, 15.5, 8.5, 6.5, 11.5, 10.5]))
    B.append(('nota', f"Sentido horário a partir do vértice {v0['v']}. SIRGAS 2000 / UTM Fuso {_v(c, 'fuso')} (MC {_v(c, 'mc')}). "
                      f"Coordenadas, azimutes, distâncias e área no plano UTM."))

    # 5. encerramento
    B.append(('h', '5. ENCERRAMENTO'))
    B.append(('p', 'Declaro, para os devidos fins, que as informações constantes deste memorial descritivo correspondem ao levantamento '
                   'topográfico realizado in loco e à planta que o acompanha, sob minha responsabilidade técnica.'))
    mun = (k.get('municipio') or AP)
    B.append(('local', f"{mun}, {_v(k, 'data').lower() if k.get('data') else AP}."))
    if rt:
        linhas_rt = [_v(rt, 'nome'), f"{_v(rt, 'titulo')} – Responsável Técnico", _v(rt, 'registro') +
                     (f" • ART/TRT nº {k['art']}" if k.get('art') else f' • ART/TRT nº {AP}')]
    else:
        linhas_rt = [RT_ALTO[0], RT_ALTO[1], RT_ALTO[2] + (f" • ART/TRT nº {k['art']}" if k.get('art') else f' • ART/TRT nº {AP}')]
    B.append(('assin', linhas_rt))
    rot = 'Requerente' if c.get('rotulo_proprietario') == 'REQUERENTE' else 'Proprietário(a)'
    B.append(('assin', [_v(k, 'proprietario'), rot + (f" – {k['proprietario_doc']}" if k.get('proprietario_doc') else '')]))
    B += _assin_confrontantes(c, pr.per['lados'])
    return B


def _assin_confrontantes(c, L):
    """campos de assinatura dos confrontantes particulares (anuência / confinantes), um por pessoa"""
    if not c.get('assinaturas_confrontantes'):
        return []
    from .rural import PranchaRural
    out, vistos = [], []
    for l in L:
        item = (l['conf'], l.get('conf_doc', ''))
        if item in vistos or (PranchaRural._eh_publico(l.get('nome_conf') or l['conf']) and not l.get('doc_conf')):
            continue
        vistos.append(item)
        out.append(('assin', [item[0], 'Confrontante' + (f' – {item[1]}' if item[1] else '')]))
    return out


def _conf_txt(l):
    return l['conf'] + (f" – {l['conf_doc']}" if l.get('conf_doc') else '')


def _geo_txt(l):
    return (f"Longitude: {calc.gms4(l['lon'], 'L', 'O')}, Latitude: {calc.gms4(l['lat'], 'N', 'S')} e "
            f"Altitude: {fa(l['h'])} m")


def roteiro_rural(pr):
    """memorial de imóvel rural pelas regras do INCRA (MTGIR 2ª ed.): coordenadas geodésicas SIRGAS 2000,
    azimutes geodésicos (Puissant), distâncias horizontais e área no SGL – os mesmos números da planta"""
    c = pr.cfg
    k = c.get('carimbo', {})
    lv = c.get('levantamento_info', {})
    per = pr.per
    L = per['lados']
    area, perim = per['area'], per['perimetro']
    rt = c.get('responsavel')
    finalidade = c.get('finalidade_memorial') or AP
    B = [('cab', 'MEMORIAL DESCRITIVO', c.get('memorial_subtitulo', 'IMÓVEL RURAL – GEORREFERENCIAMENTO (SIRGAS 2000)'))]
    prop = _v(k, 'proprietario') + (f" – {k['proprietario_doc']}" if k.get('proprietario_doc') else '')
    mat = (k.get('matricula') or 'Imóvel sem registro') if k.get('sem_registro') else _v(k, 'matricula')
    B.append(('h', '1. IDENTIFICAÇÃO'))
    ficha = [('Finalidade', finalidade), ('Proprietário(a) / detentor(a)', prop), ('Endereço / localização', _v(k, 'endereco')), ('Município / UF', _v(k, 'municipio')), ('Matrícula / Registro de Imóveis', mat)]
    if k.get('denominacao'):
        ficha.insert(2, ('Denominação do imóvel', k['denominacao']))
    if k.get('cns'):
        ficha.append(('CNS do cartório', k['cns']))
    if k.get('ccir'):
        ficha.append(('Código do imóvel (SNCR/CCIR)', k['ccir']))
    ficha += [('Área (SGL)', f'{fa(area)} m² ({fa(area / 10000)} ha)'), ('Perímetro', f'{fa(perim)} m')]
    if c.get('area_titulo'):
        ficha.append(('Área do título / matrícula', f"{fa(float(c['area_titulo']))} m²"))
    B.append(('ficha', ficha))
    B.append(('h', '2. REFERÊNCIAS TÉCNICAS'))
    B.append(('p', f"O levantamento foi executado por {_v(lv, 'metodo')}, em {_v(lv, 'data')}, a partir de {_v(lv, 'base')}, com "
                   f"{_v(lv, 'precisao')}. Todas as coordenadas aqui descritas estão georreferenciadas ao Sistema Geodésico Brasileiro e "
                   f"encontram-se representadas no Sistema de Referência SIRGAS 2000, com altitudes elipsoidais. Os azimutes são geodésicos, "
                   f"calculados pelo problema inverso de Puissant; as distâncias horizontais, a área (fórmula de Gauss no Sistema Geodésico "
                   f"Local) e o perímetro foram calculados conforme o Manual Técnico para Georreferenciamento de Imóveis Rurais – 2ª edição "
                   f"(INCRA, Portaria nº 2.502/2022), item 3.8, e são os mesmos da planta que acompanha este memorial. Os tipos de vértice, "
                   f"métodos de posicionamento e tipos de limite seguem o mesmo Manual. "
                   f"Normas: {c.get('normas', 'MTGIR 2ª ed. e Manual de Limites e Confrontações (INCRA); ABNT NBR 13.133 e NBR 17.047.')}"))
    if c.get('certificacao'):
        B.append(('p', 'Peça complementar: a planta e o memorial descritivo oficiais são os gerados pelo SIGEF após a certificação do imóvel.'))
    B.append(('h', '3. DESCRIÇÃO DO PERÍMETRO'))
    B.append(('resumo', [('Área (SGL)', f'{fa(area)} m² ({fa(area / 10000)} ha)'), ('Perímetro', f'{fa(perim)} m'), ('Vértices', str(len(L)))]))
    v0 = L[0]
    runs = [('Inicia-se a descrição deste perímetro no vértice ', False), (v0['v'], True), (f", de coordenadas {_geo_txt(v0)}; ", False)]
    for i, l in enumerate(L):
        runs.append((f"deste, segue confrontando com {_conf_txt(l)}, com azimute de {calc.dms(l['az'])} e distância de {fa(l['dist'])} m, "
                     f"até o vértice ", False))
        runs.append((l['to'], True))
        if i == len(L) - 1:
            runs.append((f", ponto inicial da descrição deste perímetro, perfazendo a área de {fa(area)} m² ({fa(area / 10000)} ha) "
                         f"e o perímetro de {fa(perim)} m.", False))
        else:
            runs.append((f", de coordenadas {_geo_txt(L[i + 1])}; ", False))
    B.append(('pr', runs))
    B.append(('h2', 'Tabela de coordenadas'))
    cab = ['Vértice', 'Longitude', 'Latitude', 'Alt. h (m)', 'N (UTM)', 'E (UTM)', 'Para', 'Azimute', 'Dist. (m)']
    lin = [[l['v'], calc.gms4(l['lon'], 'L', 'O'), calc.gms4(l['lat'], 'N', 'S'), fa(l['h']), fa(l['N']), fa(l['E']), l['to'],
            calc.dms(l['az']), fa(l['dist'])] for l in L]
    B.append(('tabela', cab, lin, [13, 15.5, 15.5, 8, 11, 10, 13, 9, 8]))
    B.append(('nota', f"Sentido horário a partir do vértice mais ao norte ({v0['v']}). Coordenadas UTM (fuso {_v(c, 'fuso')}) apenas "
                      f"para referência; os valores oficiais são os geodésicos."))
    B.append(('h', '4. ENCERRAMENTO'))
    B.append(('p', 'Declaro, para os devidos fins, que as informações constantes deste memorial descritivo correspondem ao levantamento '
                   'realizado in loco e à planta que o acompanha, sob minha responsabilidade técnica.'))
    B.append(('local', f"{k.get('municipio') or AP}, {_v(k, 'data').lower() if k.get('data') else AP}."))
    if rt:
        linhas_rt = [_v(rt, 'nome'), f"{_v(rt, 'titulo')} – Responsável Técnico", _v(rt, 'registro') +
                     (f" • ART/TRT nº {k['art']}" if k.get('art') else f' • ART/TRT nº {AP}')]
        if c.get('credenciado'):
            linhas_rt.append(f"Credenciado INCRA: {c['credenciado']}")
    else:
        linhas_rt = [RT_ALTO[0], RT_ALTO[1], RT_ALTO[2] + (f" • ART/TRT nº {k['art']}" if k.get('art') else f' • ART/TRT nº {AP}')]
    B.append(('assin', linhas_rt))
    B.append(('assin', [_v(k, 'proprietario'), 'Proprietário(a)' + (f" – {k['proprietario_doc']}" if k.get('proprietario_doc') else '')]))
    c.setdefault('assinaturas_confrontantes', True)
    B += _assin_confrontantes(c, L)
    return B


def rodape(pr):
    rt = pr.cfg.get('responsavel')
    if rt:
        l1 = ' • '.join(x for x in (rt.get('empresa'), rt.get('nome'), rt.get('registro')) if x)
        l2 = ' • '.join(x for x in (rt.get('endereco'), rt.get('telefone'), rt.get('email'), rt.get('contato')) if x)
        return (l1, l2), False
    return EMPRESA_RODAPE, True


# ================================================================== logo (PNG a partir do vetor da prancha)
def logo_png(altura_px=160):
    from PIL import Image, ImageChops, ImageDraw
    L = json.load(open(os.path.join(os.path.dirname(__file__), 'logo_alto_geo.json')))
    s = altura_px / L['H']
    W, H = int(L['W'] * s) + 2, altura_px + 2
    img = Image.new('RGB', (W, H), CINZA_LOGO)
    for nome, rgb in (('ALTO', (46, 46, 46)), ('GEO', (128, 128, 128))):
        m = Image.new('1', (W, H), 0)
        for p in L['parts'][nome]:                       # par-ímpar: cada anel inverte (furos das letras)
            r = Image.new('1', (W, H), 0)
            ImageDraw.Draw(r).polygon([(px * s + 1, H - 1 - py * s) for px, py in p['pts']], fill=1)
            m = ImageChops.logical_xor(m, r)
        img.paste(Image.new('RGB', (W, H), rgb), mask=m)
    b = io.BytesIO()
    img.save(b, 'PNG')
    return b.getvalue(), W / H


# ================================================================== Word
def gerar_docx(pr, caminho, B=None, titulo_doc='Memorial Descritivo'):
    from docx import Document
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Cm, Pt, RGBColor

    B = roteiro(pr) if B is None else B
    rod, com_logo = rodape(pr)
    doc = Document()
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Cm(21), Cm(29.7)
    for m in ('left_margin', 'right_margin', 'top_margin', 'bottom_margin'):
        setattr(sec, m, Cm(2))
    st = doc.styles['Normal']
    st.font.name, st.font.size = 'Arial', Pt(10)
    st.element.rPr.rFonts.set(qn('w:eastAsia'), 'Arial')
    AZ = RGBColor(*AZUL)

    def fundo(cel, rgb):
        tc = cel._tc.get_or_add_tcPr()
        sh = OxmlElement('w:shd')
        sh.set(qn('w:val'), 'clear'); sh.set(qn('w:color'), 'auto'); sh.set(qn('w:fill'), '%02X%02X%02X' % rgb)
        tc.append(sh)

    def run(par, t, bold=False, size=10, cor=None, italic=False):
        partes = t.split(AP)
        for i, pt in enumerate(partes):
            if pt:
                r = par.add_run(pt); r.bold, r.italic, r.font.size = bold, italic, Pt(size)
                if cor:
                    r.font.color.rgb = cor
            if i < len(partes) - 1:
                r = par.add_run(AP); r.bold, r.font.size = True, Pt(size); r.font.color.rgb = RGBColor(0xD0, 0, 0)

    def larguras(tb, ws):
        tb.autofit = False
        for i, w in enumerate(ws):
            tb.columns[i].width = w
            for cel in tb.columns[i].cells:
                cel.width = w

    def par(align=WD_ALIGN_PARAGRAPH.JUSTIFY, antes=0, depois=6):
        p = doc.add_paragraph(); p.alignment = align
        p.paragraph_format.space_before, p.paragraph_format.space_after = Pt(antes), Pt(depois)
        return p

    for b in B:
        t = b[0]
        if t == 'cab':
            tb = doc.add_table(rows=1, cols=2); tb.alignment = WD_TABLE_ALIGNMENT.CENTER
            c0, c1 = tb.rows[0].cells
            c0.width, c1.width = Cm(6.0), Cm(11.0)
            if com_logo:
                fundo(c0, CINZA_LOGO)
                png, _ = logo_png()
                c0.paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.CENTER
                c0.paragraphs[0].add_run().add_picture(io.BytesIO(png), width=Cm(5.0))
                r = c0.add_paragraph(); r.alignment = WD_ALIGN_PARAGRAPH.CENTER
                run(r, 'SUA CONFIANÇA EM CADA MEDIDA', size=7, cor=RGBColor(107, 107, 107))
            elif pr.cfg.get('_logo_rt'):
                c0.paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.CENTER
                c0.paragraphs[0].add_run().add_picture(pr.cfg['_logo_rt'], width=Cm(4.6))
            else:
                c0.paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.CENTER
                run(c0.paragraphs[0], (pr.cfg['responsavel'].get('empresa') or pr.cfg['responsavel'].get('nome') or ''), bold=True, size=11, cor=AZ)
            larguras(tb, [Cm(6.0), Cm(11.0)])
            fundo(c1, AZUL)
            p1 = c1.paragraphs[0]; p1.alignment = WD_ALIGN_PARAGRAPH.CENTER
            run(p1, b[1], bold=True, size=16, cor=RGBColor(255, 255, 255))
            p2 = c1.add_paragraph(); p2.alignment = WD_ALIGN_PARAGRAPH.CENTER
            run(p2, b[2], bold=True, size=8.5, cor=RGBColor(255, 255, 255))
        elif t == 'h':
            p = par(WD_ALIGN_PARAGRAPH.LEFT, 14, 6); run(p, b[1], bold=True, size=12, cor=AZ)
            p.paragraph_format.keep_with_next = True
        elif t == 'h2':
            p = par(WD_ALIGN_PARAGRAPH.LEFT, 8, 4); run(p, b[1], bold=True, size=10.5, cor=AZ)
            p.paragraph_format.keep_with_next = True
        elif t == 'p':
            run(par(), b[1])
        elif t == 'pr':
            p = par()
            for s, bo in b[1]:
                run(p, s, bold=bo)
        elif t == 'item':
            p = par(depois=3); p.paragraph_format.left_indent = Cm(0.7)
            for s, bo in b[1]:
                run(p, s, bold=bo)
        elif t == 'ficha':
            tb = doc.add_table(rows=0, cols=2); tb.style = 'Table Grid'
            for a, v in b[1]:
                c0, c1 = tb.add_row().cells
                c0.width, c1.width = Cm(5.2), Cm(11.8)
                fundo(c0, CLARO); run(c0.paragraphs[0], a, bold=True, size=9.5); run(c1.paragraphs[0], v, size=9.5)
            larguras(tb, [Cm(5.2), Cm(11.8)])
        elif t == 'resumo':
            tb = doc.add_table(rows=1, cols=len(b[1])); tb.style = 'Table Grid'
            for cel, (a, v) in zip(tb.rows[0].cells, b[1]):
                fundo(cel, CLARO)
                cel.paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.CENTER; run(cel.paragraphs[0], a, size=8.5)
                q = cel.add_paragraph(); q.alignment = WD_ALIGN_PARAGRAPH.CENTER; run(q, v, bold=True, size=11, cor=AZ)
        elif t == 'tabela':
            _, cab, lin, wpct = b
            tb = doc.add_table(rows=1, cols=len(cab)); tb.style = 'Table Grid'
            larg = [Cm(17 * w / 100) for w in wpct]
            for cel, s, w in zip(tb.rows[0].cells, cab, larg):
                cel.width = w; fundo(cel, AZUL); cel.paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.CENTER
                run(cel.paragraphs[0], s, bold=True, size=7, cor=RGBColor(255, 255, 255))
            for row in lin:
                cs = tb.add_row().cells
                for cel, s, w in zip(cs, row, larg):
                    cel.width = w; cel.paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.CENTER; run(cel.paragraphs[0], s, size=7)
            larguras(tb, larg)
        elif t == 'nota':
            run(par(antes=4), b[1], size=8, italic=True)
        elif t == 'img':
            p = par(WD_ALIGN_PARAGRAPH.CENTER, 4, 6); p.add_run().add_picture(b[1], width=Cm(min(b[2], 17)))
        elif t == 'quebra':
            doc.add_page_break()
        elif t == 'local':
            run(par(WD_ALIGN_PARAGRAPH.RIGHT, 10, 40), b[1])
        elif t == 'assin':
            p = par(WD_ALIGN_PARAGRAPH.CENTER, 0, 0); run(p, '_' * 52)
            for i, s in enumerate(b[1]):
                q = par(WD_ALIGN_PARAGRAPH.CENTER, 0, 0); run(q, s, bold=(i == 0), size=9)
            par(depois=46)
    # rodapé + paginação
    ft = sec.footer
    for i, s in enumerate(rod):
        p = ft.paragraphs[0] if i == 0 else ft.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        run(p, s, bold=(i == 0), size=7, cor=AZ if i == 0 else RGBColor(0x5A, 0x6B, 0x7B))
    p = ft.add_paragraph(); p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    run(p, 'Página ', size=7)
    for cod in ('PAGE', None, 'NUMPAGES'):
        if cod is None:
            run(p, ' de ', size=7); continue
        r = p.add_run(); r.font.size = Pt(7)
        for tipo, txt in (('begin', None), (None, cod), ('end', None)):
            if tipo:
                e = OxmlElement('w:fldChar'); e.set(qn('w:fldCharType'), tipo)
            else:
                e = OxmlElement('w:instrText'); e.set(qn('xml:space'), 'preserve'); e.text = txt
            r._r.append(e)
    doc.core_properties.title = titulo_doc
    doc.core_properties.author = 'ALTO GEO – Gerador de Plantas'
    doc.save(caminho)
    return caminho


# ================================================================== PDF
def gerar_pdf(pr, caminho, B=None, titulo_doc='Memorial Descritivo'):
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY, TA_LEFT, TA_RIGHT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import cm
    from reportlab.lib.utils import ImageReader
    from reportlab.platypus import (Image, KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle)
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    fn, fb = 'Helvetica', 'Helvetica-Bold'
    for nome, arq in (('LibSans', 'LiberationSans-Regular.ttf'), ('LibSansB', 'LiberationSans-Bold.ttf')):
        for d in ('/usr/share/fonts/truetype/liberation', '/usr/share/fonts/truetype/liberation2'):
            if os.path.exists(os.path.join(d, arq)):
                try:
                    pdfmetrics.registerFont(TTFont(nome, os.path.join(d, arq)))
                    fn, fb = ('LibSans', fb) if nome == 'LibSans' else (fn, 'LibSansB')
                except Exception:                    # noqa: BLE001
                    pass
                break
    if fn == 'LibSans' and fb == 'LibSansB':
        from reportlab.lib.fonts import addMapping
        addMapping('LibSans', 0, 0, 'LibSans'); addMapping('LibSans', 1, 0, 'LibSansB')

    AZ = colors.Color(*(x / 255 for x in AZUL))
    CL = colors.Color(*(x / 255 for x in CLARO))
    S = lambda sz=9.5, al=TA_JUSTIFY, cor=colors.black, ld=None: ParagraphStyle('s', fontName=fn, fontSize=sz, leading=ld or sz * 1.35,
                                                                                alignment=al, textColor=cor)

    def esc(t):
        t = t.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
        return t.replace(AP, f'<font color="#D00000"><b>{AP}</b></font>')

    B = roteiro(pr) if B is None else B
    rod, com_logo = rodape(pr)
    W = A4[0] - 4 * cm
    els = []
    for b in B:
        t = b[0]
        if t == 'cab':
            if com_logo:
                png, asp = logo_png(240)
                esq = [Image(io.BytesIO(png), width=4.6 * cm, height=4.6 * cm / asp), Spacer(1, 4),
                       Paragraph('SUA CONFIANÇA EM CADA MEDIDA', S(6.5, TA_CENTER, colors.Color(.42, .42, .42)))]
            elif pr.cfg.get('_logo_rt'):
                from PIL import Image as _PI
                with _PI.open(pr.cfg['_logo_rt']) as _im:
                    _asp = _im.size[0] / _im.size[1]
                _w = min(4.6 * cm, 2.6 * cm * _asp)
                esq = [Image(pr.cfg['_logo_rt'], width=_w, height=_w / _asp)]
            else:
                rtc = pr.cfg['responsavel']
                esq = [Paragraph(esc(rtc.get('empresa') or rtc.get('nome') or ''), S(11, TA_CENTER, AZ))]
            dir_ = [Paragraph(f'<b>{esc(b[1])}</b>', S(16, TA_CENTER, colors.white, 20)),
                    Paragraph(f'<b>{esc(b[2])}</b>', S(8.5, TA_CENTER, colors.white))]
            tb = Table([[esq, dir_]], colWidths=[5.6 * cm, W - 5.6 * cm])
            tb.setStyle(TableStyle([('BACKGROUND', (1, 0), (1, 0), AZ), ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                                    ('BACKGROUND', (0, 0), (0, 0), colors.Color(*(x / 255 for x in CINZA_LOGO)) if com_logo else colors.white),
                                    ('BOX', (0, 0), (-1, -1), 0.5, colors.Color(.66, .72, .78)),
                                    ('TOPPADDING', (0, 0), (-1, -1), 8), ('BOTTOMPADDING', (0, 0), (-1, -1), 8)]))
            els.append(tb)
        elif t == 'h':
            els += [Spacer(1, 10), Paragraph(f'<b>{esc(b[1])}</b>', S(12, TA_LEFT, AZ)), Spacer(1, 4)]
        elif t == 'h2':
            els += [Spacer(1, 6), Paragraph(f'<b>{esc(b[1])}</b>', S(10.5, TA_LEFT, AZ)), Spacer(1, 3)]
        elif t == 'p':
            els += [Paragraph(esc(b[1]), S()), Spacer(1, 5)]
        elif t in ('pr', 'item'):
            h = ''.join(f'<b>{esc(s)}</b>' if bo else esc(s) for s, bo in b[1])
            st = S()
            if t == 'item':
                st.leftIndent = 0.7 * cm
            els += [Paragraph(h, st), Spacer(1, 3 if t == 'item' else 5)]
        elif t == 'ficha':
            dados = [[Paragraph(f'<b>{esc(a)}</b>', S(9, TA_LEFT)), Paragraph(esc(v), S(9, TA_LEFT))] for a, v in b[1]]
            tb = Table(dados, colWidths=[5.2 * cm, W - 5.2 * cm])
            tb.setStyle(TableStyle([('BACKGROUND', (0, 0), (0, -1), CL), ('GRID', (0, 0), (-1, -1), 0.4, colors.Color(.66, .72, .78)),
                                    ('VALIGN', (0, 0), (-1, -1), 'MIDDLE')]))
            els.append(tb)
        elif t == 'resumo':
            celulas = [[Paragraph(esc(a), S(8, TA_CENTER)), Paragraph(f'<b>{esc(v)}</b>', S(11, TA_CENTER, AZ))] for a, v in b[1]]
            tb = Table([celulas], colWidths=[W / len(celulas)] * len(celulas))
            tb.setStyle(TableStyle([('BACKGROUND', (0, 0), (-1, -1), CL), ('GRID', (0, 0), (-1, -1), 0.4, colors.Color(.66, .72, .78))]))
            els += [tb, Spacer(1, 4)]
        elif t == 'tabela':
            _, cab, lin, wpct = b
            dados = [[Paragraph(f'<b>{esc(s)}</b>', S(6.8, TA_CENTER, colors.white)) for s in cab]]
            dados += [[Paragraph(esc(s), S(6.8, TA_CENTER)) for s in row] for row in lin]
            tb = Table(dados, colWidths=[W * w / 100 for w in wpct], repeatRows=1)
            est = [('BACKGROUND', (0, 0), (-1, 0), AZ), ('GRID', (0, 0), (-1, -1), 0.4, colors.Color(.66, .72, .78)),
                   ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'), ('LEFTPADDING', (0, 0), (-1, -1), 2), ('RIGHTPADDING', (0, 0), (-1, -1), 2)]
            est += [('BACKGROUND', (0, i), (-1, i), colors.Color(.957, .965, .973)) for i in range(2, len(dados), 2)]
            tb.setStyle(TableStyle(est))
            els.append(tb)
        elif t == 'nota':
            els += [Spacer(1, 3), Paragraph(f'<i>{esc(b[1])}</i>', S(8)), Spacer(1, 4)]
        elif t == 'img':
            from PIL import Image as _PI
            with _PI.open(b[1]) as _im:
                _asp = _im.size[0] / _im.size[1]
            _w = min(b[2] * cm, W)
            els += [Spacer(1, 4), Image(b[1], width=_w, height=_w / _asp), Spacer(1, 6)]
        elif t == 'quebra':
            from reportlab.platypus import PageBreak
            els.append(PageBreak())
        elif t == 'local':
            els += [Spacer(1, 8), Paragraph(esc(b[1]), S(9.5, TA_RIGHT)), Spacer(1, 2.0 * cm)]
        elif t == 'assin':
            bl = [Paragraph('_' * 52, S(9.5, TA_CENTER))] + [Paragraph(f'<b>{esc(s)}</b>' if i == 0 else esc(s), S(9, TA_CENTER, ld=12))
                                                           for i, s in enumerate(b[1])]
            els += [KeepTogether(bl), Spacer(1, 2.0 * cm)]

    def pagina(cv, dc):
        cv.saveState()
        y = 1.35 * cm
        cv.setStrokeColor(AZ); cv.setLineWidth(0.6); cv.line(2 * cm, y + 0.45 * cm, A4[0] - 2 * cm, y + 0.45 * cm)
        cv.setFont(fb, 7); cv.setFillColor(AZ); cv.drawCentredString(A4[0] / 2, y + 0.12 * cm, rod[0])
        cv.setFont(fn, 7); cv.setFillColor(colors.Color(.35, .42, .48)); cv.drawCentredString(A4[0] / 2, y - 0.22 * cm, rod[1])
        cv.drawRightString(A4[0] - 2 * cm, y - 0.6 * cm, f'Página {dc.page}')
        cv.restoreState()

    while els and isinstance(els[-1], Spacer):            # espaço final não pode criar página em branco
        els.pop()
    doc = SimpleDocTemplate(caminho, pagesize=A4, leftMargin=2 * cm, rightMargin=2 * cm, topMargin=1.8 * cm, bottomMargin=2.4 * cm,
                            title=titulo_doc, author='Geoprancha')
    doc.build(els, onFirstPage=pagina, onLaterPages=pagina)
    return caminho


def gerar(pr, pasta, nome='memorial'):
    """gera memorial.pdf e memorial.docx na pasta; devolve os caminhos e as pendências do texto"""
    os.makedirs(pasta, exist_ok=True)
    rt = pr.cfg.get('responsavel') or {}
    lg = os.path.join(os.path.dirname(os.path.abspath(pasta)), rt.get('logo_arquivo') or '-')
    pr.cfg['_logo_rt'] = lg if rt.get('logo_arquivo') and os.path.exists(lg) else None
    pdf = gerar_pdf(pr, os.path.join(pasta, f'{nome}.pdf'))
    docx = gerar_docx(pr, os.path.join(pasta, f'{nome}.docx'))
    pend = sorted({ap for b in roteiro(pr) for ap in [AP] if AP in json.dumps(b, ensure_ascii=False)})
    return pdf, docx, bool(pend)
