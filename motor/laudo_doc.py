"""Diagramação do laudo de avaliação (PDF e Word) – formato de laudo técnico, não de memorial.

Estrutura: capa (logo, título, imóvel, foto principal, solicitante, local e data) → quadro-resumo → sumário →
seções numeradas (1, 1.1…) com texto justificado, tabelas, quadros, gráficos e relatório fotográfico em grade →
encerramento e assinatura → anexos (PDFs e imagens enviados, só no PDF).

Elementos (lista E):
  ('h1', título) ('h2', título) ('p', texto) ('lista', [itens]) ('ficha', [(rótulo, valor)])
  ('tabela', cabeçalho, linhas, larguras_%) ('img', caminho, largura_cm, legenda) ('fotos', [(caminho, legenda)])
  ('destaque', texto) ('assin', [linhas]) ('quebra',)
"""
import os
import re

AP = '[A PREENCHER]'
COR = (0x1F, 0x2A, 0x37)          # títulos
ACENTO = (0x0B, 0x4D, 0x3B)       # filetes e cabeçalhos de tabela


def _hex(c):
    return '#%02X%02X%02X' % c


def _fontes():
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.lib.fonts import addMapping
    pares = (('LibSans', 'LiberationSans-Regular.ttf'), ('LibSansB', 'LiberationSans-Bold.ttf'),
             ('LibSansI', 'LiberationSans-Italic.ttf'), ('LibSansBI', 'LiberationSans-BoldItalic.ttf'))
    ok = True
    for nome, arq in pares:
        achou = False
        for d in ('/usr/share/fonts/truetype/liberation', '/usr/share/fonts/truetype/liberation2'):
            p = os.path.join(d, arq)
            if os.path.exists(p):
                try:
                    pdfmetrics.registerFont(TTFont(nome, p))
                    achou = True
                except Exception:                        # noqa: BLE001
                    pass
                break
        ok = ok and achou
    if ok:
        addMapping('LibSans', 0, 0, 'LibSans'); addMapping('LibSans', 1, 0, 'LibSansB')
        addMapping('LibSans', 0, 1, 'LibSansI'); addMapping('LibSans', 1, 1, 'LibSansBI')
        return 'LibSans', 'LibSansB', 'LibSansI'
    return 'Helvetica', 'Helvetica-Bold', 'Helvetica-Oblique'


def _esc(t):
    t = str(t).replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
    return t.replace(AP, f'<font color="#C40000"><b>{AP}</b></font>')


# ================================================================== PDF
def pdf(E, caminho, capa, rodape_txt, cabecalho_txt, anexos=()):
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY, TA_LEFT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import cm
    from reportlab.pdfgen import canvas as rl_canvas
    from reportlab.platypus import (BaseDocTemplate, Frame, Image, KeepTogether, NextPageTemplate, PageBreak, PageTemplate,
                                    Paragraph, Spacer, Table, TableStyle)
    from reportlab.platypus.tableofcontents import TableOfContents

    fn, fb, fi = _fontes()
    W, H = A4
    ML, MR, MT, MB = 3 * cm, 2 * cm, 3 * cm, 2 * cm
    LW = W - ML - MR
    C1, C2 = colors.HexColor(_hex(COR)), colors.HexColor(_hex(ACENTO))
    CINZA = colors.HexColor('#6B7280')
    S = {
        'p': ParagraphStyle('p', fontName=fn, fontSize=10.5, leading=15.5, alignment=TA_JUSTIFY, spaceAfter=7),
        'h1': ParagraphStyle('h1', fontName=fb, fontSize=13, leading=17, textColor=C1, spaceBefore=14, spaceAfter=4),
        'h2': ParagraphStyle('h2', fontName=fb, fontSize=11, leading=15, textColor=C1, spaceBefore=9, spaceAfter=4),
        'cel': ParagraphStyle('cel', fontName=fn, fontSize=8, leading=10.2),
        'celb': ParagraphStyle('celb', fontName=fb, fontSize=8, leading=10.2, textColor=colors.white),
        'rot': ParagraphStyle('rot', fontName=fb, fontSize=9.2, leading=12.5),
        'val': ParagraphStyle('val', fontName=fn, fontSize=9.2, leading=12.5),
        'leg': ParagraphStyle('leg', fontName=fi, fontSize=8.5, leading=11, alignment=TA_CENTER, textColor=CINZA),
        'lst': ParagraphStyle('lst', fontName=fn, fontSize=10.5, leading=15, alignment=TA_JUSTIFY, leftIndent=14, bulletIndent=2, spaceAfter=3),
        'dest': ParagraphStyle('dest', fontName=fb, fontSize=12, leading=17, alignment=TA_CENTER, textColor=C1),
        'ass': ParagraphStyle('ass', fontName=fn, fontSize=10, leading=13.5, alignment=TA_CENTER),
        'toc0': ParagraphStyle('toc0', fontName=fb, fontSize=10.5, leading=17, leftIndent=0),
        'toc1': ParagraphStyle('toc1', fontName=fn, fontSize=10, leading=15, leftIndent=16),
    }

    class Doc(BaseDocTemplate):
        def afterFlowable(self, f):
            if isinstance(f, Paragraph) and f.style.name in ('h1', 'h2'):
                txt = f.getPlainText()
                chave = 'h%d' % id(f)
                self.canv.bookmarkPage(chave)
                self.notify('TOCEntry', (0 if f.style.name == 'h1' else 1, txt, self.page, chave))
                self.canv.addOutlineEntry(txt, chave, level=0 if f.style.name == 'h1' else 1, closed=True)

    class Numerado(rl_canvas.Canvas):
        """'Página X de Y' – guarda as páginas e escreve o total no fim"""
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            self._pags = []

        def showPage(self):
            self._pags.append(dict(self.__dict__))
            self._startPage()

        def save(self):
            n = len(self._pags)
            for st in self._pags:
                self.__dict__.update(st)
                if self._pageNumber > 1:
                    self.setFont(fn, 8)
                    self.setFillColor(CINZA)
                    self.drawRightString(W - MR, MB - 0.9 * cm, f'Página {self._pageNumber} de {n}')
                super().showPage()
            super().save()

    def capa_pag(c, d):
        c.saveState()
        c.setFillColor(C2)
        c.rect(0, H - 0.9 * cm, W, 0.9 * cm, stroke=0, fill=1)
        c.rect(0, 0, W, 0.5 * cm, stroke=0, fill=1)
        c.restoreState()

    def conteudo_pag(c, d):
        c.saveState()
        c.setStrokeColor(C2)
        c.setLineWidth(0.8)
        c.line(ML, H - MT + 0.9 * cm, W - MR, H - MT + 0.9 * cm)
        c.setFont(fb, 8.5)
        c.setFillColor(C1)
        c.drawString(ML, H - MT + 1.1 * cm, cabecalho_txt[0][:90])
        c.setFont(fn, 8.5)
        c.setFillColor(CINZA)
        c.drawRightString(W - MR, H - MT + 1.1 * cm, cabecalho_txt[1][:70])
        c.setLineWidth(0.4)
        c.line(ML, MB - 0.5 * cm, W - MR, MB - 0.5 * cm)
        c.setFont(fn, 8)
        c.drawString(ML, MB - 0.9 * cm, rodape_txt[:110])
        c.restoreState()

    doc = Doc(caminho, pagesize=A4, leftMargin=ML, rightMargin=MR, topMargin=MT, bottomMargin=MB,
              title=capa.get('titulo', 'Laudo'), author=capa.get('autor', ''))
    fr = Frame(ML, MB, LW, H - MT - MB, id='f')
    frc = Frame(2.2 * cm, 1.5 * cm, W - 4.4 * cm, H - 3.2 * cm, id='fc')
    doc.addPageTemplates([PageTemplate('capa', [frc], onPage=capa_pag), PageTemplate('conteudo', [fr], onPage=conteudo_pag)])

    st = []
    # ---------------- capa
    if capa.get('logo') and os.path.exists(capa['logo']):
        from PIL import Image as PI
        with PI.open(capa['logo']) as im:
            asp = im.size[0] / im.size[1]
        h_l = 2.4 * cm
        w_l = min(h_l * asp, 9 * cm)
        st += [Spacer(1, 0.6 * cm), Image(capa['logo'], width=w_l, height=w_l / asp)]
    else:
        st += [Spacer(1, 1.2 * cm), Paragraph(_esc(capa.get('empresa') or ''), ParagraphStyle('emp', fontName=fb, fontSize=13, alignment=TA_CENTER, textColor=C1))]
    st += [Spacer(1, 1.4 * cm),
           Paragraph(_esc(capa['titulo']), ParagraphStyle('ct', fontName=fb, fontSize=24, leading=29, alignment=TA_CENTER, textColor=C1)),
           Spacer(1, 0.25 * cm),
           Paragraph(_esc(capa.get('subtitulo', '')), ParagraphStyle('cs', fontName=fn, fontSize=12, leading=16, alignment=TA_CENTER, textColor=CINZA)),
           Spacer(1, 0.8 * cm)]
    if capa.get('foto') and os.path.exists(capa['foto']):
        from PIL import Image as PI
        with PI.open(capa['foto']) as im:
            asp = im.size[0] / im.size[1]
        fw = min(13.5 * cm, 9.5 * cm * asp)
        st += [Image(capa['foto'], width=fw, height=fw / asp), Spacer(1, 0.8 * cm)]
    else:
        st += [Spacer(1, 3 * cm)]
    linhas = [[Paragraph(_esc(r), S['rot']), Paragraph(_esc(v), S['val'])] for r, v in capa.get('ficha', [])]
    if linhas:
        t = Table(linhas, colWidths=[4.2 * cm, W - 4.4 * cm - 4.2 * cm - 1 * cm])
        t.setStyle(TableStyle([('LINEBELOW', (0, 0), (-1, -1), 0.4, colors.HexColor('#D1D5DB')), ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                               ('TOPPADDING', (0, 0), (-1, -1), 4), ('BOTTOMPADDING', (0, 0), (-1, -1), 4)]))
        st.append(t)
    st += [Spacer(1, 1.0 * cm), Paragraph(_esc(capa.get('local_data', '')), ParagraphStyle('cl', fontName=fn, fontSize=11, alignment=TA_CENTER)),
           NextPageTemplate('conteudo'), PageBreak()]

    # ---------------- sumário
    toc = TableOfContents()
    toc.levelStyles = [S['toc0'], S['toc1']]
    toc.dotsMinLevel = 0
    resumo_idx = next((i for i, e in enumerate(E) if e[0] == 'resumo'), None)
    corpo = list(E)
    if resumo_idx is not None:
        res = corpo.pop(resumo_idx)
        st += _pdf_elems([res], S, LW, colors, Paragraph, Table, TableStyle, Image, Spacer, KeepTogether, PageBreak, C1, C2, cm)
        st.append(PageBreak())
    st += [Paragraph('SUMÁRIO', ParagraphStyle('sum', fontName=fb, fontSize=13, leading=17, textColor=C1, spaceAfter=10)), toc, PageBreak()]
    st += _pdf_elems(corpo, S, LW, colors, Paragraph, Table, TableStyle, Image, Spacer, KeepTogether, PageBreak, C1, C2, cm)
    while st and isinstance(st[-1], (Spacer, PageBreak)):
        st.pop()
    doc.multiBuild(st, canvasmaker=Numerado)
    if anexos:
        _anexar(caminho, anexos, fn, fb)
    return caminho


def _pdf_elems(E, S, LW, colors, Paragraph, Table, TableStyle, Image, Spacer, KeepTogether, PageBreak, C1, C2, cm):
    out, pend = [], []
    for e in E:
        t = e[0]
        if t in ('h1', 'h2'):                              # título fica junto do primeiro bloco que vem depois
            if t == 'h1':
                regua = Table([['']], colWidths=[LW], rowHeights=[2], style=[('LINEABOVE', (0, 0), (-1, 0), 1.2, C2)])
                pend += [Paragraph(_esc(e[1]), S['h1']), regua]
            else:
                pend.append(Paragraph(_esc(e[1]), S['h2']))
            continue
        ini = len(out)
        if t == 'p':
            out.append(Paragraph(_esc(e[1]), S['p']))
        elif t == 'destaque':
            tb = Table([[Paragraph(_esc(e[1]), S['dest'])]], colWidths=[LW])
            tb.setStyle(TableStyle([('BOX', (0, 0), (-1, -1), 1, C2), ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#F0F7F4')),
                                    ('TOPPADDING', (0, 0), (-1, -1), 10), ('BOTTOMPADDING', (0, 0), (-1, -1), 10)]))
            out += [Spacer(1, 4), tb, Spacer(1, 8)]
        elif t == 'lista':
            out += [Paragraph(_esc(x), S['lst'], bulletText='•') for x in e[1]]
            out.append(Spacer(1, 4))
        elif t in ('ficha', 'resumo'):
            pares = e[1] if t == 'ficha' else e[2]
            rows = [[Paragraph(_esc(r), S['rot']), Paragraph(_esc(v), S['val'])] for r, v in pares]
            tb = Table(rows, colWidths=[LW * 0.36, LW * 0.64])
            tb.setStyle(TableStyle([('GRID', (0, 0), (-1, -1), 0.4, colors.HexColor('#C9CED6')), ('BACKGROUND', (0, 0), (0, -1), colors.HexColor('#F3F4F6')),
                                    ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'), ('TOPPADDING', (0, 0), (-1, -1), 3.5), ('BOTTOMPADDING', (0, 0), (-1, -1), 3.5)]))
            if t == 'resumo':
                out += [Paragraph(_esc(e[1]), ParagraphStyle_like(S['h1'])), Spacer(1, 6), tb]
            elif len(rows) <= 14:
                out += [KeepTogether([tb]), Spacer(1, 8)]
            else:
                out += [tb, Spacer(1, 8)]
        elif t == 'tabela':
            cab, lin = e[1], e[2]
            cw = larguras(cab, lin, LW, S['cel'].fontName, S['celb'].fontName, S['cel'].fontSize)
            data = [[Paragraph(_esc(c), S['celb']) for c in cab]] + [[Paragraph(_esc(c), S['cel']) for c in l] for l in lin]
            tb = Table(data, colWidths=cw, repeatRows=1)
            sty = [('BACKGROUND', (0, 0), (-1, 0), C2), ('GRID', (0, 0), (-1, -1), 0.35, colors.HexColor('#C9CED6')),
                   ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'), ('TOPPADDING', (0, 0), (-1, -1), 2.5), ('BOTTOMPADDING', (0, 0), (-1, -1), 2.5)]
            sty += [('BACKGROUND', (0, i), (-1, i), colors.HexColor('#F7F8FA')) for i in range(2, len(data), 2)]
            tb.setStyle(TableStyle(sty))
            out += [tb, Spacer(1, 8)]
        elif t == 'img':
            from PIL import Image as PI
            with PI.open(e[1]) as im:
                asp = im.size[0] / im.size[1]
            w = min(e[2] * cm, LW)
            bloco = [Image(e[1], width=w, height=w / asp)]
            if len(e) > 3 and e[3]:
                bloco.append(Paragraph(_esc(e[3]), S['leg']))
            out += [KeepTogether(bloco), Spacer(1, 8)]
        elif t == 'fotos':
            from PIL import Image as PI
            cel_w = (LW - 0.6 * cm) / 2
            cels = []
            for i, (cam, leg) in enumerate(e[1], 1):
                with PI.open(cam) as im:
                    asp = im.size[0] / im.size[1]
                h = min(cel_w / asp, 6.2 * cm)
                cels.append([Image(cam, width=h * asp, height=h), Paragraph(_esc(f'Foto {e[2] + i if len(e) > 2 else i} – {leg}' if leg else f'Foto {i}'), S['leg'])])
            linhas = [cels[i:i + 2] for i in range(0, len(cels), 2)]
            for ln in linhas:
                if len(ln) == 1:
                    ln.append('')
            tb = Table(linhas, colWidths=[cel_w + 0.3 * cm] * 2)
            tb.setStyle(TableStyle([('VALIGN', (0, 0), (-1, -1), 'TOP'), ('ALIGN', (0, 0), (-1, -1), 'CENTER'), ('BOTTOMPADDING', (0, 0), (-1, -1), 10)]))
            out += [tb, Spacer(1, 6)]
        elif t == 'assin':
            antes = []                                   # o fecho (local e data) não fica longe da assinatura
            while out and len(antes) < 2 and isinstance(out[-1], (Paragraph, KeepTogether)):
                antes.insert(0, out.pop())
            bloco = antes + [Spacer(1, 2.4 * cm), Table([['']], colWidths=[9 * cm], rowHeights=[1], style=[('LINEABOVE', (0, 0), (-1, 0), 0.8, colors.black)])]
            bloco += [Paragraph(_esc(x), S['ass']) for x in e[1]]
            out.append(KeepTogether(bloco))
        elif t == 'quebra':
            out.append(PageBreak())
        if pend and len(out) > ini:
            novos = out[ini:]
            del out[ini:]
            primeiro = novos[0]
            if isinstance(primeiro, KeepTogether):
                primeiro = KeepTogether(pend + list(primeiro._content))
            else:
                primeiro = KeepTogether(pend + [primeiro])
            out += [primeiro] + novos[1:]
            pend = []
    out += pend
    return out


def larguras(cab, lin, LW, fn='Helvetica', fb='Helvetica-Bold', tam=8, pesos=None):
    """larguras das colunas pelo conteúdo: nenhuma palavra quebrada no meio; sobra repartida pelo texto mais longo"""
    from reportlab.pdfbase.pdfmetrics import stringWidth
    pad = 15                                           # 6 + 6 de recuo da célula + folga
    n = len(cab)
    minimo, natural = [], []
    for j in range(n):
        col = [str(l[j]) for l in lin if j < len(l)]
        pal = [w for t in col for w in str(t).split()] + str(cab[j]).split()
        mn = max([stringWidth(w, fb if w in str(cab[j]).split() else fn, tam) for w in pal] or [10]) + pad
        nt = max([stringWidth(t, fn, tam) for t in col] + [stringWidth(str(cab[j]), fb, tam)]) + pad
        minimo.append(mn)
        natural.append(max(nt, mn))
    if sum(natural) <= LW:
        k = LW / sum(natural)
        return [x * k for x in natural]
    if sum(minimo) >= LW:
        k = LW / sum(minimo)
        return [x * k for x in minimo]
    sobra = LW - sum(minimo)
    extra = [nt - mn for nt, mn in zip(natural, minimo)]
    te = sum(extra) or 1
    return [mn + sobra * e / te for mn, e in zip(minimo, extra)]


def ParagraphStyle_like(base):
    from reportlab.lib.styles import ParagraphStyle
    return ParagraphStyle('resh', parent=base, spaceBefore=0)


def _anexar(caminho, anexos, fn, fb):
    """anexos: [(caminho, título)] – PDF ou imagem; cada um ganha folha de rosto 'ANEXO N – título'"""
    from io import BytesIO
    from pypdf import PdfReader, PdfWriter
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas
    from PIL import Image as PI
    W, H = A4
    wr = PdfWriter()
    for p in PdfReader(caminho).pages:
        wr.add_page(p)
    ROM = ['I', 'II', 'III', 'IV', 'V', 'VI', 'VII', 'VIII', 'IX', 'X']
    for i, (arq, tit) in enumerate(anexos):
        b = BytesIO()
        c = canvas.Canvas(b, pagesize=A4)
        c.setFont(fb, 20)
        c.drawCentredString(W / 2, H / 2 + 12, f'ANEXO {ROM[i] if i < 10 else i + 1}')
        c.setFont(fn, 13)
        c.drawCentredString(W / 2, H / 2 - 14, tit[:80])
        c.showPage()
        if not arq.lower().endswith('.pdf'):
            with PI.open(arq) as im:
                im = im.convert('RGB')
                iw, ih = im.size
                k = min((W - 3 * 28.35) / iw, (H - 3 * 28.35) / ih)
                tmp = arq + '.jpg'
                im.save(tmp, quality=88)
            c.drawImage(tmp, (W - iw * k) / 2, (H - ih * k) / 2, iw * k, ih * k)
            c.showPage()
        c.save()
        for p in PdfReader(BytesIO(b.getvalue())).pages:
            wr.add_page(p)
        if arq.lower().endswith('.pdf'):
            try:
                for p in PdfReader(arq).pages:
                    wr.add_page(p)
            except Exception:                            # noqa: BLE001
                pass
    with open(caminho, 'wb') as f:
        wr.write(f)


# ================================================================== Word
def docx(E, caminho, capa, rodape_txt, cabecalho_txt, anexos=()):
    from docx import Document
    from docx.enum.section import WD_SECTION
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Cm, Pt, RGBColor

    d = Document()
    sec = d.sections[0]
    sec.page_height, sec.page_width = Cm(29.7), Cm(21.0)
    sec.left_margin, sec.top_margin, sec.right_margin, sec.bottom_margin = Cm(3), Cm(3), Cm(2), Cm(2)
    sec.different_first_page_header_footer = True
    est = d.styles['Normal']
    est.font.name = 'Arial'
    est.font.size = Pt(10.5)
    est.element.rPr.rFonts.set(qn('w:eastAsia'), 'Arial')
    for nome, tam in (('Heading 1', 13), ('Heading 2', 11)):
        s = d.styles[nome]
        s.font.name, s.font.size, s.font.bold = 'Arial', Pt(tam), True
        s.font.color.rgb = RGBColor(*COR)
    LW = 16.0

    def run(p, txt, bold=False, size=None, cor=None, italic=False):
        partes = re.split(r'(\[A PREENCHER\])', str(txt))
        for pt in partes:
            if not pt:
                continue
            r = p.add_run(pt)
            r.bold = bold or pt == AP
            r.italic = italic
            if size:
                r.font.size = Pt(size)
            if pt == AP:
                r.font.color.rgb = RGBColor(0xC4, 0, 0)
            elif cor:
                r.font.color.rgb = RGBColor(*cor)
        return p

    def campo(p, instr):
        r = p.add_run()
        a = OxmlElement('w:fldChar'); a.set(qn('w:fldCharType'), 'begin')
        b = OxmlElement('w:instrText'); b.set(qn('xml:space'), 'preserve'); b.text = instr
        c = OxmlElement('w:fldChar'); c.set(qn('w:fldCharType'), 'separate')
        t = OxmlElement('w:t'); t.text = 'Clique com o botão direito e escolha "Atualizar campo"' if 'TOC' in instr else '1'
        e = OxmlElement('w:fldChar'); e.set(qn('w:fldCharType'), 'end')
        for x in (a, b, c):
            r._r.append(x)
        r2 = p.add_run(); r2._r.append(t)
        r3 = p.add_run(); r3._r.append(e)

    def margens(tb, cm_v=0.08, cm_h=0.15):
        tblPr = tb._tbl.tblPr
        m = OxmlElement('w:tblCellMar')
        for lado, v in (('top', cm_v), ('bottom', cm_v), ('left', cm_h), ('right', cm_h)):
            e = OxmlElement(f'w:{lado}'); e.set(qn('w:w'), str(int(v * 567))); e.set(qn('w:type'), 'dxa'); m.append(e)
        tblPr.append(m)

    def fixar_larguras(tb, cms):
        tb.autofit = False
        for i, col in enumerate(tb.columns):
            col.width = Cm(cms[i])
        for row in tb.rows:
            for i, cel in enumerate(row.cells):
                cel.width = Cm(cms[i])

    def sombra(cel, hexcor):
        tcPr = cel._tc.get_or_add_tcPr()
        sh = OxmlElement('w:shd'); sh.set(qn('w:val'), 'clear'); sh.set(qn('w:color'), 'auto'); sh.set(qn('w:fill'), hexcor)
        tcPr.append(sh)

    # cabeçalho e rodapé (exceto capa)
    hp = sec.header.paragraphs[0]
    run(hp, cabecalho_txt[0], bold=True, size=8.5, cor=COR)
    run(hp, '    ' + cabecalho_txt[1], size=8.5, cor=(0x6B, 0x72, 0x80))
    fp = sec.footer.paragraphs[0]
    run(fp, rodape_txt + '   –   Página ', size=8, cor=(0x6B, 0x72, 0x80))
    campo(fp, 'PAGE')
    # capa
    p = d.add_paragraph(); p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    if capa.get('logo') and os.path.exists(capa['logo']):
        p.add_run().add_picture(capa['logo'], height=Cm(2.4))
    else:
        run(p, capa.get('empresa') or '', bold=True, size=13, cor=COR)
    for _ in range(2):
        d.add_paragraph()
    p = d.add_paragraph(); p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run(p, capa['titulo'], bold=True, size=24, cor=COR)
    p = d.add_paragraph(); p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run(p, capa.get('subtitulo', ''), size=12, cor=(0x6B, 0x72, 0x80))
    if capa.get('foto') and os.path.exists(capa['foto']):
        p = d.add_paragraph(); p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.add_run().add_picture(capa['foto'], width=Cm(13))
    else:
        for _ in range(5):
            d.add_paragraph()
    if capa.get('ficha'):
        tb = d.add_table(rows=0, cols=2)
        tb.alignment = WD_TABLE_ALIGNMENT.CENTER
        for r, v in capa['ficha']:
            c = tb.add_row().cells
            run(c[0].paragraphs[0], r, bold=True, size=9.5)
            run(c[1].paragraphs[0], v, size=9.5)
        fixar_larguras(tb, [4.5, 11])
        margens(tb)
    p = d.add_paragraph(); p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_before = Pt(18)
    run(p, capa.get('local_data', ''), size=11)
    d.add_paragraph().add_run().add_break(WD_BREAK.PAGE)

    def ficha(pares):
        tb = d.add_table(rows=0, cols=2)
        tb.style = 'Table Grid'
        for r, v in pares:
            c = tb.add_row().cells
            run(c[0].paragraphs[0], r, bold=True, size=9.2)
            run(c[1].paragraphs[0], v, size=9.2)
            sombra(c[0], 'F3F4F6')
        fixar_larguras(tb, [LW * .36, LW * .64])
        margens(tb)
        d.add_paragraph()

    resumo = [e for e in E if e[0] == 'resumo']
    if resumo:
        p = d.add_paragraph(style='Heading 1'); run(p, resumo[0][1])
        ficha(resumo[0][2])
        d.add_paragraph().add_run().add_break(WD_BREAK.PAGE)
    p = d.add_paragraph(); run(p, 'SUMÁRIO', bold=True, size=13, cor=COR)
    campo(d.add_paragraph(), 'TOC \\o "1-2" \\h \\z \\u')
    d.add_paragraph().add_run().add_break(WD_BREAK.PAGE)
    foto_n = 0
    for e in E:
        t = e[0]
        if t == 'resumo':
            continue
        if t in ('h1', 'h2'):
            p = d.add_paragraph(style='Heading 1' if t == 'h1' else 'Heading 2'); run(p, e[1])
        elif t == 'p':
            p = d.add_paragraph(); p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
            p.paragraph_format.space_after = Pt(6); p.paragraph_format.line_spacing = 1.25
            run(p, e[1])
        elif t == 'destaque':
            tb = d.add_table(rows=1, cols=1); tb.style = 'Table Grid'
            c = tb.rows[0].cells[0]; sombra(c, 'F0F7F4')
            c.paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.CENTER
            run(c.paragraphs[0], e[1], bold=True, size=12, cor=COR)
            d.add_paragraph()
        elif t == 'lista':
            for x in e[1]:
                p = d.add_paragraph(style='List Bullet'); p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY; run(p, x)
        elif t == 'ficha':
            ficha(e[1])
        elif t == 'tabela':
            cab, lin = e[1], e[2]
            larg = larguras(cab, lin, LW * 28.35, tam=8)
            tot = sum(larg)
            tb = d.add_table(rows=1, cols=len(cab)); tb.style = 'Table Grid'; tb.autofit = False
            for i, cx in enumerate(cab):
                cel = tb.rows[0].cells[i]; sombra(cel, '%02X%02X%02X' % ACENTO)
                run(cel.paragraphs[0], cx, bold=True, size=8, cor=(255, 255, 255))
            for l in lin:
                cs = tb.add_row().cells
                for i, cx in enumerate(l):
                    run(cs[i].paragraphs[0], cx, size=8)
            fixar_larguras(tb, [LW * x / tot for x in larg])
            margens(tb, 0.05, 0.1)
            d.add_paragraph()
        elif t == 'img':
            p = d.add_paragraph(); p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            p.paragraph_format.keep_with_next = True
            p.add_run().add_picture(e[1], width=Cm(min(e[2], LW)))
            if len(e) > 3 and e[3]:
                p = d.add_paragraph(); p.alignment = WD_ALIGN_PARAGRAPH.CENTER
                run(p, e[3], size=8.5, italic=True, cor=(0x6B, 0x72, 0x80))
        elif t == 'fotos':
            fs = e[1]
            tb = d.add_table(rows=(len(fs) + 1) // 2, cols=2)
            for i, (cam, leg) in enumerate(fs):
                foto_n += 1
                cel = tb.rows[i // 2].cells[i % 2]
                pp = cel.paragraphs[0]; pp.alignment = WD_ALIGN_PARAGRAPH.CENTER
                pp.add_run().add_picture(cam, width=Cm(7.4))
                q = cel.add_paragraph(); q.alignment = WD_ALIGN_PARAGRAPH.CENTER
                run(q, f'Foto {foto_n} – {leg}' if leg else f'Foto {foto_n}', size=8.5, italic=True, cor=(0x6B, 0x72, 0x80))
            d.add_paragraph()
        elif t == 'assin':
            for pp in d.paragraphs[-3:]:                 # fecho, local e data seguem junto com a assinatura
                pp.paragraph_format.keep_with_next = True
            for _ in range(3):
                d.add_paragraph().paragraph_format.keep_with_next = True
            p = d.add_paragraph(); p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            p.paragraph_format.keep_with_next = True
            run(p, '_' * 45)
            for x in e[1]:
                p = d.add_paragraph(); p.alignment = WD_ALIGN_PARAGRAPH.CENTER
                p.paragraph_format.space_after = Pt(0)
                p.paragraph_format.keep_with_next = x != e[1][-1]
                run(p, x, size=10)
        elif t == 'quebra':
            d.add_paragraph().add_run().add_break(WD_BREAK.PAGE)
    if anexos:
        p = d.add_paragraph(); run(p, 'Os documentos anexos estão incluídos na versão PDF deste laudo.', italic=True, size=9)
    d.core_properties.title = capa.get('titulo', 'Laudo')
    d.save(caminho)
    return caminho
