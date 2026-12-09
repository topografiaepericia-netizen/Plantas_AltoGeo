"""Planta de Situação e Localização a partir da imagem do Google Earth.

Fluxo (como o agrimensor faz hoje, sem baixar imagem de servidor nenhum):
  1. gerar_kml_perimetro(): o sistema gera o KML/KMZ do perímetro, só a linha vermelha, sem texto.
  2. O agrimensor abre o KMZ no Google Earth Pro, enquadra e salva a imagem (Arquivo > Salvar > Salvar imagem).
  3. georreferenciar(): o sistema acha o polígono vermelho na imagem e casa os cantos com os vértices
     do levantamento -> a imagem passa a ter coordenadas UTM (escala, rotação e posição).
  4. montar_painel(): recorta centrado no lote, redesenha o lote pelas coordenadas, escreve os nomes
     das ruas sobre o eixo de cada rua, marca a esquina e a distância, e põe o NQ na direção certa.
"""
import itertools, math, zipfile
import numpy as np
import cv2
from pyproj import Transformer
from PIL import Image, ImageDraw, ImageFont

FONTE = '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf'


# ------------------------------------------------------------------ 1. KML do perímetro

def gerar_kml_perimetro(vertices, saida, nome='Perímetro', epsg=31982):
    """vertices: [(nome, E, N), ...] em ordem. Gera .kml ou .kmz (pela extensão) com a linha vermelha, sem preenchimento."""
    tr = Transformer.from_crs(epsg, 4674, always_xy=True)
    ll = [tr.transform(E, N) for _, E, N in vertices]
    ll.append(ll[0])
    coords = ' '.join(f'{lon:.10f},{lat:.10f},0' for lon, lat in ll)
    kml = f'''<?xml version="1.0" encoding="UTF-8"?>
<kml xmlns="http://www.opengis.net/kml/2.2"><Document>
<name>{nome}</name>
<Style id="perimetro"><LineStyle><color>ff0000ff</color><width>3</width></LineStyle><PolyStyle><fill>0</fill></PolyStyle></Style>
<Placemark><name>{nome}</name><styleUrl>#perimetro</styleUrl>
<Polygon><tessellate>1</tessellate><outerBoundaryIs><LinearRing><coordinates>{coords}</coordinates></LinearRing></outerBoundaryIs></Polygon>
</Placemark></Document></kml>'''
    if saida.lower().endswith('.kmz'):
        with zipfile.ZipFile(saida, 'w', zipfile.ZIP_DEFLATED) as z:
            z.writestr('doc.kml', kml)
    else:
        open(saida, 'w', encoding='utf-8').write(kml)
    return saida


# ------------------------------------------------------------------ 2. achar o polígono vermelho

def mascara_vermelho(img_rgb):
    hsv = cv2.cvtColor(img_rgb, cv2.COLOR_RGB2HSV)
    m1 = cv2.inRange(hsv, (0, 120, 110), (10, 255, 255))
    m2 = cv2.inRange(hsv, (170, 120, 110), (180, 255, 255))
    return cv2.morphologyEx(m1 | m2, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))


def cantos_vermelhos(img_rgb, n):
    """Polígono vermelho com n cantos (o maior contorno vermelho fechado da imagem)."""
    m = mascara_vermelho(img_rgb)
    cs, _ = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    if not cs:
        raise ValueError('Nenhuma linha vermelha encontrada na imagem. Salve a imagem com o KMZ do perímetro ligado.')
    c = max(cs, key=cv2.contourArea)
    peri = cv2.arcLength(c, True)
    for f in np.linspace(0.002, 0.08, 80):          # aproxima até sobrarem n cantos
        ap = cv2.approxPolyDP(c, f * peri, True)
        if len(ap) == n:
            return ap[:, 0, :].astype(float)
    raise ValueError(f'O polígono vermelho na imagem não tem {n} cantos nítidos. Confira o enquadramento.')


# ------------------------------------------------------------------ 3. georreferenciar

def _similaridade(src, dst):
    """Transformação de similaridade (escala, rotação, translação; com reflexão do eixo Y da imagem) src->dst por mínimos quadrados."""
    A, b = [], []
    for (x, y), (u, v) in zip(src, dst):
        A += [[x, -y, 1, 0], [y, x, 0, 1]]
        b += [u, v]
    p, *_ = np.linalg.lstsq(np.array(A), np.array(b), rcond=None)
    a, bb, tx, ty = p
    M = np.array([[a, -bb, tx], [bb, a, ty]])
    res = np.hypot(*(np.c_[src, np.ones(len(src))] @ M.T - dst).T)
    return M, res


def georreferenciar(img_rgb, vertices):
    """vertices: [(nome, E, N)]. Devolve dict com a transformação UTM->pixel e a conferência dos cantos."""
    utm = np.array([[E, -N] for _, E, N in vertices])      # N invertido: pixel cresce para baixo
    px = cantos_vermelhos(img_rgb, len(vertices))
    melhor = None
    for k in range(len(px)):                                # casa os cantos em todas as ordens cíclicas e nos dois sentidos
        for ordem in (px, px[::-1]):
            cand = np.roll(ordem, k, axis=0)
            M, res = _similaridade(utm, cand)
            if melhor is None or res.max() < melhor[1].max():
                melhor = (M, res, cand)
    M, res, cand = melhor
    esc = math.hypot(M[0, 0], M[1, 0])                      # pixels por metro
    rot = math.degrees(math.atan2(M[1, 0], M[0, 0]))        # giro da imagem em relação à quadrícula
    erro_m = float(res.max() / esc)
    return {'M': M, 'px_por_m': esc, 'rotacao': rot, 'erro_max_m': erro_m,
            'cantos': [(v[0], tuple(c)) for v, c in zip(vertices, cand)]}


def utm2px(geo, E, N):
    return geo['M'] @ np.array([E, -N, 1.0])


# ------------------------------------------------------------------ 4. painel

def _texto_girado(img, txt, cx, cy, ang, tam, cor=(255, 255, 255), contorno=(25, 25, 25)):
    f = ImageFont.truetype(FONTE, tam)
    bb = f.getbbox(txt); w, h = bb[2] - bb[0], bb[3] - bb[1]
    t = Image.new('RGBA', (w + 40, h + 40), (0, 0, 0, 0))
    ImageDraw.Draw(t).text((20 - bb[0], 20 - bb[1]), txt, font=f, fill=cor + (255,), stroke_width=max(2, tam // 9), stroke_fill=contorno + (255,))
    t = t.rotate(ang, resample=Image.BICUBIC, expand=True)
    img.paste(t, (int(cx - t.width / 2), int(cy - t.height / 2)), t)


def _angulo_leitura(p, q):
    a = -math.degrees(math.atan2(q[1] - p[1], q[0] - p[0]))
    if a > 90: a -= 180
    if a < -90: a += 180
    return a


def montar_painel(img_rgb, geo, vertices, saida, largura_m=None, proporcao=2.0, ruas=(), esquina=None, px_saida=2400):
    """ruas: [{'nome': 'SERVIDÃO ...', 'eixo': [(E,N), (E,N), ...]}]  (eixo da rua em UTM, do levantamento ou desenhado)
    esquina: {'ponto': (E,N), 'de': (E,N) do V01, 'texto': '96,86 m até a esquina'}
    Enquadramento: afastado (padrão ALTO GEO: ver bem onde o imóvel fica na região), incluindo a esquina,
    e sempre dentro da área coberta pela imagem (nunca canto em branco)."""
    from shapely.geometry import Polygon, box
    Ev = [v[1] for v in vertices]; Nv = [v[2] for v in vertices]
    E0, N0 = float(np.mean(Ev)), float(np.mean(Nv))
    tam_lote = max(max(Ev) - min(Ev), max(Nv) - min(Nv))
    if largura_m is None:
        largura_m = max(12 * tam_lote, 250.0)
    if esquina:   # centro entre o lote e a esquina; quadro com folga para os dois
        Ee, Ne = esquina['ponto']
        largura_m = max(largura_m, abs(Ee - E0) * 1.5, abs(Ne - N0) * 1.5 * proporcao)
        E0, N0 = (E0 + Ee) / 2, (N0 + Ne) / 2
    # área coberta pela imagem, em UTM
    Mi = np.linalg.inv(np.vstack([geo['M'], [0, 0, 1]]))
    h_, w_ = img_rgb.shape[:2]
    cob = Polygon([tuple((Mi @ [x, y, 1])[:2] * [1, -1]) for x, y in ((0, 0), (w_, 0), (w_, h_), (0, h_))]).buffer(-1.0)
    while True:
        alt = largura_m / proporcao
        if cob.contains(box(E0 - largura_m / 2, N0 - alt / 2, E0 + largura_m / 2, N0 + alt / 2)) or largura_m < 3 * tam_lote:
            break
        largura_m *= 0.97
    # recorte alinhado à quadrícula (norte para cima): reamostra a imagem num grid UTM regular
    altura_m = largura_m / proporcao
    W = px_saida; H = int(round(px_saida / proporcao)); s = W / largura_m
    xs = E0 - largura_m / 2 + (np.arange(W) + 0.5) / s
    ys = N0 + altura_m / 2 - (np.arange(H) + 0.5) / s
    EE, NN = np.meshgrid(xs, ys)
    M = geo['M']
    mapx = (M[0, 0] * EE + M[0, 1] * (-NN) + M[0, 2]).astype(np.float32)
    mapy = (M[1, 0] * EE + M[1, 1] * (-NN) + M[1, 2]).astype(np.float32)
    rec = cv2.remap(img_rgb, mapx, mapy, cv2.INTER_LANCZOS4, borderMode=cv2.BORDER_CONSTANT, borderValue=(255, 255, 255))
    # apaga o vermelho antigo do Google Earth (o lote é redesenhado exatamente pelas coordenadas)
    m = cv2.dilate(mascara_vermelho(rec), np.ones((7, 7), np.uint8))
    rec = cv2.inpaint(rec, m, 5, cv2.INPAINT_TELEA)
    P = lambda E, N: ((E - (E0 - largura_m / 2)) * s, (N0 + altura_m / 2 - N) * s)
    if ruas:
        faixa = np.zeros(rec.shape[:2], np.uint8)
        for r_ in ruas:
            pts = np.array([P(*q) for q in r_['eixo']], np.int32)
            cv2.polylines(faixa, [pts], False, 255, int(r_.get('largura_m', 9.0) * s))
        hsv = cv2.cvtColor(rec, cv2.COLOR_RGB2HSV)
        letra = ((hsv[..., 2] > 185) & (hsv[..., 1] < 45)).astype(np.uint8) * 255 & faixa
        letra = cv2.dilate(letra, np.ones((13, 13), np.uint8))           # pega também o contorno escuro das letras do Google
        rec = cv2.inpaint(rec, letra, 6, cv2.INPAINT_TELEA)
    img = Image.fromarray(rec); dr = ImageDraw.Draw(img)
    P = lambda E, N: ((E - (E0 - largura_m / 2)) * s, (N0 + altura_m / 2 - N) * s)
    lote = [P(E, N) for _, E, N in vertices]
    cam = Image.new('RGBA', img.size, (0, 0, 0, 0))
    ImageDraw.Draw(cam).polygon(lote, fill=(230, 30, 30, 102))            # preenchimento vermelho ~40%
    img = Image.alpha_composite(img.convert('RGBA'), cam).convert('RGB'); dr = ImageDraw.Draw(img)
    dr.line(lote + [lote[0]], fill=(230, 30, 30), width=max(4, int(W / 600)), joint='curve')
    tam = max(18, int(H * 0.04))
    for r_ in ruas:
        pts = [P(*q) for q in r_['eixo']]
        # trecho mais longo dentro do quadro para o nome
        dentro = [(a, b) for a, b in zip(pts, pts[1:]) if 0 < a[0] < W and 0 < b[0] < W and 0 < a[1] < H and 0 < b[1] < H]
        if not dentro:
            continue
        if esquina:   # evita o trecho onde vai o texto da distância até a esquina
            pe_ = P(*esquina['ponto']); pv_ = P(*esquina['de'])
            alvo = (pe_[0] + (pv_[0] - pe_[0]) * 0.30, pe_[1] + (pv_[1] - pe_[1]) * 0.30)
            dentro = [ab for ab in dentro if math.dist(((ab[0][0] + ab[1][0]) / 2, (ab[0][1] + ab[1][1]) / 2), alvo) > W * 0.22] or dentro
        a, b = max(dentro, key=lambda ab: math.dist(*ab))
        _texto_girado(img, r_['nome'], (a[0] + b[0]) / 2, (a[1] + b[1]) / 2, _angulo_leitura(a, b), tam)
    if esquina:
        pe, pv = P(*esquina['ponto']), P(*esquina['de'])
        dr.line([pe, pv], fill=(255, 255, 255), width=3)
        dr.ellipse([pe[0] - 8, pe[1] - 8, pe[0] + 8, pe[1] + 8], fill=(255, 255, 255), outline=(25, 25, 25), width=3)
        ang = _angulo_leitura(pe, pv)
        n = np.array([math.sin(math.radians(ang)), math.cos(math.radians(ang))]) * -tam * 0.9
        meio = np.array(pe) + (np.array(pv) - np.array(pe)) * 0.30
        _texto_girado(img, esquina['texto'], *(meio + n), ang, int(tam * 0.75))
        _texto_girado(img, 'ESQUINA', *(np.array(pe) - n * 1.1), ang, int(tam * 0.7))   # do outro lado da linha
    # NQ (o recorte já está alinhado à quadrícula: norte para cima)
    x, y = W - tam * 3.0, tam * 2.0                       # afastada do canto e do topo
    dr.polygon([(x, y), (x - tam * 0.45, y + tam * 1.4), (x + tam * 0.45, y + tam * 1.4)], fill=(255, 255, 255), outline=(25, 25, 25))
    _texto_girado(img, 'NQ', x, y + tam * 2.1, 0, int(tam * 0.7))
    img.save(saida)
    return saida
