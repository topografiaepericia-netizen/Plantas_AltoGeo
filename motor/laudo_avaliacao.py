"""Documento da avaliação – laudo (NBR 14653), PTAM (corretor – Res. COFECI 1.066/2007) e laudo pericial (CPC art. 473).

Monta os blocos e usa os mesmos desenhistas de PDF/Word do memorial (cabeçalho, fichas, tabelas, assinaturas).
"""
import os
from types import SimpleNamespace

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt                     # noqa: E402

from . import avaliacao as AV                       # noqa: E402
from . import memorial as MEM                       # noqa: E402
from .calc import fa                                # noqa: E402

AP = AV.AP
TITULO = {'engenheiro': 'LAUDO DE AVALIAÇÃO', 'corretor': 'PARECER TÉCNICO DE AVALIAÇÃO MERCADOLÓGICA',
          'perito': 'LAUDO PERICIAL DE AVALIAÇÃO'}
METODO_TXT = {
    'fatores': 'Método Comparativo Direto de Dados de Mercado, com tratamento dos dados por fatores (homogeneização) e '
               'saneamento da amostra pelo critério de Chauvenet',
    'regressao': 'Método Comparativo Direto de Dados de Mercado, com tratamento científico por inferência estatística '
                 '(regressão linear múltipla pelo método dos mínimos quadrados)',
    'evolutivo': 'Método Evolutivo: valor do terreno somado ao custo de reedição das benfeitorias, depreciado pelo critério de '
                 'Ross-Heidecke, multiplicado pelo fator de comercialização',
    'renda': 'Método da Capitalização da Renda: renda líquida anual capitalizada pela taxa adotada',
}
RESSALVAS_PADRAO = [
    'As informações documentais (matrícula, áreas, titularidade) foram fornecidas pelo solicitante e consideradas verdadeiras; '
    'não foi feita pesquisa de ônus, ações ou débitos.',
    'O valor refere-se à data de referência indicada e ao pagamento à vista, nas condições de mercado vigentes.',
    'Os dados de mercado utilizados estão identificados com fonte e data, permitindo a sua verificação.',
]

UN = ['zero', 'um', 'dois', 'três', 'quatro', 'cinco', 'seis', 'sete', 'oito', 'nove', 'dez', 'onze', 'doze', 'treze', 'quatorze',
      'quinze', 'dezesseis', 'dezessete', 'dezoito', 'dezenove']
DZ = ['', '', 'vinte', 'trinta', 'quarenta', 'cinquenta', 'sessenta', 'setenta', 'oitenta', 'noventa']
CT = ['', 'cento', 'duzentos', 'trezentos', 'quatrocentos', 'quinhentos', 'seiscentos', 'setecentos', 'oitocentos', 'novecentos']


def _ate_mil(n):
    if n == 0:
        return ''
    if n == 100:
        return 'cem'
    p = []
    c, r = divmod(n, 100)
    if c:
        p.append(CT[c])
    if r:
        if r < 20:
            p.append(UN[r])
        else:
            d, u = divmod(r, 10)
            p.append(DZ[d] + (f' e {UN[u]}' if u else ''))
    return ' e '.join(p)


def extenso_reais(v):
    """valor em reais por extenso (até bilhões)"""
    cent = int(round(v * 100))
    inteiro, c = divmod(cent, 100)
    if inteiro == 0 and c == 0:
        return 'zero real'
    grupos = []
    for nome_s, nome_p, div in (('bilhão', 'bilhões', 10 ** 9), ('milhão', 'milhões', 10 ** 6), ('mil', 'mil', 1000), ('', '', 1)):
        q, inteiro = divmod(inteiro, div)
        if q:
            t = 'mil' if (div == 1000 and q == 1) else _ate_mil(q) + (f' {nome_s if q == 1 else nome_p}' if nome_s else '')
            grupos.append((t, q, div))
    partes = []
    for i, (t, q, div) in enumerate(grupos):
        if i and i == len(grupos) - 1 and (q < 100 or q % 100 == 0):
            partes.append('e ' + t)
        else:
            partes.append(t)
    txt = ', '.join(partes).replace(', e ', ' e ')
    total = cent // 100
    if total:
        txt += (' de reais' if total % 10 ** 6 == 0 else ' reais') if total != 1 else ' real'
    if c:
        txt += (' e ' if total else '') + _ate_mil(c) + (' centavo' if c == 1 else ' centavos')
    return txt


def _v(d, *ks):
    for k in ks:
        d = (d or {}).get(k)
    return d if d not in (None, '') else AP


def _grafico(r, pasta):
    """gráfico de apoio: fatores → valores homogeneizados com média e IC; regressão → observado × estimado"""
    fig, ax = plt.subplots(figsize=(7.2, 3.4), dpi=150)
    if r['metodo'] == 'fatores':
        ids = [l['id'] for l in r['linhas']]
        hv = [l['homog'] for l in r['linhas']]
        cores = ['#1F3FBF' if i in r['ativos'] else '#C40000' for i in ids]
        ax.bar(range(len(ids)), hv, color=cores)
        ax.axhline(r['media'], color='#0B4D3B', lw=1.5, label='média saneada')
        ax.axhspan(r['ic_inf'], r['ic_sup'], color='#3DDC97', alpha=.25, label='intervalo de confiança 80 %')
        ax.set_xticks(range(len(ids)), ids, fontsize=7)
        ax.set_ylabel('R$/m² homogeneizado', fontsize=8)
        ax.set_xlabel('amostra (vermelho = excluída no saneamento)', fontsize=8)
    else:
        ax.scatter(r['y_est'], r['y_obs'], s=16, color='#1F3FBF')
        lo, hi = min(r['y_obs'] + r['y_est']), max(r['y_obs'] + r['y_est'])
        ax.plot([lo, hi], [lo, hi], color='#0B4D3B', lw=1)
        for i, x, y in zip(r['ids'], r['y_est'], r['y_obs']):
            ax.annotate(i, (x, y), fontsize=6, xytext=(2, 2), textcoords='offset points')
        un = 'R$/m²' if r['dependente'] == 'unitario' else 'R$'
        ax.set_xlabel(f'valor estimado pelo modelo ({un})', fontsize=8)
        ax.set_ylabel(f'valor observado ({un})', fontsize=8)
    ax.tick_params(labelsize=7)
    ax.grid(alpha=.3)
    if r['metodo'] == 'fatores':
        ax.legend(fontsize=7)
    fig.tight_layout()
    cam = os.path.join(pasta, 'grafico_avaliacao.png')
    fig.savefig(cam)
    plt.close(fig)
    return cam


def blocos(cfg, r, rel, pasta):
    pub = cfg.get('publico', 'engenheiro')
    tipo = cfg['tipo']
    im = cfg.get('imovel', {})
    rt = cfg.get('responsavel', {})
    B = [('cab', TITULO[pub], ('IMÓVEL RURAL' if tipo == 'rural' else 'IMÓVEL URBANO') + ' – ' + _v(im, 'endereco'))]
    vf = r['valor_final']
    B.append(('resumo', [('Valor de mercado', AV.moeda(vf)), ('Data de referência', _v(cfg, 'data_referencia')),
                         ('Área considerada', f"{fa(AV._num(cfg['avaliando']['area']))} {'m²' if tipo == 'urbano' else 'm²'}")]))
    B.append(('p', f'Valor: {AV.moeda(vf)} ({extenso_reais(vf)}).'))
    sec = 0

    def h(t):
        nonlocal sec
        sec += 1
        B.append(('h', f'{sec}. {t}'))

    if pub == 'perito':
        h('IDENTIFICAÇÃO DO PROCESSO')
        pe = cfg.get('pericia', {})
        B.append(('ficha', [('Processo', _v(pe, 'processo')), ('Juízo', _v(pe, 'juizo')), ('Comarca', _v(pe, 'comarca')),
                            ('Partes', _v(pe, 'partes')), ('Objeto da perícia', _v(pe, 'objeto'))]))
    h('SOLICITANTE E FINALIDADE')
    B.append(('ficha', [('Solicitante', _v(cfg, 'solicitante', 'nome')), ('CPF/CNPJ', _v(cfg, 'solicitante', 'doc')),
                        ('Finalidade', _v(cfg, 'finalidade')), ('Objetivo', _v(cfg, 'objetivo')),
                        ('Data da vistoria', _v(im, 'data_vistoria')), ('Data de referência', _v(cfg, 'data_referencia'))]))
    h('IDENTIFICAÇÃO E CARACTERIZAÇÃO DO IMÓVEL')
    ficha = [('Endereço', _v(im, 'endereco')), ('Município/UF', _v(im, 'municipio')), ('Proprietário', _v(im, 'proprietario')),
             ('Matrícula / RI', _v(im, 'matricula')), ('Inscrição imobiliária' if tipo == 'urbano' else 'CCIR / CAR / NIRF', _v(im, 'inscricao')),
             ('Área do terreno', f"{fa(AV._num(im['area_terreno']))} m²" if im.get('area_terreno') else AP)]
    if im.get('area_construida'):
        ficha.append(('Área construída', f"{fa(AV._num(im['area_construida']))} m²"))
    if im.get('coordenadas'):
        ficha.append(('Coordenadas', im['coordenadas']))
    B.append(('ficha', ficha))
    B.append(('p', im.get('descricao') or f'Descrição do imóvel (terreno, benfeitorias, padrão, conservação, infraestrutura): {AP}'))
    if pub != 'corretor':
        h('PRESSUPOSTOS, RESSALVAS E FATORES LIMITANTES')
        for t in (cfg.get('ressalvas') or RESSALVAS_PADRAO):
            B.append(('item', [('• ' + t, False)]))
        h('DIAGNÓSTICO DE MERCADO')
        B.append(('p', cfg.get('diagnostico') or f'Liquidez, desempenho do mercado, número de ofertas e absorção: {AP}'))
    h('METODOLOGIA')
    B.append(('p', METODO_TXT[r['metodo']] + ', conforme ' + AV.NORMAS[tipo] + '.'))
    if pub == 'corretor':
        B.append(('p', 'Parecer elaborado com base no art. 3º da Lei nº 6.530/1978 e nos arts. 4º a 6º da Resolução COFECI '
                       'nº 1.066/2007.'))
    # ---- dados e tratamento
    if r['metodo'] in ('fatores', 'regressao'):
        h('PESQUISA DE MERCADO')
        lin = []
        for l in (r['linhas'] if r['metodo'] == 'fatores' else [a for a in AV.preparar_amostras(cfg, {'erros': [], 'avisos': [], 'pendencias': []})
                                                                   if a['id'] in r['ids']]):
            lin.append([l['id'], l['natureza'], l['endereco'] or '–', fa(l['area']), AV.moeda(l['valor']), fa(l['fo']),
                        fa(l['unit']), f"{l['fonte']} ({l['data']})"])
        B.append(('tabela', ['Nº', 'Natureza', 'Endereço', 'Área (m²)', 'Valor', 'F. oferta', 'R$/m²', 'Fonte (data)'], lin,
                  [5, 9, 20, 9, 13, 8, 10, 26]))
    if r['metodo'] == 'fatores':
        h('TRATAMENTO POR FATORES')
        txt = 'Fatores aplicados: '
        fs = []
        if r['expoente_area'] is not None:
            fs.append(f"área, F = (A amostra / A avaliando)^{fa(r['expoente_area'], 3)}")
        fs += [f'{k}, F = índice do avaliando / índice da amostra' for k in r['indices']]
        B.append(('p', txt + ('; '.join(fs) if fs else 'nenhum (amostra já homogênea)') + '.'))
        nomes = list(r['linhas'][0]['fatores'].keys()) if r['linhas'] else []
        lin = [[l['id'], fa(l['unit'])] + [fa(l['fatores'][k], 4) for k in nomes] + [fa(l['conjunto'], 4), fa(l['homog']),
                                                                                  'sim' if l['id'] in r['ativos'] else 'excluída']
               for l in r['linhas']]
        w = [7, 13] + [round(50 / max(len(nomes), 1))] * len(nomes) + [11, 12, 11]
        B.append(('tabela', ['Nº', 'R$/m²'] + [f'F {k}' for k in nomes] + ['Conjunto', 'R$/m² homog.', 'Usada'], lin, w))
        for i, d, dc in r['excluidos']:
            B.append(('nota', f'Amostra {i} excluída pelo critério de Chauvenet: desvio {fa(d, 3)} s > limite {fa(dc, 3)} s.'))
        B.append(('ficha', [('Dados utilizados', str(len(r['ativos']))), ('Média (R$/m²)', fa(r['media'])),
                            ('Desvio-padrão (R$/m²)', fa(r['desvio'])), ('Coeficiente de variação', f"{fa(r['cv'] * 100)} %"),
                            ('t de Student (80 %, n−1)', fa(r['t'], 4)),
                            ('Intervalo de confiança 80 % (R$/m²)', f"{fa(r['ic_inf'])} a {fa(r['ic_sup'])}")]))
        B.append(('img', _grafico(r, pasta), 16))
    elif r['metodo'] == 'regressao':
        h('TRATAMENTO CIENTÍFICO – REGRESSÃO LINEAR')
        dep = 'valor unitário (R$/m²)' if r['dependente'] == 'unitario' else 'valor total (R$)'
        eq = f"{r['transf_y'].replace('x', 'Y')} = {fa(r['coef'][0], 6)}" + ''.join(
            f" {'+' if c >= 0 else '−'} {fa(abs(c), 6)} × {r['transf_x'][v].replace('x', v)}" for v, c in zip(r['variaveis'], r['coef'][1:]))
        B.append(('p', f'Variável dependente Y: {dep}. Modelo adotado (melhor R² ajustado com regressores significativos):'))
        B.append(('p', eq))
        lin = [['Intercepto', fa(r['coef'][0], 6), fa(r['t'][0], 3), f"{fa(r['p_t'][0] * 100, 2)} %"]]
        lin += [[f"{v} ({r['transf_x'][v]})", fa(c, 6), fa(t, 3), f'{fa(p * 100, 2)} %'] for v, c, t, p in
                zip(r['variaveis'], r['coef'][1:], r['t'][1:], r['p_t'][1:])]
        B.append(('tabela', ['Variável', 'Coeficiente', 't calculado', 'Significância'], lin, [34, 24, 21, 21]))
        B.append(('ficha', [('Dados utilizados (n)', str(r['n'])), ('Variáveis independentes (k)', str(r['k'])),
                            ('Coef. de correlação (r)', fa(r['r'], 4)), ('Coef. de determinação (R²)', fa(r['r2'], 4)),
                            ('R² ajustado', fa(r['r2a'], 4)), ('F calculado / significância', f"{fa(r['F'], 2)} / {fa(r['p_F'] * 100, 4)} %"),
                            ('Resíduos padronizados em ±1 / ±1,64 / ±1,96', ' / '.join(f"{fa(r['normalidade'][k] * 100, 0)} %" for k in (1.0, 1.64, 1.96))
                             + ' (curva normal: 68 / 90 / 95 %)'),
                            ('Outliers (|resíduo| > 2)', ', '.join(r['outliers']) or 'nenhum'),
                            ('Intervalo de confiança 80 %', f"{AV.moeda(r['ic_inf_total'])} a {AV.moeda(r['ic_sup_total'])}")]))
        B.append(('img', _grafico(r, pasta), 14))
    elif r['metodo'] == 'evolutivo':
        h('CÁLCULO PELO MÉTODO EVOLUTIVO')
        B.append(('ficha', [('Valor do terreno', AV.moeda(r['valor_terreno'])), ('Área equivalente de construção', f"{fa(r['area_equivalente'])} m²"),
                            ('Custo unitário', f"{AV.moeda(r['custo_unitario'])}/m² – fonte: {r['fonte_custo']}"), ('BDI', f"{fa(r['bdi'])} %"),
                            ('Custo de reedição', AV.moeda(r['custo_reedicao'])),
                            ('Idade aparente / vida útil', f"{fa(r['idade'], 0)} / {fa(r['vida_util'], 0)} anos"),
                            ('Estado de conservação (Heidecke)', f"{r['estado']} – {AV.HEIDECKE[r['estado']][0]}"),
                            ('Valor residual', f"{fa(r['residual'])} %"), ('Coeficiente Ross-Heidecke', fa(r['k_ross_heidecke'], 4)),
                            ('Fator de depreciação (FOC)', fa(r['foc'], 4)), ('Benfeitorias depreciadas', AV.moeda(r['benfeitorias'])),
                            ('Fator de comercialização', fa(r['fc'], 3)), ('Valor (terreno + benfeitorias) × FC', AV.moeda(r['central']))]))
    elif r['metodo'] == 'renda':
        h('CÁLCULO PELA CAPITALIZAÇÃO DA RENDA')
        B.append(('ficha', [('Renda mensal', AV.moeda(r['renda_mensal'])), ('Renda bruta anual', AV.moeda(r['renda_bruta_anual'])),
                            ('Vacância', f"{fa(r['vacancia'])} %"), ('Despesas', f"{fa(r['despesas'])} %"),
                            ('Renda líquida anual', AV.moeda(r['renda_liquida_anual'])), ('Taxa de capitalização', f"{fa(r['taxa'])} % a.a. – {r['fonte_taxa']}"),
                            ('Valor = renda líquida / taxa', AV.moeda(r['central']))]))
    # ---- especificação (graus)
    if pub != 'corretor':
        h('ESPECIFICAÇÃO DA AVALIAÇÃO')
        g = r.get('grau_fundamentacao') or 0
        gf = AV.ROMANO[g] if (g or r.get('pontos') is not None) else AP
        gp = AV.ROMANO.get(r['grau_precisao']) if r.get('grau_precisao') is not None else 'não se aplica'
        if r.get('itens'):
            nomes = {'fatores': {1: 'Caracterização do imóvel avaliando', 2: 'Quantidade mínima de dados', 3: 'Identificação dos dados',
                                 4: 'Intervalo admissível do conjunto de fatores'},
                     'regressao': {1: 'Caracterização do imóvel avaliando', 2: 'Quantidade mínima de dados', 3: 'Identificação dos dados',
                                   4: 'Extrapolação', 5: 'Significância dos regressores', 6: 'Significância do modelo (F)'}}[r['metodo']]
            lin = [[str(i), nomes[i], AV.ROMANO[g], str(g)] for i, g in r['itens'].items()]
            B.append(('tabela', ['Item', 'Descrição', 'Grau', 'Pontos'], lin, [8, 62, 15, 15]))
        B.append(('ficha', [('Grau de fundamentação', gf + (f" ({r['pontos']} pontos)" if r.get('pontos') else '')),
                            ('Grau de precisão', gp + (f" (amplitude {fa(r['amplitude'] * 100)} %)" if r.get('amplitude') is not None else ''))]))
    # ---- resultado
    h('RESULTADO')
    fic = [('Valor central', AV.moeda(r['valor_central'])), ('Campo de arbítrio (±15 %)', f"{AV.moeda(r['campo_min'])} a {AV.moeda(r['campo_max'])}")]
    if r.get('valor_sem_arredondar'):
        fic.append(('Arredondamento (≤ 1 %)', f"{AV.moeda(r['valor_sem_arredondar'])} → {AV.moeda(vf)}"))
    fic.append(('VALOR DE MERCADO', f'{AV.moeda(vf)} ({extenso_reais(vf)})'))
    B.append(('ficha', fic))
    if cfg.get('justificativa_arbitrio'):
        B.append(('p', 'Justificativa do valor adotado: ' + cfg['justificativa_arbitrio']))
    if pub == 'perito':
        h('RESPOSTAS AOS QUESITOS')
        qs = (cfg.get('pericia') or {}).get('quesitos') or []
        if not qs:
            B.append(('p', f'Quesitos das partes e do Juízo: {AP}'))
        for i, q in enumerate(qs, 1):
            B.append(('pr', [(f"Quesito {q.get('n') or i} ({q.get('parte') or 'parte'}): ", True), (q.get('q') or AP, False)]))
            B.append(('pr', [('Resposta: ', True), (q.get('r') or AP, False)]))
    h('ENCERRAMENTO')
    B.append(('p', f'O presente {TITULO[pub].lower()} foi elaborado com base nos dados e documentos citados, '
                   f'com {cfg.get("paginas_texto") or "as páginas numeradas"}, e vai assinado digitalmente.'))
    B.append(('local', f"{_v(cfg, 'local')}, {_v(cfg, 'data_documento')}."))
    reg = rt.get('registro') or AP
    linhas = [rt.get('nome') or AP, rt.get('titulo') or ('Corretor de Imóveis' if pub == 'corretor' else AP), reg]
    if pub == 'corretor' and rt.get('cnai'):
        linhas.append(f"CNAI {rt['cnai']}")
    if pub != 'corretor':
        linhas.append(f"ART/RRT: {cfg.get('art') or AP}")
    if pub == 'perito':
        linhas.insert(1, 'Perito do Juízo')
    B.append(('assin', linhas))
    if pub == 'corretor' and rt.get('curriculo'):
        B.append(('p', 'Breve currículo do avaliador: ' + rt['curriculo']))
    elif pub == 'corretor':
        B.append(('p', f'Breve currículo do avaliador (art. 5º, VI): {AP}'))
    return B


def gerar(cfg, r, rel, pasta, nome='laudo_avaliacao'):
    os.makedirs(pasta, exist_ok=True)
    B = blocos(cfg, r, rel, pasta)
    pr = SimpleNamespace(cfg={'responsavel': cfg.get('responsavel') or {}, '_logo_rt': cfg.get('_logo_rt')})
    titulo = TITULO[cfg.get('publico', 'engenheiro')].title()
    pdf = MEM.gerar_pdf(pr, os.path.join(pasta, f'{nome}.pdf'), B=B, titulo_doc=titulo)
    docx = MEM.gerar_docx(pr, os.path.join(pasta, f'{nome}.docx'), B=B, titulo_doc=titulo)
    pend = AP in repr(B)
    return pdf, docx, pend
