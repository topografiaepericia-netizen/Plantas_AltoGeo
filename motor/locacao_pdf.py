import os
"""Prancha de locação (PDF) – encaixe do projeto sobre o levantamento.

Folha 1 (A3 paisagem): planta em coordenadas UTM com o projeto encaixado, pontos de locação numerados,
referências de campo usadas; à direita: quadro do encaixe (resíduos), avisos (pilares/blocos rotacionados),
convenções, notas e carimbo. Folhas seguintes (A4): tabela de pontos de locação.
"""
import math

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt                       # noqa: E402
from matplotlib.backends.backend_pdf import PdfPages  # noqa: E402

from .calc import fa                                  # noqa: E402

MM = 1 / 25.4
COR = {'pilar': '#1F3FBF', 'bloco': '#7A3FBF', 'estaca': '#2E8B57', 'eixo': '#00838F', 'lamela': '#C2185B', 'cantos': '#E67E00'}
NOME = {'pilar': 'Pilar (centro e faces)', 'bloco': 'Bloco (centro e faces)', 'estaca': 'Estaca (centro)', 'eixo': 'Eixo / gabarito (pontas)',
        'lamela': 'Lamela – diafragma (cantos)', 'cantos': 'Canto da edificação'}
EMPRESA = ['ALTO GEO – CRISTIANO CAVALHEIRO ASSESSORIA TOPOGRAFIA E PERÍCIA RURAL LTDA', 'CNPJ 51.081.090/0001-23 – topografiaepericia@gmail.com',
           'RESPONSÁVEL TÉCNICO: CRISTIANO TEIXEIRA CAVALHEIRO – Eng. Agrimensor – CREA/RS 172826 / CRT/RS 02260316085']


def _quadro(fig, x, y, w, h, titulo):
    ax = fig.add_axes([x * MM / fig.get_figwidth(), y * MM / fig.get_figheight(), w * MM / fig.get_figwidth(), h * MM / fig.get_figheight()])
    ax.set_xlim(0, w); ax.set_ylim(0, h); ax.set_xticks([]); ax.set_yticks([])
    for sp in ax.spines.values():
        sp.set_linewidth(0.5)
    if titulo:
        ax.add_patch(plt.Rectangle((0, h - 6), w, 6, color='#3E5A75', lw=0))
        ax.text(w / 2, h - 3, titulo, ha='center', va='center', color='white', fontsize=7, weight='bold')
    return ax


def _linhas(ax, x, y, textos, w, fs=5.6, passo=3.0, cor='black'):
    import textwrap
    for t in textos:
        for ln in textwrap.wrap(t, int(w / (fs * 0.19))) or ['']:
            ax.text(x, y, ln, fontsize=fs, va='top', color=cor)
            y -= passo
        y -= 0.8
    return y


def gerar(caminho, proj_linhas, pts, enc, refs_info, perimetro, cfg, avisos):
    """proj_linhas: [(lista de (E,N), fechada)], pts: pontos com E,N; enc: resultado do encaixe; refs_info: [(nome, [(E,N)])]"""
    W, H = 420, 297
    with PdfPages(caminho) as pdf:
        fig = plt.figure(figsize=(W * MM, H * MM))
        frame = fig.add_axes([0, 0, 1, 1]); frame.set_xlim(0, W); frame.set_ylim(0, H); frame.axis('off')
        frame.add_patch(plt.Rectangle((25, 10), W - 35, H - 20, fill=False, lw=0.8))
        RC0 = W - 10 - 110
        # ---------------- planta
        pw, ph = RC0 - 5 - 30, H - 20 - 10 - 18
        ax = fig.add_axes([30 * MM / fig.get_figwidth(), 33 * MM / fig.get_figheight(), pw * MM / fig.get_figwidth(), ph * MM / fig.get_figheight()])
        for xs, fechada in proj_linhas:
            if len(xs) >= 2:
                xx = [p[0] for p in xs] + ([xs[0][0]] if fechada else []); yy = [p[1] for p in xs] + ([xs[0][1]] if fechada else [])
                ax.plot(xx, yy, color='#9A9A9A', lw=0.3)
        if perimetro:
            ax.plot([p[0] for p in perimetro] + [perimetro[0][0]], [p[1] for p in perimetro] + [perimetro[0][1]], color='#D00000', lw=0.7)
        for nome, en in refs_info:
            ax.plot([p[0] for p in en], [p[1] for p in en], 'o', ms=2.2, mfc='none', mec='#D00000', mew=0.5)
        for p in pts:
            c = '#D00000' if p.get('rotacionado') else COR[p['tipo']]
            ax.plot(p['E'], p['N'], '+', color=c, ms=3, mew=0.5)
            if p['id'].count('-') == 1 or (p['tipo'] in ('lamela', 'eixo') and p['id'].endswith('-A')):   # rótulo no ponto principal
                ax.annotate(p['id'] if p['id'].count('-') == 1 else p['id'][:-2], (p['E'], p['N']), xytext=(2, 2), textcoords='offset points', fontsize=3.4, color=c)
        ax.set_aspect('equal'); ax.tick_params(labelsize=4, width=0.3, length=2)
        ax.ticklabel_format(useOffset=False, style='plain')
        ax.grid(lw=0.15, color='#BBBBBB')
        for sp in ax.spines.values():
            sp.set_linewidth(0.4)
        frame.text((30 + 30 + pw) / 2, 22, 'PLANTA DE LOCAÇÃO DE OBRA – ENCAIXE DO PROJETO SOBRE O LEVANTAMENTO', ha='center', fontsize=9, weight='bold')
        frame.text((30 + 30 + pw) / 2, 16.5, f"{cfg.get('local_linha') or ''}  –  Coordenadas UTM SIRGAS 2000, Fuso {cfg.get('fuso', '')} (MC {cfg.get('mc', '')})",
                   ha='center', fontsize=6)
        # ---------------- coluna direita
        y0 = H - 10
        q = _quadro(fig, RC0, y0 - 62, 105, 60, 'ENCAIXE DO PROJETO')
        sis = {'local': 'coordenadas locais (transformadas para UTM)', 'UTM': 'UTM SIRGAS 2000 (conferido)'}.get(enc.get('sistema'), enc.get('sistema'))
        txt = [f"Projeto em {sis}.",
               f"Referências: {', '.join(n for n, _ in refs_info)} – {sum(len(e) for _, e in refs_info)} pontos de campo.",
               "Transformação rígida (rotação + translação), sem alterar a escala do projeto.",
               f"Rotação aplicada: {enc['rotacao']:.4f}°".replace('.', ','),
               f"Resíduo médio (RMS): {fa(enc['rms'] * 1000, 1)} mm   –   Resíduo máximo: {fa(enc['max'] * 1000, 1)} mm",
               "Encaixe determinado pelas referências." if enc['determinado'] else "ATENÇÃO: referências insuficientes – encaixe ao longo da via indefinido."]
        _linhas(q, 2, 52, txt, 101, fs=5.6)
        avs = avisos or ['Nenhum pilar ou bloco fora do esquadro da malha da obra.']
        q = _quadro(fig, RC0, y0 - 62 - 5 - 58, 105, 58, 'AVISOS – PILARES / BLOCOS ROTACIONADOS')
        _linhas(q, 2, 50, avs[:9] + ([f'... e mais {len(avs) - 9} (ver tabela).'] if len(avs) > 9 else []), 101, fs=5.0, passo=2.6,
                cor='#B00000' if avisos else 'black')
        q = _quadro(fig, RC0, y0 - 62 - 5 - 58 - 5 - 46, 105, 46, 'CONVENÇÕES')
        yy = 37
        for t in [k for k in COR if any(p['tipo'] == k for p in pts)]:
            q.plot([5], [yy], '+', color=COR[t], ms=5, mew=0.8); q.text(10, yy, NOME[t], fontsize=5.6, va='center'); yy -= 4.2
        q.plot([5], [yy], 'o', ms=3, mfc='none', mec='#D00000', mew=0.6); q.text(10, yy, 'Ponto de campo usado no encaixe', fontsize=5.6, va='center'); yy -= 4.2
        q.plot([2, 8], [yy, yy], color='#D00000', lw=0.8); q.text(10, yy, 'Perímetro do terreno levantado', fontsize=5.6, va='center'); yy -= 4.2
        q.plot([2, 8], [yy, yy], color='#9A9A9A', lw=0.5); q.text(10, yy, 'Projeto encaixado', fontsize=5.6, va='center')
        q = _quadro(fig, RC0, 10 + 2 + 52, 105, 230 - 62 - 58 - 46 - 15 - 52 + 0 if False else 41, 'NOTAS')
        _linhas(q, 2, 33, ['Coordenadas dos pontos na tabela anexa (folhas seguintes) e no arquivo da estação.',
                           'Pilares/blocos: centro + pontos médios das faces (A–B eixo maior, C–D eixo menor). Rotacionados: locar pela linha de referência própria.',
                           'Conferir o encaixe em campo nos pontos de referência antes de locar (resíduos acima).',
                           'A análise, a conferência dos arquivos e a locação em campo são de responsabilidade do Responsável Técnico (ART/TRT).'], 101, fs=5.2, passo=2.7)
        k = _quadro(fig, RC0, 12, 105, 50, None)
        rt = cfg.get('responsavel')
        if rt:
            contato = ' – '.join(x for x in (rt.get('endereco'), rt.get('telefone'), rt.get('email'), rt.get('contato')) if x)
            linhas = [rt.get('empresa') or '', f"RESPONSÁVEL TÉCNICO: {rt.get('nome', '')} – {rt.get('titulo', '')} – {rt.get('registro', '')}", contato]
            if rt.get('logo_arquivo') and cfg.get('_base') and os.path.exists(os.path.join(cfg['_base'], rt['logo_arquivo'])):
                import matplotlib.image as mpimg
                im = mpimg.imread(os.path.join(cfg['_base'], rt['logo_arquivo']))
                h_, w_ = im.shape[:2]
                lw_ = min(28.0, 9.0 * w_ / h_)
                xl, yl = k.get_xlim(), k.get_ylim()
                k.imshow(im, extent=(101 - lw_, 101, 9, 9 + lw_ * h_ / w_), zorder=5, aspect='auto')
                k.set_xlim(xl); k.set_ylim(yl)
        else:
            linhas = EMPRESA
        _linhas(k, 2, 47, linhas, 101, fs=5.0, passo=2.6)
        kc = cfg.get('carimbo', {})
        _linhas(k, 2, 30, [f"OBRA / PROPRIETÁRIO: {kc.get('proprietario') or '[A PREENCHER]'}", f"ENDEREÇO: {kc.get('endereco') or '[A PREENCHER]'}",
                           f"ART/TRT nº: {kc.get('art') or '[A PREENCHER]'}     DATA: {kc.get('data') or '[A PREENCHER]'}     FOLHA: 01"], 101, fs=5.2, passo=2.7)
        k.plot([20, 85], [7, 7], color='black', lw=0.4); k.text(52.5, 4, 'Responsável Técnico', ha='center', fontsize=5)
        pdf.savefig(fig); plt.close(fig)
        # ---------------- tabela (A4 retrato)
        cab = ['Ponto', 'Tipo', 'Descrição', 'N (m)', 'E (m)']
        por_folha = 52
        for f0 in range(0, len(pts), por_folha):
            fig = plt.figure(figsize=(210 * MM, 297 * MM))
            a = fig.add_axes([0, 0, 1, 1]); a.set_xlim(0, 210); a.set_ylim(0, 297); a.axis('off')
            a.text(105, 284, 'TABELA DE PONTOS DE LOCAÇÃO – COORDENADAS UTM SIRGAS 2000', ha='center', fontsize=9, weight='bold')
            cols = [20, 40, 70, 140, 170, 195]
            y = 276
            for i, t in enumerate(cab):
                a.text((cols[i] + cols[i + 1]) / 2, y, t, ha='center', fontsize=6.5, weight='bold')
            a.plot([20, 195], [y - 2, y - 2], color='black', lw=0.4)
            y -= 6
            for p in pts[f0:f0 + por_folha]:
                cor = '#B00000' if p.get('rotacionado') else 'black'
                vals = [p['id'], NOME[p['tipo']].split(' (')[0], (p.get('desc') or '') + (' – ROTACIONADO' if p.get('rotacionado') and p['id'].count('-') == 1 else ''),
                        fa(p['N'], 3), fa(p['E'], 3)]
                for i, t in enumerate(vals):
                    a.text((cols[i] + cols[i + 1]) / 2 if i != 2 else cols[i] + 1, y, t, ha='center' if i != 2 else 'left', fontsize=5.6, color=cor)
                y -= 4.8
            a.text(195, 12, f'Folha {2 + f0 // por_folha}', ha='right', fontsize=6)
            pdf.savefig(fig); plt.close(fig)
    return caminho
