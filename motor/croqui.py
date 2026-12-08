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


def croqui(lat, lon, saida, largura_m, pontos=(), fundo='ruas', w=1600, h=1000, titulo=''):
    """pontos: [(rótulo, lat, lon)] extras (dados de mercado). Devolve (caminho, usou_fundo)."""
    lats = [lat] + [p[1] for p in pontos]
    lons = [lon] + [p[2] for p in pontos]
    clat, clon = (min(lats) + max(lats)) / 2, (min(lons) + max(lons)) / 2
    # zoom: o maior entre a largura pedida e o necessário para caber todos os pontos (com margem)
    z = 19
    while z > 3:
        x0, y0 = _px(clat, clon, z)
        xs = [_px(a, b, z)[0] for a, b in zip(lats, lons)]
        ys = [_px(a, b, z)[1] for a, b in zip(lats, lons)]
        cabe = (max(xs) - min(xs)) < w * 0.85 and (max(ys) - min(ys)) < h * 0.85
        if cabe and w * _m_por_px(clat, z) >= largura_m:
            break
        z -= 1
    cx, cy = _px(clat, clon, z)
    ox, oy = cx - w / 2, cy - h / 2
    img = Image.new('RGBA', (w, h), (244, 246, 245, 255))
    usou = False
    url, cred = FONTES.get(fundo, FONTES['ruas'])
    try:
        tx0, ty0, tx1, ty1 = int(ox // TS), int(oy // TS), int((ox + w) // TS), int((oy + h) // TS)
        if (tx1 - tx0 + 1) * (ty1 - ty0 + 1) > 48:
            raise RuntimeError('muitos ladrilhos')
        for tx in range(tx0, tx1 + 1):
            for ty in range(ty0, ty1 + 1):
                t = _baixar(url.format(z=z, x=tx, y=ty))
                img.alpha_composite(t, (int(tx * TS - ox), int(ty * TS - oy)))
                if fundo == 'satelite':
                    try:
                        img.alpha_composite(_baixar(ROTULOS.format(z=z, x=tx, y=ty)), (int(tx * TS - ox), int(ty * TS - oy)))
                    except Exception:                    # noqa: BLE001
                        pass
        usou = True
    except Exception:                                    # noqa: BLE001
        img = Image.new('RGBA', (w, h), (250, 250, 250, 255))
        d = ImageDraw.Draw(img)
        for gx in range(0, w, 100):
            d.line([(gx, 0), (gx, h)], fill=(232, 232, 232), width=1)
        for gy in range(0, h, 100):
            d.line([(0, gy), (w, gy)], fill=(232, 232, 232), width=1)
        cred = 'Croqui sem imagem de fundo (mapa indisponível no momento da geração)'
    d = ImageDraw.Draw(img)
    f_peq, f_med, f_gr = _fonte(22), _fonte(26), _fonte(30)

    def pino(px, py, cor, rot):
        d.ellipse([px - 15, py - 15, px + 15, py + 15], fill=cor, outline=(255, 255, 255), width=4)
        if rot:
            tw = d.textlength(rot, font=f_peq)
            d.rectangle([px + 18, py - 16, px + 26 + tw, py + 14], fill=(255, 255, 255, 225))
            d.text((px + 22, py - 14), rot, font=f_peq, fill=(20, 20, 20))
    for rot, a, b in pontos:
        px, py = _px(a, b, z)
        pino(px - ox, py - oy, (31, 63, 191), rot)
    px, py = _px(lat, lon, z)
    px, py = px - ox, py - oy
    d.ellipse([px - 26, py - 26, px + 26, py + 26], outline=(196, 0, 0), width=5)
    pino(px, py, (196, 0, 0), 'Imóvel avaliando')
    # norte
    nx, ny = w - 70, 40
    d.polygon([(nx, ny), (nx - 18, ny + 52), (nx, ny + 40), (nx + 18, ny + 52)], fill=(20, 20, 20))
    d.text((nx - 9, ny + 56), 'N', font=f_med, fill=(20, 20, 20))
    # escala
    mpp = _m_por_px(clat, z)
    alvo = w * 0.22 * mpp
    passo = 10 ** int(math.floor(math.log10(alvo)))
    for k in (5, 2, 1):
        if k * passo <= alvo:
            comp = k * passo
            break
    L = comp / mpp
    sx, sy = 40, h - 70
    d.rectangle([sx - 12, sy - 40, sx + L + 110, sy + 28], fill=(255, 255, 255, 225))
    d.rectangle([sx, sy, sx + L / 2, sy + 12], fill=(20, 20, 20))
    d.rectangle([sx + L / 2, sy, sx + L, sy + 12], outline=(20, 20, 20), width=2)
    txt = f'{comp / 1000:g} km' if comp >= 1000 else f'{comp:g} m'
    d.text((sx, sy - 34), '0', font=f_peq, fill=(20, 20, 20))
    d.text((sx + L - 10, sy - 34), txt, font=f_peq, fill=(20, 20, 20))
    # crédito e título
    cw = d.textlength(cred, font=_fonte(18))
    d.rectangle([w - cw - 24, h - 34, w, h], fill=(255, 255, 255, 210))
    d.text((w - cw - 12, h - 30), cred, font=_fonte(18), fill=(60, 60, 60))
    if titulo:
        tw = d.textlength(titulo, font=f_gr)
        d.rectangle([20, 20, 44 + tw, 70], fill=(255, 255, 255, 225))
        d.text((32, 28), titulo, font=f_gr, fill=(20, 20, 20))
    d.rectangle([0, 0, w - 1, h - 1], outline=(120, 120, 120), width=2)
    img.convert('RGB').save(saida, quality=90)
    return saida, usou


def croquis_laudo(cfg, pasta):
    """dois croquis: localização regional (ruas) e situação aproximada (satélite); mais um com os dados de mercado"""
    import os
    im = cfg.get('imovel') or {}
    if im.get('lat') is None or im.get('lon') is None:
        return []
    lat, lon = float(im['lat']), float(im['lon'])
    rural = cfg.get('tipo') == 'rural'
    out = []
    c1, _ = croqui(lat, lon, os.path.join(pasta, 'croqui_localizacao.jpg'), 12000 if rural else 2500, fundo='ruas', titulo='Croqui de localização')
    out.append((c1, 'Croqui de localização do imóvel na região'))
    c2, _ = croqui(lat, lon, os.path.join(pasta, 'croqui_situacao.jpg'), 1500 if rural else 300, fundo='satelite', titulo='Situação')
    out.append((c2, 'Situação do imóvel (imagem de satélite)'))
    pts = [(f"Dado {a.get('id')}", float(a['lat']), float(a['lon'])) for a in cfg.get('amostras', [])
           if a.get('lat') not in (None, '') and a.get('lon') not in (None, '') and not a.get('excluir')]
    if pts:
        c3, _ = croqui(lat, lon, os.path.join(pasta, 'croqui_amostras.jpg'), 1000, pontos=pts, fundo='ruas', titulo='Dados de mercado')
        cfg['_mapa'] = c3
    return out
