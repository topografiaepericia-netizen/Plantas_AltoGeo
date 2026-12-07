"""Conferência tripla prancha × memorial – Gerador de Plantas ALTO GEO.

1ª conferência – recálculo independente: azimutes, distâncias, área, perímetro e coordenadas geodésicas
   são refeitos a partir das coordenadas brutas, por outro caminho de cálculo, e comparados com os da prancha.
2ª conferência – prancha impressa: cada número esperado (coordenadas N/E, latitude, longitude, azimute,
   rumo, distância, área e perímetro) é procurado no texto do PDF da prancha.
3ª conferência – memorial impresso: os mesmos números são procurados no texto do memorial em PDF e em Word,
   e o texto do PDF tem de bater com o do Word.

Qualquer divergência é erro e bloqueia a entrega. Nada é corrigido automaticamente.
"""
import math
import re
import subprocess

import numpy as np
from pyproj import Transformer

from . import calc
from .calc import fa


def _texto_pdf(caminho):
    r = subprocess.run(['pdftotext', '-enc', 'UTF-8', caminho, '-'], capture_output=True, text=True, timeout=60)
    # 2ª leitura com -layout: a ordem do texto livre muda com a largura das colunas; as linhas da tabela ficam inteiras
    r2 = subprocess.run(['pdftotext', '-layout', '-enc', 'UTF-8', caminho, '-'], capture_output=True, text=True, timeout=60)
    return r.stdout + '\n' + r2.stdout


def _texto_docx(caminho):
    from docx import Document
    d = Document(caminho)
    partes = [p.text for p in d.paragraphs]
    for t in d.tables:
        for row in t.rows:
            for c in row.cells:
                partes.append(c.text)
    return '\n'.join(partes)


def _norm(t):
    t = t.replace(' ', ' ').replace('’', "'").replace('″', '"').replace('”', '"')
    return re.sub(r'\s+', ' ', t)


def esperados(pr):
    """números que obrigatoriamente aparecem, formatados exatamente como na tabela analítica"""
    per = pr.per
    out = []
    if pr.cfg.get('rural_incra'):
        for l in per['lados']:
            out += [('N ' + l['v'], fa(l['N'])), ('E ' + l['v'], fa(l['E'])), ('Lat ' + l['v'], calc.gms4(l['lat'], 'N', 'S')),
                    ('Lon ' + l['v'], calc.gms4(l['lon'], 'L', 'O')), ('h ' + l['v'], fa(l['h'])),
                    (f"Az {l['v']}-{l['to']}", calc.dms(l['az'])), (f"Dist {l['v']}-{l['to']}", fa(l['dist']))]
        return out + [('Área', fa(per['area'])), ('Perímetro', fa(per['perimetro']))]
    for l in per['lados']:
        out += [('N ' + l['v'], fa(l['N'])), ('E ' + l['v'], fa(l['E'])), ('Lat ' + l['v'], calc.gms4(l['lat'], 'N', 'S')),
                ('Lon ' + l['v'], calc.gms4(l['lon'], 'L', 'O')), (f"Az {l['v']}-{l['to']}", calc.dms(l['az'])),
                (f"Rumo {l['v']}-{l['to']}", calc.rumo(l['az'])), (f"Dist {l['v']}-{l['to']}", fa(l['dist']))]
    out += [('Área', fa(per['area'])), ('Perímetro', fa(per['perimetro']))]
    return out


def recalculo_rural(pr):
    """1ª conferência (rural/INCRA): azimute pela solução geodésica exata (Karney, pyproj) em vez de Puissant,
    distância 3.8.4 com geocêntricas do pyproj, área no SGL pelo pipeline topocêntrico do PROJ, UTM pela ida e volta"""
    from pyproj import Geod
    from . import sigef
    erros = []
    L = pr.per['lados']
    G = Geod(ellps='GRS80')
    tc = Transformer.from_crs('EPSG:4979', 'EPSG:4978', always_xy=True)
    tu = Transformer.from_crs('EPSG:4674', f'EPSG:{pr.epsg}', always_xy=True)
    n = len(L)
    for i, l in enumerate(L):
        q = L[(i + 1) % n]
        az, _, _ = G.inv(l['lon'], l['lat'], q['lon'], q['lat'])
        if abs(((az % 360 - l['az'] + 180) % 360) - 180) * 3600 > 0.01:
            erros.append(f"Azimute {l['v']}-{l['to']}: solução exata {calc.dms(az % 360)} × planta {calc.dms(l['az'])}")
        X1 = np.array(tc.transform(l['lon'], l['lat'], l['h']))
        X2 = np.array(tc.transform(q['lon'], q['lat'], q['h']))
        dh = math.sqrt(float(np.sum((X1 - X2) ** 2)) - (l['h'] - q['h']) ** 2)
        if abs(dh - l['dist']) > 1e-4 or fa(dh) != fa(l['dist']):
            erros.append(f"Distância {l['v']}-{l['to']}: recálculo {dh:.4f} m × planta {l['dist']:.4f} m")
        e, nn = tu.transform(l['lon'], l['lat'])
        if math.hypot(e - l['E'], nn - l['N']) > 1e-4:
            erros.append(f"Coordenada UTM do {l['v']} diverge da geodésica")
    a, _ = sigef.area_sgl([(l['lon'], l['lat'], l['h']) for l in L])
    if abs(a - pr.per['area']) > 0.01 or fa(a) != fa(pr.per['area']):
        erros.append(f"Área SGL: recálculo {a:.4f} m² × planta {pr.per['area']:.4f} m²")
    p = sum(l['dist'] for l in L)
    if fa(p) != fa(pr.per['perimetro']):
        erros.append(f"Perímetro: recálculo {p:.4f} m × planta {pr.per['perimetro']:.4f} m")
    return erros


def recalculo(pr):
    """1ª conferência: refaz tudo das coordenadas brutas, por caminho diferente do calc.perimetro"""
    if pr.cfg.get('rural_incra'):
        return recalculo_rural(pr)
    erros = []
    L = pr.per['lados']
    E = np.array([l['E'] for l in L], dtype=float)
    N = np.array([l['N'] for l in L], dtype=float)
    e0, n0 = E.mean(), N.mean()                                  # centróide (calc usa o 1º vértice)
    x, y = E - e0, N - n0
    area = 0.5 * abs(np.dot(x, np.roll(y, -1)) - np.dot(np.roll(x, -1), y))
    dE, dN = np.roll(E, -1) - E, np.roll(N, -1) - N
    dist = np.hypot(dE, dN)
    az = (90.0 - np.degrees(np.arctan2(dN, dE))) % 360.0         # outra forma: do eixo E para o norte
    tg = Transformer.from_crs(f'EPSG:{pr.epsg}', 'EPSG:4326', always_xy=True)   # outro referencial-alvo (WGS84≈SIRGAS)
    for i, l in enumerate(L):
        if fa(dist[i]) != fa(l['dist']) or abs(dist[i] - l['dist']) > 1e-6:
            erros.append(f"Distância {l['v']}-{l['to']}: recálculo {dist[i]:.6f} m × prancha {l['dist']:.6f} m")
        if calc.dms(az[i]) != calc.dms(l['az']) or abs(((az[i] - l['az'] + 180) % 360) - 180) > 1e-7:
            erros.append(f"Azimute {l['v']}-{l['to']}: recálculo {calc.dms(az[i])} × prancha {calc.dms(l['az'])}")
        lo, la = tg.transform(l['E'], l['N'])
        if abs(lo - l['lon']) * 3600 > 0.0005 or abs(la - l['lat']) * 3600 > 0.0005:   # 0,0005" ≈ 1,5 cm
            erros.append(f"Coordenada geodésica do {l['v']} diverge do recálculo")
    if fa(area) != fa(pr.per['area']) or abs(area - pr.per['area']) > 1e-4:
        erros.append(f"Área: recálculo {area:.4f} m² × prancha {pr.per['area']:.4f} m²")
    if fa(dist.sum()) != fa(pr.per['perimetro']):
        erros.append(f"Perímetro: recálculo {dist.sum():.4f} m × prancha {pr.per['perimetro']:.4f} m")
    n = len(L)
    soma = sum(l['ang'] for l in L)
    if abs(soma - (n - 2) * 180) > 1e-6:
        erros.append(f'Soma dos ângulos internos {soma:.6f}° ≠ {(n - 2) * 180}°')
    for l in L:                                                   # rumo coerente com o azimute
        q = calc.rumo(l['az'])
        a = l['az'] % 360
        sig = 'NE' if a <= 90 else 'SE' if a <= 180 else 'SO' if a <= 270 else 'NO'
        if not q.endswith(sig):
            erros.append(f"Rumo {l['v']}-{l['to']} incoerente com o azimute")
    return erros


def linhas_tabela(pr, modelo):
    """linhas esperadas, célula por célula, na ordem de cada tabela"""
    out = []
    if pr.cfg.get('rural_incra'):
        for l in pr.per['lados']:
            if modelo == 'prancha':
                out.append([l['v'], l['tipo'], calc.gms4(l['lon'], 'L', 'O'), calc.gms4(l['lat'], 'N', 'S'), fa(l['h']), fa(l['N']),
                            fa(l['E']), l['metodo'], l['to'], calc.dms(l['az']), fa(l['dist']) + ' m', l['limite']])
            else:
                out.append([l['v'], calc.gms4(l['lon'], 'L', 'O'), calc.gms4(l['lat'], 'N', 'S'), fa(l['h']), fa(l['N']), fa(l['E']),
                            l['to'], calc.dms(l['az']), fa(l['dist'])])
        return out
    for l in pr.per['lados']:
        z = '–' if l['Z'] is None else fa(l['Z'])
        if modelo == 'prancha':
            cel = [l['v'], calc.gms4(l['lat'], 'N', 'S'), calc.gms4(l['lon'], 'L', 'O'), fa(l['N']), fa(l['E']), z, l['to'],
                   calc.dms(l['az']), calc.rumo(l['az']), fa(l['dist']) + ' m', calc.dms(l['ang'])]
        else:
            cel = [l['v'], fa(l['N']), fa(l['E']), calc.gms4(l['lat'], 'N', 'S'), calc.gms4(l['lon'], 'L', 'O'), z, l['to'],
                   calc.dms(l['az']), fa(l['dist'])]
        out.append(cel)
    return out


def sequencia(texto, linhas, onde):
    """cada linha da tabela tem de aparecer com as células em sequência, exatamente"""
    t = _norm(texto)
    err = []
    for cel in linhas:
        pad = r'\s*'.join(re.escape(_norm(c)) for c in cel)
        if not re.search(pad, t):
            err.append(f"{onde}: linha do {cel[0]} na tabela não confere ({' | '.join(cel)})")
    return err


def tabela_docx(caminho, linhas):
    from docx import Document
    d = Document(caminho)
    tb = [t for t in d.tables if t.rows and t.rows[0].cells[0].text.strip() == 'Vértice']
    if not tb:
        return ['Memorial Word: tabela de coordenadas não encontrada']
    reais = [[c.text.strip() for c in r.cells] for r in tb[-1].rows[1:]]
    err = []
    if len(reais) != len(linhas):
        err.append(f'Memorial Word: tabela com {len(reais)} linhas, esperadas {len(linhas)}')
    for a, b in zip(reais, linhas):
        if a != b:
            err.append(f"Memorial Word: linha do {b[0]} diverge ({' | '.join(a)} ≠ {' | '.join(b)})")
    return err


def procurar(texto, itens, onde):
    t = _norm(texto)
    return [f'{onde}: não encontrado {nome} = {val}' for nome, val in itens if _norm(val) not in t]


def conferir(pr, pdf_prancha, pdf_memorial, docx_memorial):
    """roda as 3 conferências; devolve (ok, erros, resumo)"""
    itens = esperados(pr)
    e1 = recalculo(pr)
    tp = _texto_pdf(pdf_prancha)
    e2 = procurar(tp, itens, 'Prancha') + sequencia(tp, linhas_tabela(pr, 'prancha'), 'Prancha')
    tm, td = _texto_pdf(pdf_memorial), _texto_docx(docx_memorial)
    from .memorial import rodape                                 # rodapé e nº de página quebram o texto entre páginas
    for linha in rodape(pr)[0]:
        if linha:
            tm = tm.replace(linha, ' ')
    tm = re.sub(r'Página \d+', ' ', tm)
    lm = linhas_tabela(pr, 'memorial')
    e3 = (procurar(tm, itens, 'Memorial PDF') + sequencia(tm, lm, 'Memorial PDF') +
          procurar(td, itens, 'Memorial Word') + tabela_docx(docx_memorial, lm))
    # descrição do perímetro: cada trecho com azimute, rumo, distância e vértice de chegada, na ordem
    for l in pr.per['lados']:
        trecho = (f"azimute de {calc.dms(l['az'])} e distância de {fa(l['dist'])} m, até o vértice {l['to']}" if pr.cfg.get('rural_incra') else
                  f"azimute de {calc.dms(l['az'])} (rumo {calc.rumo(l['az'])}) e distância de {fa(l['dist'])} m, até o vértice {l['to']}")
        for nome, txt in (('Memorial PDF', tm), ('Memorial Word', td)):
            if _norm(trecho) not in _norm(txt):
                e3.append(f"{nome}: descrição do trecho {l['v']}-{l['to']} não confere")
    # o que está no memorial PDF tem de estar no Word (mesmos números)
    nums = set(re.findall(r'\d[\d.]*,\d+', _norm(tm)))
    faltam = sorted(x for x in nums if x not in _norm(td))
    if faltam:
        e3.append(f"Memorial Word sem os números do PDF: {', '.join(faltam[:8])}")
    resumo = [f"1ª conferência (recálculo independente): {'OK' if not e1 else f'{len(e1)} divergência(s)'}",
              f"2ª conferência (prancha impressa, {len(itens)} valores): {'OK' if not e2 else f'{len(e2)} divergência(s)'}",
              f"3ª conferência (memorial PDF e Word, {len(itens)} valores cada): {'OK' if not e3 else f'{len(e3)} divergência(s)'}"]
    erros = e1 + e2 + e3
    return not erros, erros, resumo
