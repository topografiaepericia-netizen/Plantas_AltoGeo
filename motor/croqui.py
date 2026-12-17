"""Croqui de localização para o laudo: imagem de fundo (mapa de ruas ou satélite da Esri) com o ponto do imóvel,
os dados de mercado numerados, norte e escala. Sem internet, sai o croqui vetorial (pontos, norte e escala)."""
import io
import math
import urllib.request

from PIL import Image, ImageDraw, ImageFont

FONTES = {'ruas': ('https://server.arcgisonline.com/ArcGIS/rest/services/World_Street_Map/MapServer/tile/{z}/{y}/{x}',
                   'Mapa: Esri, HERE, Garmin, © colaboradores OpenStreetMap'),
          'satelite': ('https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}',
                       'Imagem: Esri, Maxar, Earthstar Geographics')}
ROTULOS = 'https://server.arcgisonline.com/ArcGIS/rest/services/Reference/World_Transportation/MapServer/tile/{z}/{y}/{x}'
TS = 256


def _fonte(t):
    for p in ('/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf', '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf'):
        try:
            return ImageFont.truetype(p, t)
        except OSError:
            pass
    return ImageFont.load_default()


def _px(lat, lon, z):
    n = 2 ** z * TS
    x = (lon + 180) / 360 * n
    la = math.radians(lat)
    y = (1 - math.log(math.tan(la) + 1 / math.cos(la)) / math.pi) / 2 * n
    return x, y


def _m_por_px(lat, z):
    return 156543.03392 * math.cos(math.radians(lat)) / 2 ** z


def _baixar(url):
    req = urllib.request.Request(url, headers={'User-Agent': 'Geoprancha/1.0 (laudo de avaliacao)'})
    with urllib.request.urlopen(req, timeout=8) as r:
        return Image.open(io.BytesIO(r.read())).convert('RGBA')


def croqui(lat, lon, saida, largura_m, pontos=(), fundo='ruas', w=1600, h=1000, titulo='', aneis=()):
    """pontos: [(rótulo, lat, lon)] extras (dados de mercado); aneis: [(rótulo, [(lat, lon), ...])] perímetros em vermelho
    (sem o marcador do avaliando). Devolve (caminho, usou_fundo, falta)."""
    lats = [lat] + [p[1] for p in pontos] + [v[0] for _, a in aneis for v in a]
    lons = [lon] + [p[2] for p in pontos] + [v[1] for _, a in aneis for v in a]
    clat, clon = (min(lats) + max(lats)) / 2, (min(lons) + max(lons)) / 2
    # zoom contínuo: o maior que mostra a largura pedida e deixa todos os pontos na área central (72 % × 56 %, fora do título, legenda, norte e escala);
    # os ladrilhos vêm no zoom inteiro acima e a imagem é reduzida para o tamanho final
    xs0 = [_px(a, b, 0) for a, b in zip(lats, lons)]
    sx0 = max(p[0] for p in xs0) - min(p[0] for p in xs0)
    sy0 = max(p[1] for p in xs0) - min(p[1] for p in xs0)
    lim = [20.0 if aneis else 19.0, math.log2(w * _m_por_px(clat, 0) / max(largura_m, 1))]   # perímetro: até 2× de ampliação dos ladrilhos z19
    if sx0 > 0:
        lim.append(math.log2(w * 0.72 / sx0))
    if sy0 > 0:
        lim.append(math.log2(h * 0.56 / sy0))
    zc = max(3.0, min(lim))
    z = min(19, math.ceil(zc - 1e-9))
    f = 2 ** (z - zc)                                    # fator de redução (1 a 2)
    W2, H2 = int(round(w * f)), int(round(h * f))
    cx, cy = _px(clat, clon, z)
    ox, oy = cx - W2 / 2, cy - H2 / 2 - 22 * f          # centro um pouco abaixo: em cima ficam título e legenda
    img = Image.new('RGBA', (W2, H2), (244, 246, 245, 255))
    usou = False
    url, cred = FONTES.get(fundo, FONTES['ruas'])
    try:
        tx0, ty0, tx1, ty1 = int(ox // TS), int(oy // TS), int((ox + W2) // TS), int((oy + H2) // TS)
        if (tx1 - tx0 + 1) * (ty1 - ty0 + 1) > 140:
            raise RuntimeError('muitos ladrilhos')
        from concurrent.futures import ThreadPoolExecutor
        pos = [(tx, ty) for tx in range(tx0, tx1 + 1) for ty in range(ty0, ty1 + 1)]

        def _rot(p):                                     # nomes das ruas por cima do satélite (opcional)
            try:
                return _baixar(ROTULOS.format(z=z, x=p[0], y=p[1]))
            except Exception:                            # noqa: BLE001
                return None
        with ThreadPoolExecutor(8) as ex:               # ladrilhos em paralelo
            base = list(ex.map(lambda p: _baixar(url.format(z=z, x=p[0], y=p[1])), pos))
            rots = list(ex.map(_rot, pos)) if fundo == 'satelite' else [None] * len(pos)
        for (tx, ty), t, r in zip(pos, base, rots):
            img.alpha_composite(t, (int(tx * TS - ox), int(ty * TS - oy)))
            if r is not None:
                img.alpha_composite(r, (int(tx * TS - ox), int(ty * TS - oy)))
        img = img.resize((w, h), Image.LANCZOS)
        usou = True
    except Exception:                                    # noqa: BLE001
        img = Image.new('RGBA', (w, h), (250, 250, 250, 255))
        d = ImageDraw.Draw(img)
        for gx in range(0, w, 100):
            d.line([(gx, 0), (gx, h)], fill=(232, 232, 232), width=1)
        for gy in range(0, h, 100):
            d.line([(0, gy), (w, gy)], fill=(232, 232, 232), width=1)
        cred = 'Croqui sem imagem de fundo (mapa indisponível no momento da geração)'

    def proj(a, b):                                      # lat/lon → pixel da imagem final
        x_, y_ = _px(a, b, z)
        return (x_ - ox) / f, (y_ - oy) / f
    if aneis:                                           # perímetros: contorno vermelho, preenchimento leve
        camada = Image.new('RGBA', img.size, (0, 0, 0, 0))
        dc = ImageDraw.Draw(camada)
        for _, a in aneis:
            xy = [proj(*v) for v in a]
            dc.polygon(xy, fill=(230, 0, 0, 45))
            dc.line(xy + [xy[0]], fill=(230, 0, 0, 255), width=4, joint='curve')
        img.alpha_composite(camada)
    d = ImageDraw.Draw(img)
    f_peq, f_med, f_gr, f_cr = _fonte(27), _fonte(30), _fonte(32), _fonte(19)
    M = 52                                              # margem interna dos quadros (nada encostado no canto)
    ocup = []                                           # retângulos já ocupados (x0, y0, x1, y1)
    linhas = []                                         # linhas de chamada já desenhadas

    def corta(a, b, c, e):
        def o(p, q, r):
            return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
        return (o(a, b, c) * o(a, b, e) < 0) and (o(c, e, a) * o(c, e, b) < 0)

    def livre(r, folga=6):
        return all(r[2] + folga <= o[0] or r[0] - folga >= o[2] or r[3] + folga <= o[1] or r[1] - folga >= o[3] for o in ocup) \
            and r[0] >= 4 and r[1] >= 4 and r[2] <= w - 4 and r[3] <= h - 4

    def cruza(p0, p1, r):
        """o segmento p0–p1 atravessa o retângulo r?"""
        for k in range(1, 20):
            t = k / 20
            x_, y_ = p0[0] + (p1[0] - p0[0]) * t, p0[1] + (p1[1] - p0[1]) * t
            if r[0] - 3 <= x_ <= r[2] + 3 and r[1] - 3 <= y_ <= r[3] + 3:
                return True
        return False

    def caixa(r, alfa=230):
        d.rounded_rectangle(r, radius=8, fill=(255, 255, 255, alfa), outline=(150, 150, 150), width=1)
        ocup.append(r)
    # ---- quadros fixos: título (alto à esquerda), norte (alto à direita), escala (baixo à esquerda), crédito (baixo à direita)
    if titulo:
        tw = d.textlength(titulo, font=f_gr)
        caixa((M, M, M + tw + 28, M + 48))
        d.text((M + 14, M + 9), titulo, font=f_gr, fill=(20, 20, 20))
    nb = (w - M - 74, M, w - M, M + 112)
    caixa(nb)
    ncx = (nb[0] + nb[2]) / 2
    d.text((ncx - d.textlength('N', font=f_med) / 2, nb[1] + 8), 'N', font=f_med, fill=(20, 20, 20))
    d.polygon([(ncx, nb[1] + 42), (ncx - 15, nb[3] - 14), (ncx, nb[3] - 26)], fill=(20, 20, 20))
    d.polygon([(ncx, nb[1] + 42), (ncx + 15, nb[3] - 14), (ncx, nb[3] - 26)], fill=(255, 255, 255), outline=(20, 20, 20))
    mpp = _m_por_px(clat, z) * f
    alvo = w * 0.2 * mpp
    passo = 10 ** int(math.floor(math.log10(alvo)))
    comp = next(k * passo for k in (5, 2, 1) if k * passo <= alvo)
    L = comp / mpp
    txt = f'{comp / 1000:g} km' if comp >= 1000 else f'{comp:g} m'
    tl = d.textlength(txt, font=f_peq)
    eb = (M, h - M - 76, M + L + max(tl / 2, 12) + 34, h - M)
    caixa(eb)
    sx, sy = M + 18, h - M - 26
    d.rectangle([sx, sy, sx + L / 2, sy + 10], fill=(20, 20, 20))
    d.rectangle([sx + L / 2, sy, sx + L, sy + 10], fill=(255, 255, 255), outline=(20, 20, 20), width=2)
    d.text((sx - 5, sy - 32), '0', font=f_peq, fill=(20, 20, 20))
    d.text((sx + L - tl / 2, sy - 32), txt, font=f_peq, fill=(20, 20, 20))
    cw = d.textlength(cred, font=f_cr)
    cb = (w - M - cw - 20, h - M - 30, w - M, h - M)
    if cb[0] < eb[2] + 10:                              # crédito longo: sobe acima da escala
        cb = (w - M - cw - 20, eb[1] - 40, w - M, eb[1] - 10)
    caixa(cb, 210)
    d.text((cb[0] + 10, cb[1] + 6), cred, font=f_cr, fill=(60, 60, 60))
    # ---- pontos: primeiro todos os símbolos, depois os rótulos onde não encostam em nada
    alvos = [(p[0], *proj(p[1], p[2])) for p in pontos]
    pav = proj(lat, lon)
    lg = None
    if alvos:                                           # legenda dos símbolos, abaixo do título
        y0 = (M + 60) if titulo else M
        lg = (M, y0, M + 420, y0 + 88)
        caixa(lg)
        d.ellipse([M + 16, y0 + 12, M + 44, y0 + 40], fill=(31, 63, 191), outline=(255, 255, 255), width=2)
        d.text((M + 56, y0 + 10), 'Dado de mercado (nº da tabela)', font=f_cr, fill=(20, 20, 20))
        d.ellipse([M + 14, y0 + 50, M + 46, y0 + 82], outline=(196, 0, 0), width=4)
        d.ellipse([M + 23, y0 + 59, M + 37, y0 + 73], fill=(196, 0, 0))
        d.text((M + 56, y0 + 54), 'Imóvel avaliando', font=f_cr, fill=(20, 20, 20))
    def rotular(rot, x, y, raio, fonte, cor_txt):
        tw = d.textlength(rot, font=fonte)
        th = fonte.size + 8
        for dist in (raio + 8, raio + 30, raio + 60, raio + 95, raio + 135, raio + 180, raio + 230, raio + 290):
            for ang in (0, 180, -90, 90, -45, 45, -135, 135, -22, 22, -158, 158, -68, 68, -112, 112):
                a = math.radians(ang)
                cx_, cy_ = x + math.cos(a) * dist, y + math.sin(a) * dist
                if ang == 0:
                    r = (cx_, cy_ - th / 2, cx_ + tw + 14, cy_ + th / 2)
                elif ang == 180:
                    r = (cx_ - tw - 14, cy_ - th / 2, cx_, cy_ + th / 2)
                elif ang in (-90, 90):
                    r = (cx_ - tw / 2 - 7, cy_ - th if ang == -90 else cy_, cx_ + tw / 2 + 7, cy_ if ang == -90 else cy_ + th)
                else:
                    r = (cx_ if math.cos(a) > 0 else cx_ - tw - 14, cy_ - th if math.sin(a) < 0 else cy_,
                         cx_ + tw + 14 if math.cos(a) > 0 else cx_, cy_ if math.sin(a) < 0 else cy_ + th)
                if livre(r) and not any(cruza(l0, l1, r) for l0, l1 in linhas):
                    bx = min(max(x, r[0]), r[2]); by = min(max(y, r[1]), r[3])
                    if dist > raio + 8:                 # longe do ponto: a chamada não pode atravessar outro rótulo ou ponto
                        ini = (x + (bx - x) * raio / max(math.hypot(bx - x, by - y), 1), y + (by - y) * raio / max(math.hypot(bx - x, by - y), 1))
                        if any(cruza(ini, (bx, by), o) for o in ocup if not (o[0] <= x <= o[2] and o[1] <= y <= o[3])):
                            continue
                        if any(corta(ini, (bx, by), l0, l1) for l0, l1 in linhas):
                            continue
                        if any(cruza(l0, l1, r) for l0, l1 in linhas):
                            continue
                        d.line([ini, (bx, by)], fill=(60, 60, 60), width=2)
                        linhas.append((ini, (bx, by)))
                    d.rounded_rectangle(r, radius=5, fill=(255, 255, 255, 235), outline=(170, 170, 170), width=1)
                    d.text((r[0] + 7, r[1] + 3), rot, font=fonte, fill=cor_txt)
                    ocup.append(r)
                    return True
        return False
    f_num = _fonte(20)
    if aneis:                                           # croqui do perímetro: nome de cada área (só quando há mais de uma)
        falta = []
        for rot, a in aneis if len(aneis) > 1 else ():
            xy = [proj(*v) for v in a]
            cx_, cy_ = sum(p[0] for p in xy) / len(xy), sum(p[1] for p in xy) / len(xy)
            if not rotular(rot, cx_, cy_, 6, f_cr, (150, 0, 0)):
                falta.append(rot)
        d.rectangle([0, 0, w - 1, h - 1], outline=(120, 120, 120), width=2)
        img.convert('RGB').save(saida, quality=90)
        return saida, usou, falta
    ocup.append((pav[0] - 28, pav[1] - 28, pav[0] + 28, pav[1] + 28))
    exatos = [(x - 18, y - 18, x + 18, y + 18) for _, x, y in alvos]
    ocup.extend(exatos)                                 # o rótulo do avaliando não cobre nenhum dado de mercado
    falta = [] if rotular('Imóvel avaliando', pav[0], pav[1], 28, f_med, (150, 0, 0)) else ['Imóvel avaliando']
    for r_ in exatos:
        ocup.remove(r_)
    # marcadores que se sobrepõem são afastados em espiral; um traço fino liga o número ao ponto exato
    ocup_av = (pav[0] - 30, pav[1] - 30, pav[0] + 30, pav[1] + 30)
    postos = []

    def dseg(px_, py_, a, b):
        vx, vy = b[0] - a[0], b[1] - a[1]
        t = max(0, min(1, ((px_ - a[0]) * vx + (py_ - a[1]) * vy) / ((vx * vx + vy * vy) or 1)))
        return math.hypot(px_ - a[0] - t * vx, py_ - a[1] - t * vy)

    def sobrepoe(x, y, rr, ox_=None, oy_=None):
        r = (x - rr - 3, y - rr - 3, x + rr + 3, y + rr + 3)
        if any(dseg(x, y, a, b) < rr + 4 for a, b in linhas):
            return True
        if ox_ is not None and any(corta((ox_, oy_), (x, y), a, b) for a, b in linhas):
            return True
        if ox_ is not None and any(dseg(px_, py_, (ox_, oy_), (x, y)) < pr + 3 for px_, py_, pr in postos
                                   if math.hypot(px_ - ox_, py_ - oy_) > pr + 4):
            return True
        if not (r[2] <= ocup_av[0] or r[0] >= ocup_av[2] or r[3] <= ocup_av[1] or r[1] >= ocup_av[3]):
            return True
        return any(math.hypot(x - px_, y - py_) < rr + pr + 4 for px_, py_, pr in postos) or not livre(r, 2)
    desenhos = []
    for rot, x, y in sorted(alvos, key=lambda a: math.hypot(a[1] - pav[0], a[2] - pav[1]), reverse=True):
        rr = max(17, d.textlength(rot, font=f_num) / 2 + 7)
        mx, my = x, y
        if sobrepoe(x, y, rr):
            ang0 = math.atan2(y - pav[1], x - pav[0]) if (x, y) != pav else 0.0
            achou = False
            for k in range(1, 70):
                dist = 10 + k * 9
                for da in (0, 0.35, -0.35, 0.7, -0.7, 1.05, -1.05, 1.4, -1.4, 1.75, -1.75, 2.1, -2.1, 2.6, -2.6, 3.14):
                    cx_, cy_ = x + math.cos(ang0 + da) * dist, y + math.sin(ang0 + da) * dist
                    if not sobrepoe(cx_, cy_, rr, x, y):
                        mx, my, achou = cx_, cy_, True
                        break
                if achou:
                    break
        postos.append((mx, my, rr))
        ocup.append((mx - rr, my - rr, mx + rr, my + rr))
        if (mx, my) != (x, y):
            linhas.append(((x, y), (mx, my)))
        desenhos.append((rot, x, y, mx, my, rr))
    for rot, x, y, mx, my, rr in desenhos:
        if (mx, my) != (x, y):
            d.line([(x, y), (mx, my)], fill=(31, 63, 191), width=2)
            d.ellipse([x - 4, y - 4, x + 4, y + 4], fill=(31, 63, 191))
    for rot, x, y, mx, my, rr in desenhos:
        d.ellipse([mx - rr, my - rr, mx + rr, my + rr], fill=(31, 63, 191), outline=(255, 255, 255), width=3)
        d.text((mx - d.textlength(rot, font=f_num) / 2, my - 12), rot, font=f_num, fill=(255, 255, 255))
    d.ellipse([pav[0] - 26, pav[1] - 26, pav[0] + 26, pav[1] + 26], outline=(196, 0, 0), width=5)
    d.ellipse([pav[0] - 13, pav[1] - 13, pav[0] + 13, pav[1] + 13], fill=(196, 0, 0), outline=(255, 255, 255), width=3)
    ocup.append((pav[0] - 28, pav[1] - 28, pav[0] + 28, pav[1] + 28))

    if lg and any((mx, my) != (x, y) for _, x, y, mx, my, _ in desenhos):
        d.text((M + 56, lg[1] + 32), '(traço = posição exata)', font=_fonte(15), fill=(80, 80, 80))
    d.rectangle([0, 0, w - 1, h - 1], outline=(120, 120, 120), width=2)
    img.convert('RGB').save(saida, quality=90)
    return saida, usou, falta


def croquis_laudo(cfg, pasta):
    """dois croquis: localização regional (ruas) e situação aproximada (satélite); mais um com os dados de mercado"""
    import os
    im = cfg.get('imovel') or {}
    if im.get('lat') is None or im.get('lon') is None:
        return []
    lat, lon = float(im['lat']), float(im['lon'])
    rural = cfg.get('tipo') == 'rural'
    out = []
    c1, *_ = croqui(lat, lon, os.path.join(pasta, 'croqui_localizacao.jpg'), 12000 if rural else 2500, fundo='ruas', titulo='Croqui de localização')
    out.append((c1, 'Croqui de localização do imóvel na região'))
    c2, *_ = croqui(lat, lon, os.path.join(pasta, 'croqui_situacao.jpg'), 1500 if rural else 300, fundo='satelite', titulo='Situação')
    out.append((c2, 'Situação do imóvel (imagem de satélite)'))
    pts = [(str(a.get('id')), float(a['lat']), float(a['lon'])) for a in cfg.get('amostras', [])
           if a.get('lat') not in (None, '') and a.get('lon') not in (None, '') and not a.get('excluir')]
    if pts:
        c3, _, falta = croqui(lat, lon, os.path.join(pasta, 'croqui_amostras.jpg'), 300, pontos=pts, fundo='ruas', titulo='Dados de mercado')
        cfg['_mapa'] = c3
        if falta:
            cfg.setdefault('_avisos', []).append('Croqui dos dados de mercado: sem espaço livre para o rótulo do imóvel avaliando.')
    return out


def situacao_perimetro(lados, saida, proporcao=1.6, rural=False, px=1400):
    """Planta de Situação e Localização automática: satélite (Esri World Imagery) + nomes das ruas,
    perímetro em vermelho, norte e escala gráfica. lados: lista com 'lat'/'lon' de cada vértice.
    Devolve o caminho da imagem ou None se o satélite não carregou (aí fica a pendência na prancha)."""
    ring = [(l['lat'], l['lon']) for l in lados if l.get('lat') is not None and l.get('lon') is not None]
    if len(ring) < 3:
        return None
    clat = sum(a for a, _ in ring) / len(ring)
    clon = sum(b for _, b in ring) / len(ring)
    k = 111320.0
    ext = max((max(a for a, _ in ring) - min(a for a, _ in ring)) * k,
              (max(b for _, b in ring) - min(b for _, b in ring)) * k * math.cos(math.radians(clat)))
    largura = max(ext * (3.0 if rural else 4.0), 800.0 if rural else 200.0)   # perímetro afastado, com as ruas do entorno
    w = int(px)
    h = max(400, int(px / max(proporcao, 0.3)))
    try:
        cam, usou, _ = croqui(clat, clon, saida, largura, (), 'satelite', w, h, '', [('', ring)])
    except Exception:                                   # noqa: BLE001 - sem imagem, a prancha mostra a pendência
        return None
    return cam if usou else None

