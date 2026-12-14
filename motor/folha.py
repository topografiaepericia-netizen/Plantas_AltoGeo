"""Folha (prancha) do Gerador de Plantas ALTO GEO: primitivas em mm de papel + saída DXF e PDF iguais.

Tudo é desenhado uma vez numa lista de primitivas; o DXF (coordenadas UTM reais) e o PDF (vetorial)
são escritos a partir da MESMA lista, então os dois saem idênticos.
"""
import math
import os

from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from shapely import affinity
from shapely.geometry import LineString, Point, Polygon, box

FD = '/usr/share/fonts/truetype/liberation/'
pdfmetrics.registerFont(TTFont('Arial', FD + 'LiberationSans-Regular.ttf'))
pdfmetrics.registerFont(TTFont('Arial-Bold', FD + 'LiberationSans-Bold.ttf'))
CAP = 0.716          # altura de maiúscula / corpo (Arial)

# camada: (cor ACI, rgb, espessura mm, tipo de linha)
CAMADAS = {
    'PRANCHA_MOLDURA': (7, (0, 0, 0), 0.35, None), 'PRANCHA_LINHAS': (7, (0, 0, 0), 0.13, None),
    'PRANCHA_TEXTO': (7, (0, 0, 0), 0.13, None), 'PRANCHA_TITULOS': (7, (0, 0, 0), 0.18, None),
    'PRANCHA_PENDENCIAS': (1, (220, 0, 0), 0.13, None), 'LOGO': (8, (46, 46, 46), 0.0, None),
    'GRADE_UTM': (9, (200, 200, 200), 0.05, None), 'GRADE_TEXTO': (8, (90, 90, 90), 0.09, None),
    'PERIMETRO': (1, (220, 0, 0), 0.35, None), 'PERIMETRO_FUNDO': (1, (253, 236, 236), 0.0, None),
    'VERTICES': (7, (0, 0, 0), 0.13, None), 'TEXTO_VERTICES': (7, (0, 0, 0), 0.18, None),
    'TEXTO_MEDIDAS': (7, (0, 0, 0), 0.18, None), 'TEXTO_AZIMUTE': (7, (0, 0, 0), 0.18, None), 'DIVISA_LOTES': (7, (0, 0, 0), 0.25, None), 'DIVISA_EXTINTA': (8, (110, 110, 110), 0.18, 'TRACEJADA'), 'TEXTO_LOTES': (7, (0, 0, 0), 0.18, None), 'TEXTO_DIVISAS': (7, (0, 0, 0), 0.18, None), 'DECLIVIDADE': (8, (200, 200, 200), 0.0, None), 'CORTE_ATERRO': (8, (200, 200, 200), 0.0, None), 'TALUDE_CRISTA': (1, (180, 40, 40), 0.25, 'TRACEJADA'), 'TALUDE_PE': (5, (30, 70, 170), 0.25, 'TRACEJADA'), 'PASSAGEM': (7, (0, 0, 0), 0.35, None), 'PLATAFORMA': (3, (0, 120, 60), 0.35, None), 'LOTE_DESTAQUE': (1, (253, 236, 236), 0.0, None), 'TEXTO_CONFRONTANTES': (8, (70, 70, 70), 0.13, None),
    'TEXTO_AREA': (7, (0, 0, 0), 0.25, None),
    'ALINHAMENTO_PREDIAL': (7, (40, 40, 40), 0.18, None), 'MEIO_FIO': (250, (60, 60, 60), 0.18, None),
    'EIXO_VIA': (1, (200, 0, 0), 0.13, 'TRACO_PONTO'), 'PASSEIO': (9, (228, 228, 228), 0.0, None),
    'PISTA': (9, (244, 244, 244), 0.0, None), 'VIA_TEXTO': (7, (40, 40, 40), 0.13, None),
    'VIA_COTA': (7, (40, 40, 40), 0.09, None), 'DIST_ESQUINA': (7, (40, 40, 40), 0.09, None),
    'RECUO_VIARIO': (6, (190, 0, 190), 0.18, 'TRACEJADA'), 'RECUO_FUNDO': (6, (250, 230, 250), 0.0, None),
    'AFASTAMENTO': (6, (190, 0, 190), 0.13, 'PONTILHADA'), 'RECUO_TEXTO': (6, (150, 0, 150), 0.13, None),
    'CN_MESTRA': (32, (150, 90, 30), 0.13, None), 'CN_INTERMEDIARIA': (33, (205, 160, 110), 0.05, None),
    'CN_COTA': (32, (150, 90, 30), 0.09, None),
    'PONTOS': (5, (0, 70, 200), 0.05, None), 'PONTOS_COTA': (8, (60, 60, 60), 0.05, None),
    'RN': (1, (220, 0, 0), 0.13, None), 'RN_TEXTO': (1, (200, 0, 0), 0.13, None),
    'DRENAGEM': (5, (0, 90, 200), 0.13, None),
    'NORTE': (7, (0, 0, 0), 0.18, None), 'ESCALA_GRAFICA': (7, (0, 0, 0), 0.13, None),
    'SITUACAO': (8, (0, 0, 0), 0.13, None), 'SECAO': (5, (31, 63, 191), 0.25, 'TRACO_PONTO'),
    'SECAO_TEXTO': (5, (31, 63, 191), 0.18, None),
    'PERFIL': (5, (31, 63, 191), 0.35, None), 'PERFIL_TERRA': (8, (236, 222, 196), 0.0, None),
    'PERFIL_GRADE': (9, (190, 190, 190), 0.05, None), 'PERFIL_TEXTO': (7, (0, 0, 0), 0.13, None),
    'PERFIL_FEICAO': (8, (90, 90, 90), 0.09, 'TRACEJADA'),
    'VISTA3D_SUPERFICIE': (3, (120, 175, 90), 0.0, None), 'VISTA3D_LATERAL': (33, (150, 105, 65), 0.0, None),
    'VISTA3D_CURVA_M': (32, (70, 40, 15), 0.13, None), 'VISTA3D_CURVA_I': (33, (110, 75, 40), 0.05, None),
    'VISTA3D_ESTRATO': (33, (95, 62, 35), 0.05, None), 'VISTA3D_PERIMETRO': (1, (220, 0, 0), 0.35, None), 'VISTA3D_SECAO': (5, (31, 63, 191), 0.3, None),
}
DASH = {'TRACO_PONTO': [3.0, 0.8, 0.4, 0.8], 'TRACEJADA': [1.6, 0.8], 'PONTILHADA': [0.4, 0.6]}


def tw(s, h, bold=False):
    """largura (mm) do texto com altura de maiúscula h (mm)"""
    return pdfmetrics.stringWidth(s, 'Arial-Bold' if bold else 'Arial', h / CAP)


def legivel(deg):
    deg = (deg + 180) % 360 - 180
    if deg > 90:
        deg -= 180
    if deg < -90:
        deg += 180
    return deg


class Folha:
    def __init__(self, W, H, nome):
        self.W, self.H, self.nome = W, H, nome
        self.prims = []
        self.occ = []          # áreas ocupadas por textos/símbolos (mm)
        self.hard = []         # linhas que texto nenhum pode cruzar (mm)
        self.janela = None     # transformação UTM -> mm da planta
        self.erros = []        # falhas que bloqueiam a entrega
        self.avisos = []

    # ------------------------------------------------ janela da planta (UTM real)
    def set_janela(self, E0, N0, x0, y0, esc):
        """o ponto UTM (E0, N0) cai em (x0, y0) mm; esc = metros por mm (1:250 -> 0,25)"""
        self.janela = (E0, N0, x0, y0, esc)

    def mm(self, E, N):
        E0, N0, x0, y0, s = self.janela
        return (x0 + (E - E0) / s, y0 + (N - N0) / s)

    def mmv(self, pts):
        return [self.mm(p[0], p[1]) for p in pts]

    # ------------------------------------------------ primitivas
    def line(self, p, q, lay='PRANCHA_LINHAS', **kw):
        self.prims.append(dict(t='pl', pts=[tuple(p), tuple(q)], lay=lay, closed=False, **kw))

    def pline(self, pts, lay='PRANCHA_LINHAS', closed=False, **kw):
        if len(pts) >= 2:
            self.prims.append(dict(t='pl', pts=[tuple(p) for p in pts], lay=lay, closed=closed, **kw))

    def rect(self, x0, y0, x1, y1, lay='PRANCHA_LINHAS', **kw):
        self.pline([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], lay, closed=True, **kw)

    def circle(self, c, r, lay, fill=None, **kw):
        self.prims.append(dict(t='ci', c=tuple(c), r=r, lay=lay, fill=fill, **kw))

    def hatch(self, rings, lay, rgb, alpha=1.0, borda=False):
        """rings: lista de anéis (o 1º externo, demais furos); borda: contorno fino da mesma cor no PDF
        (evita frestas claras entre faces vizinhas das vistas 3D)"""
        rings = [[tuple(p) for p in r] for r in rings if len(r) >= 3]
        if rings:
            self.prims.append(dict(t='ha', rings=rings, lay=lay, rgb=rgb, alpha=alpha, borda=borda))

    def hatch_geom(self, g, lay, rgb, alpha=1.0):
        for p in ([g] if g.geom_type == 'Polygon' else [q for q in getattr(g, 'geoms', []) if q.geom_type == 'Polygon']):
            if not p.is_empty:
                self.hatch([list(p.exterior.coords)] + [list(i.coords) for i in p.interiors], lay, rgb, alpha)

    def text(self, x, y, s, h, lay='PRANCHA_TEXTO', rot=0.0, al='ML', bold=False, rgb=None, mask=False, ocupa=True, pad=0.3):
        """al: ML/MC/MR (meio), BL/BC/BR (base), TL/TC/TR (topo)"""
        if s is None or not str(s).strip():          # texto vazio não vira primitiva (nada a desenhar nem a conferir)
            return None
        self.prims.append(dict(t='tx', x=x, y=y, s=s, h=h, lay=lay, rot=rot, al=al, bold=bold, rgb=rgb, mask=mask))
        g = self.caixa(x, y, s, h, rot, al, bold, pad)
        if ocupa:
            self.occ.append(g)
        return g

    def image(self, path, x, y, w, h, lay='SITUACAO'):
        self.prims.append(dict(t='im', path=path, x=x, y=y, w=w, h=h, lay=lay))

    def logo(self, x, y, altura, lay='LOGO'):
        """logo ALTO GEO vetorial (canto inferior esquerdo em x,y)"""
        import json
        L = json.load(open(os.path.join(os.path.dirname(__file__), 'logo_alto_geo.json')))
        s = altura / L['H']
        for nome, rgb in (('ALTO', (46, 46, 46)), ('GEO', (128, 128, 128))):
            rings = [[(x + px * s, y + py * s) for px, py in p['pts']] for p in L['parts'][nome]]
            self.prims.append(dict(t='ha', rings=rings, lay=lay, rgb=rgb, alpha=1.0, evenodd=True))
        return L['W'] * s

    # ------------------------------------------------ geometria de texto e colisão
    @staticmethod
    def caixa(x, y, s, h, rot=0.0, al='ML', bold=False, pad=0.3):
        w = tw(s, h, bold)
        dx = {'L': 0.0, 'C': -w / 2, 'R': -w}[al[1]]
        dy = {'M': -h / 2, 'B': 0.0, 'T': -h}[al[0]]
        g = box(x + dx - pad, y + dy - pad, x + dx + w + pad, y + dy + h + pad)
        return affinity.rotate(g, rot, origin=(x, y)) if rot else g

    def livre(self, g, regiao=None, linhas=True):
        if regiao is not None and not regiao.contains(g):
            return False
        if any(g.intersects(o) for o in self.occ):
            return False
        if linhas and any(g.intersects(l) for l in self.hard):
            return False
        return True

    def ocupar(self, g):
        self.occ.append(g)

    # ------------------------------------------------ saída PDF
    def pdf(self, path, extra_pages=()):
        from reportlab.pdfgen import canvas
        from reportlab.lib.units import mm
        c = canvas.Canvas(path, pagesize=(self.W * mm, self.H * mm))
        for f in (self,) + tuple(extra_pages):
            c.setPageSize((f.W * mm, f.H * mm))
            c.scale(mm, mm)
            f._pdf_page(c)
            c.showPage()
        c.save()

    def _pdf_page(self, c):
        c.setLineCap(1)
        c.setLineJoin(1)
        for p in self.prims:
            aci, rgb, lw, lt = CAMADAS.get(p['lay'], (7, (0, 0, 0), 0.13, None))
            col = [v / 255 for v in (p.get('rgb') or rgb)]
            if p['t'] == 'pl':
                c.setStrokeColorRGB(*[v / 255 for v in (p.get('cor') or rgb)])
                c.setLineWidth(max(p.get('lw', lw), 0.04))
                c.setDash(*([DASH[p.get('lt', lt)]] if p.get('lt', lt) else [[]]))
                pa = c.beginPath()
                pa.moveTo(*p['pts'][0])
                for q in p['pts'][1:]:
                    pa.lineTo(*q)
                if p['closed']:
                    pa.close()
                c.drawPath(pa, stroke=1, fill=0)
                c.setDash([])
            elif p['t'] == 'ci':
                c.setStrokeColorRGB(*[v / 255 for v in (p.get('cor') or rgb)])
                c.setLineWidth(max(lw, 0.04))
                if p['fill']:
                    c.setFillColorRGB(*[v / 255 for v in p['fill']])
                c.circle(p['c'][0], p['c'][1], p['r'], stroke=1, fill=1 if p['fill'] else 0)
            elif p['t'] == 'ha':
                c.saveState()
                c.setFillColorRGB(*[v / 255 for v in p['rgb']])
                if p['alpha'] < 1:
                    c.setFillAlpha(p['alpha'])
                pa = c.beginPath()
                for r in p['rings']:
                    pa.moveTo(*r[0])
                    for q in r[1:]:
                        pa.lineTo(*q)
                    pa.close()
                if p.get('borda'):
                    c.setStrokeColorRGB(*[v / 255 for v in p['rgb']])
                    c.setLineWidth(0.08 if p['borda'] is True else float(p['borda']))
                    c.setDash([])
                c.drawPath(pa, stroke=1 if p.get('borda') else 0, fill=1, fillMode=0 if p.get('evenodd') or len(p['rings']) > 1 else 1)
                c.restoreState()
            elif p['t'] == 'im':
                c.drawImage(ImageReader(p['path']), p['x'], p['y'], p['w'], p['h'])
            elif p['t'] == 'tx':
                fn = 'Arial-Bold' if p['bold'] else 'Arial'
                fs = p['h'] / CAP
                w = pdfmetrics.stringWidth(p['s'], fn, fs)
                dx = {'L': 0.0, 'C': -w / 2, 'R': -w}[p['al'][1]]
                dy = {'M': -p['h'] / 2, 'B': 0.0, 'T': -p['h']}[p['al'][0]]
                c.saveState()
                c.translate(p['x'], p['y'])
                if p['rot']:
                    c.rotate(p['rot'])
                if p['mask']:
                    c.setFillColorRGB(1, 1, 1)
                    m = 0.25
                    c.rect(dx - m, dy - m, w + 2 * m, p['h'] + 2 * m, stroke=0, fill=1)
                c.setFillColorRGB(*col)
                c.setFont(fn, fs)
                c.drawString(dx, dy, p['s'])
                c.restoreState()

    # ------------------------------------------------ saída DXF (coordenadas reais)
    def dxf(self, msp, Xs, Ys, esc, doc):
        """grava na model space: x_mm -> Xs + x*esc"""
        from ezdxf import colors
        from ezdxf.enums import TextEntityAlignment as TA
        X = lambda x: Xs + x * esc
        Y = lambda y: Ys + y * esc
        P = lambda q: (X(q[0]), Y(q[1]))
        for nome, (aci, rgb, lw, lt) in CAMADAS.items():
            if nome not in doc.layers:
                doc.layers.add(nome, color=aci, lineweight=int(round(lw * 100)),
                               linetype={'TRACO_PONTO': 'DASHDOT', 'TRACEJADA': 'DASHED', 'PONTILHADA': 'DOT'}.get(lt, 'Continuous'))
        for p in self.prims:
            lay = p['lay']
            if p['t'] == 'pl':
                at = {'layer': lay}
                if p.get('cor'):
                    at['true_color'] = colors.rgb2int(p['cor'])
                if 'z' in p:
                    at['elevation'] = p['z']
                msp.add_lwpolyline([P(q) for q in p['pts']], close=p['closed'], dxfattribs=at)
            elif p['t'] == 'ci':
                msp.add_circle(P(p['c']), p['r'] * esc, dxfattribs={'layer': lay})
                if p['fill']:
                    h = msp.add_hatch(dxfattribs={'layer': lay})
                    h.set_solid_fill(rgb=p['fill'])
                    h.paths.add_edge_path().add_arc(P(p['c']), p['r'] * esc, 0, 360)
            elif p['t'] == 'ha':
                h = msp.add_hatch(dxfattribs={'layer': lay})
                h.set_solid_fill(rgb=p['rgb'])
                if p['alpha'] < 1:
                    h.transparency = 1 - p['alpha']
                for k, r in enumerate(p['rings']):
                    h.paths.add_polyline_path([P(q) for q in r], is_closed=True, flags=1 if k == 0 else 0)
            elif p['t'] == 'im':
                im = Image_size(p['path'])
                d = doc.add_image_def(filename=os.path.basename(p['path']), size_in_pixel=im)
                msp.add_image(d, insert=P((p['x'], p['y'])), size_in_units=(p['w'] * esc, p['h'] * esc), dxfattribs={'layer': lay})
            elif p['t'] == 'tx':
                at = {'layer': lay, 'style': 'ARIAL_B' if p['bold'] else 'ARIAL', 'rotation': p['rot']}
                if p.get('rgb'):
                    at['true_color'] = colors.rgb2int(p['rgb'])
                if p['mask']:
                    from ezdxf.enums import MTextEntityAlignment as MA
                    am = {'ML': MA.MIDDLE_LEFT, 'MC': MA.MIDDLE_CENTER, 'MR': MA.MIDDLE_RIGHT, 'BL': MA.BOTTOM_LEFT,
                          'BC': MA.BOTTOM_CENTER, 'BR': MA.BOTTOM_RIGHT, 'TL': MA.TOP_LEFT, 'TC': MA.TOP_CENTER, 'TR': MA.TOP_RIGHT}[p['al']]
                    at.update(char_height=p['h'] * esc, insert=P((p['x'], p['y'])), attachment_point=am)
                    e = msp.add_mtext(p['s'], dxfattribs=at)
                    e.set_bg_color(None, scale=1.25)
                else:
                    e = msp.add_text(p['s'], height=p['h'] * esc, dxfattribs=at)
                    ta = {'ML': TA.MIDDLE_LEFT, 'MC': TA.MIDDLE_CENTER, 'MR': TA.MIDDLE_RIGHT, 'BL': TA.BOTTOM_LEFT,
                          'BC': TA.BOTTOM_CENTER, 'BR': TA.BOTTOM_RIGHT, 'TL': TA.TOP_LEFT, 'TC': TA.TOP_CENTER, 'TR': TA.TOP_RIGHT}[p['al']]
                    e.set_placement(P((p['x'], p['y'])), align=ta)


def Image_size(path):
    from PIL import Image
    with Image.open(path) as im:
        return im.size


def salvar_dxf(folhas, path, esc_planta, janelas):
    """folhas lado a lado na model space; a folha 01 fica com a planta em UTM real"""
    import ezdxf
    doc = ezdxf.new('R2018', setup=True)
    doc.units = 6
    doc.header['$INSUNITS'] = 6
    doc.header['$MEASUREMENT'] = 1
    doc.header['$LTSCALE'] = esc_planta
    doc.styles.add('ARIAL', font='arial.ttf')
    doc.styles.add('ARIAL_B', font='arialbd.ttf')
    msp = doc.modelspace()
    for f, (Xs, Ys) in zip(folhas, janelas):
        f.dxf(msp, Xs, Ys, esc_planta, doc)
    doc.layers.add('VIEWPORT', color=8).dxf.plot = 0
    for k, (f, (Xs, Ys)) in enumerate(zip(folhas, janelas)):
        lay = doc.layouts.get('Layout1') if k == 0 else doc.layouts.new(f'FOLHA_{k + 1:02d}')
        lay.page_setup(size=(f.W, f.H), margins=(0, 0, 0, 0), units='mm')
        vp = lay.add_viewport(center=(f.W / 2, f.H / 2), size=(f.W, f.H),
                              view_center_point=(Xs + f.W / 2 * esc_planta, Ys + f.H / 2 * esc_planta), view_height=f.H * esc_planta)
        vp.dxf.layer = 'VIEWPORT'
        lay.dxf_layout.dxf.taborder = k + 1
    doc.layouts.rename('Layout1', 'FOLHA_01')
    Xs, Ys = janelas[0]
    doc.set_modelspace_vport(height=folhas[0].H * esc_planta * 1.05,
                             center=(Xs + folhas[0].W / 2 * esc_planta, Ys + folhas[0].H / 2 * esc_planta))
    doc.saveas(path)
    return doc
