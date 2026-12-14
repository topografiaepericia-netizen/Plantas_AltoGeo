"""Conteúdo do documento da avaliação – laudo (NBR 14653), PTAM (corretor – Res. COFECI 1.066/2007) e laudo pericial
(CPC art. 473). Monta a sequência de seções a partir das respostas do questionário; a diagramação fica em laudo_doc.py.
Nada é inventado: o texto descritivo sai das respostas do profissional; o que faltar vira [A PREENCHER].
"""
import os

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt                     # noqa: E402

from . import avaliacao as AV                       # noqa: E402
from . import laudo_doc as DOC                     # noqa: E402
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
    fig, ax = plt.subplots(figsize=(7.2, 3.6), dpi=170)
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
        ax.legend(fontsize=7, loc='upper center', bbox_to_anchor=(0.5, -0.24), ncol=2, frameon=False)
    fig.tight_layout()
    cam = os.path.join(pasta, 'grafico_avaliacao.png')
    fig.savefig(cam, bbox_inches='tight', pad_inches=0.08)
    plt.close(fig)
    return cam


# rótulos das perguntas de caracterização (chave → texto)
CAR_URB = [('tipo_imovel', 'Tipo de imóvel'), ('uso_regiao', 'Uso predominante da região'), ('infraestrutura', 'Infraestrutura disponível'),
           ('servicos', 'Serviços e equipamentos próximos'), ('zoneamento', 'Zoneamento (Plano Diretor)'), ('situacao', 'Situação na quadra'),
           ('topografia', 'Topografia'), ('formato', 'Formato'), ('testada', 'Testada (m)'), ('profundidade', 'Profundidade média (m)'),
           ('solo', 'Superfície / solo'), ('pavimentos', 'Nº de pavimentos'), ('padrao', 'Padrão construtivo'), ('idade', 'Idade aparente (anos)'),
           ('conservacao', 'Estado de conservação'), ('dormitorios', 'Dormitórios'), ('banheiros', 'Banheiros'), ('vagas', 'Vagas de garagem'),
           ('acabamentos', 'Acabamentos'), ('outros', 'Outras características')]
CAR_RUR = [('tipo_imovel', 'Tipo de imóvel'), ('acesso', 'Acesso'), ('distancia', 'Distância à sede do município'), ('relevo', 'Relevo'),
           ('solos', 'Solos'), ('capacidade_uso', 'Classe de capacidade de uso'), ('recursos_hidricos', 'Recursos hídricos'),
           ('vegetacao', 'Vegetação / APP / reserva legal'), ('uso_atual', 'Uso atual'), ('benfeitorias', 'Benfeitorias'),
           ('energia', 'Energia elétrica'), ('car', 'CAR'), ('ccir', 'CCIR / NIRF'), ('outros', 'Outras características')]
# itens do checklist de vistoria (NBR 14653-1:2019; 14653-2:2011; 14653-3:2019)
VIST = [('acesso_vistoria', 'Acesso na vistoria'), ('ocupacao', 'Ocupação'), ('habitabilidade', 'Condições de habitabilidade'),
        ('vicios', 'Vícios construtivos aparentes'), ('restricoes', 'Restrições observadas')]
RUR_FIS2 = [('passabilidade', 'Trafegabilidade do acesso no ano agrícola'), ('clima', 'Clima')]
RUR_BEN2 = [('culturas', 'Culturas'), ('melhoramentos', 'Melhoramentos do solo'), ('comunicacao', 'Telefone e internet')]
DIAG = [('desempenho', 'Desempenho do mercado'), ('ofertas', 'Número de ofertas semelhantes'), ('absorcao', 'Absorção pelo mercado'),
        ('liquidez', 'Liquidez do imóvel avaliando'), ('publico', 'Público-alvo'), ('facilitadores', 'Fatores que valorizam'),
        ('limitantes', 'Fatores que desvalorizam')]
JUST_METODO = {
    'fatores': 'Adotou-se o método comparativo direto porque há dados de mercado de imóveis semelhantes em quantidade suficiente; '
               'é o método preferencial pela NBR 14653-1 quando existem esses dados.',
    'regressao': 'Adotou-se o método comparativo direto porque há dados de mercado de imóveis semelhantes em quantidade suficiente para '
                 'o tratamento científico; é o método preferencial pela NBR 14653-1 quando existem esses dados.',
    'evolutivo': 'Adotou-se o método evolutivo, composto pelo valor do terreno e pelo custo de reedição das benfeitorias.',
    'renda': 'Adotou-se o método da capitalização da renda, por se tratar de imóvel cujo valor está ligado à renda que produz.',
}


def _dms(v, eixo):
    a = abs(float(v))
    g = int(a); m = int((a - g) * 60); sg = ((a - g) * 60 - m) * 60
    if sg >= 59.99995:
        sg = 0; m += 1
    if m >= 60:
        m = 0; g += 1
    hem = ('S' if v < 0 else 'N') if eixo == 'lat' else ('O' if v < 0 else 'L')
    return f"{g}°{m:02d}'{fa(sg, 4).rjust(7, '0')}\" {hem}"


def _txt(x):
    if isinstance(x, (list, tuple)):
        return ', '.join(str(i) for i in x if i not in (None, ''))
    return '' if x is None else str(x)


def _pares(d, rotulos):
    return [(rot, _txt(d.get(k))) for k, rot in rotulos if _txt(d.get(k)).strip()]


def blocos(cfg, r, rel, pasta):
    """devolve (elementos, capa, rodapé, cabeçalho, anexos)"""
    pub = cfg.get('publico', 'engenheiro')
    tipo = cfg['tipo']
    im = cfg.get('imovel', {})
    car = cfg.get('caracterizacao') or {}
    rt = cfg.get('responsavel', {})
    pe = cfg.get('pericia') or {}
    vf = r['valor_final']
    area = AV._num(cfg['avaliando']['area'])
    E = []
    n = [0, 0]

    def h1(t):
        n[0] += 1; n[1] = 0
        E.append(('h1', f'{n[0]}  {t}'))

    def h2(t):
        n[1] += 1
        E.append(('h2', f'{n[0]}.{n[1]}  {t}'))

    gf = r.get('grau_fundamentacao') or 0
    gf_txt = AV.ROMANO[gf] if (gf or r.get('pontos') is not None) else AP
    gp_txt = AV.ROMANO.get(r['grau_precisao']) if r.get('grau_precisao') is not None else 'não se aplica'
    # ---------------- quadro-resumo
    res = [('Imóvel', f"{_txt(car.get('tipo_imovel')) or ('Imóvel ' + tipo)} – {_v(im, 'endereco')}"), ('Município/UF', _v(im, 'municipio')),
           ('Matrícula / Registro', _v(im, 'matricula')), ('Proprietário', _v(im, 'proprietario')), ('Solicitante', _v(cfg, 'solicitante', 'nome')),
           ('Finalidade', _v(cfg, 'finalidade')), ('Objetivo', _v(cfg, 'objetivo')), ('Área considerada', f'{fa(area)} m²'),
           ('Método', METODO_TXT[r['metodo']].split(':')[0].split(',')[0]), ('Data da vistoria', _v(im, 'data_vistoria')),
           ('Data de referência', _v(cfg, 'data_referencia'))]
    if pub != 'corretor':
        res += [('Grau de fundamentação', gf_txt), ('Grau de precisão', gp_txt)]
    res += [('Campo de arbítrio', f"{AV.moeda(r['campo_min'])} a {AV.moeda(r['campo_max'])}"),
            ('VALOR DE MERCADO', f'{AV.moeda(vf)} ({extenso_reais(vf)})')]
    if pub == 'perito':
        res.insert(0, ('Processo', _v(pe, 'processo')))
    E.append(('resumo', 'QUADRO-RESUMO DA AVALIAÇÃO', res))

    # ---------------- 1 identificação
    if pub == 'perito':
        h1('IDENTIFICAÇÃO DO PROCESSO E DO OBJETO DA PERÍCIA')
        E.append(('ficha', [('Processo', _v(pe, 'processo')), ('Juízo', _v(pe, 'juizo')), ('Comarca', _v(pe, 'comarca')),
                            ('Partes', _v(pe, 'partes')), ('Objeto da perícia', _v(pe, 'objeto')), ('Perito nomeado', rt.get('nome') or AP)]))
        if pe.get('historico'):
            E.append(('p', pe['historico']))
    h1('SOLICITANTE E RESPONSÁVEL TÉCNICO' if pub != 'corretor' else 'IDENTIFICAÇÃO DO SOLICITANTE')
    fic = [('Solicitante', _v(cfg, 'solicitante', 'nome')), ('CPF/CNPJ', _v(cfg, 'solicitante', 'doc'))]
    if pub != 'corretor':
        fic += [('Responsável técnico', rt.get('nome') or AP), ('Título / registro', f"{rt.get('titulo') or AP} – {rt.get('registro') or AP}"),
                ('ART/RRT', cfg.get('art') or AP)]
    E.append(('ficha', fic))
    # ---------------- 2 finalidade e objetivo
    h1('FINALIDADE, OBJETIVO E DATA DE REFERÊNCIA' if pub != 'corretor' else 'OBJETIVO DO PARECER')
    E.append(('p', f"Este {TITULO[pub].lower()} tem por objetivo {(_v(cfg, 'objetivo')).lower() if cfg.get('objetivo') else AP}, "
                   f"para fins de {(_v(cfg, 'finalidade')).lower() if cfg.get('finalidade') else AP}, na data de referência de {_v(cfg, 'data_referencia')}."))
    # ---------------- 3 pressupostos
    if pub != 'corretor':
        h1('PRESSUPOSTOS, RESSALVAS E FATORES LIMITANTES')
        E.append(('lista', cfg.get('ressalvas') or RESSALVAS_PADRAO))
    # ---------------- localização
    h1('LOCALIZAÇÃO')
    loc = [('Endereço / localização', _v(im, 'endereco')), ('Município/UF', _v(im, 'municipio'))]
    if im.get('lat') is not None and im.get('lon') is not None:
        loc.append(('Coordenadas geográficas (WGS 84)', f"{_dms(im['lat'], 'lat')}  {_dms(im['lon'], 'lon')}"
                    + (f" – obtidas por {im['origem_coord']}" if im.get('origem_coord') else '')))
    elif im.get('coordenadas'):
        loc.append(('Coordenadas', im['coordenadas']))
    if tipo == 'rural' and car.get('distancia'):
        loc.append(('Distância à sede do município', _txt(car['distancia'])))
    E.append(('ficha', loc))
    if tipo == 'rural':
        h2('Itinerário de acesso')
        E.append(('p', im.get('itinerario') or f'Itinerário de acesso a partir da sede do município: {AP}'))
    croquis = cfg.get('_croquis') or []
    if croquis:
        h2('Croqui de localização')
        for cam, leg in croquis:
            E.append(('img', cam, 15.5, leg))
    # ---------------- imóvel
    h1('IDENTIFICAÇÃO E CARACTERIZAÇÃO DO IMÓVEL')
    h2('Documentação')
    doc = [('Proprietário', _v(im, 'proprietario')), ('Matrícula / Registro de Imóveis', _v(im, 'matricula')),
           ('Inscrição imobiliária' if tipo == 'urbano' else 'CCIR / NIRF / CAR', _v(im, 'inscricao')),
           ('Área do terreno', f"{fa(AV._num(im['area_terreno']))} m²" if im.get('area_terreno') else AP)]
    if im.get('area_construida'):
        doc.append(('Área construída', f"{fa(AV._num(im['area_construida']))} m²"))
    E.append(('ficha', doc))
    if tipo == 'urbano':
        reg = _pares(car, CAR_URB[1:5])
        if reg:
            h2('Região e entorno')
            E.append(('ficha', reg))
        ter = _pares(car, CAR_URB[5:11])
        h2('Terreno')
        E.append(('ficha', ter) if ter else ('p', f'Características do terreno (situação, topografia, formato, testada): {AP}'))
        edi = _pares(car, CAR_URB[11:19])
        if edi or im.get('area_construida'):
            h2('Benfeitorias')
            E.append(('ficha', edi) if edi else ('p', f'Características das benfeitorias: {AP}'))
    else:
        fis = [x for x in _pares(car, CAR_RUR[1:9]) if x[0] != 'Distância à sede do município'] + _pares(car, RUR_FIS2)
        h2('Aspectos físicos')
        E.append(('ficha', fis) if fis else ('p', f'Acesso, relevo, solos, capacidade de uso e recursos hídricos: {AP}'))
        ben = _pares(car, CAR_RUR[9:13]) + _pares(car, RUR_BEN2)
        if ben:
            h2('Benfeitorias e documentação rural')
            E.append(('ficha', ben))
    if car.get('outros'):
        E.append(('p', car['outros']))
    if im.get('descricao'):
        E.append(('p', im['descricao']))
    # ---------------- vistoria e fotos
    fotos = cfg.get('_fotos') or []
    h1('VISTORIA E RELATÓRIO FOTOGRÁFICO' if fotos else 'VISTORIA')
    E.append(('p', f"A vistoria do imóvel foi realizada em {_v(im, 'data_vistoria')}"
                   + (f" por {im['vistoria_por']}" if im.get('vistoria_por') else '')
                   + (f", acompanhada por {im['acompanhante']}" if im.get('acompanhante') else '') + '.'
                   + (' Seguem as fotografias obtidas.' if fotos else '')))
    vis = _pares(car, VIST)
    if vis:
        E.append(('ficha', vis))
    acv = _txt(car.get('acesso_vistoria'))
    if acv and acv not in ('Interna e externa', 'Toda a área'):
        mot = _txt(car.get('motivo_acesso'))
        E.append(('p', ('Não foi possível vistoriar o interior do imóvel' if acv.startswith('Somente externa') else 'A vistoria abrangeu apenas parte do imóvel')
                       + (f" ({mot})" if mot else '') + '. As características não vistoriadas foram consideradas a partir das informações disponíveis.'))
    if fotos:
        E.append(('fotos', fotos, 0))
    # ---------------- 5 diagnóstico
    dg = cfg.get('diagnostico_q') or {}
    if pub != 'corretor' or dg:
        h1('DIAGNÓSTICO DE MERCADO')
        pares = _pares(dg, DIAG)
        if pares:
            E.append(('ficha', pares))
        if cfg.get('diagnostico'):
            E.append(('p', cfg['diagnostico']))
        if not pares and not cfg.get('diagnostico'):
            E.append(('p', f'Desempenho do mercado, número de ofertas, absorção e liquidez: {AP}'))
    # ---------------- 6 metodologia
    h1('METODOLOGIA')
    E.append(('p', METODO_TXT[r['metodo']] + ', conforme ' + AV.NORMAS[tipo] + '.'))
    E.append(('p', cfg.get('justificativa_metodo') or JUST_METODO[r['metodo']]))
    if pub == 'corretor':
        E.append(('p', 'Parecer elaborado com base no art. 3º da Lei nº 6.530/1978 e nos arts. 4º a 6º da Resolução COFECI nº 1.066/2007.'))
    if pub == 'perito':
        E.append(('p', 'Laudo elaborado em atenção ao art. 473 do Código de Processo Civil.'))
    # ---------------- 7 pesquisa e cálculo
    if r['metodo'] in ('fatores', 'regressao'):
        h1('PESQUISA DE MERCADO – DADOS COMPARATIVOS')
        A = AV.preparar_amostras(cfg, {'erros': [], 'avisos': [], 'pendencias': []})
        usados = set(r['ativos'] if r['metodo'] == 'fatores' else r['ids'])
        E.append(('p', f'Foram pesquisados {len(A)} dados de mercado de imóveis semelhantes, identificados abaixo com fonte e data. '
                       'Os valores de oferta foram ajustados pelo fator de oferta indicado.'))
        attrs = sorted({k for a in A for k in a['attrs'] if k != 'area'})
        lin = [[a['id'], 'oferta' if a['natureza'] == 'oferta' else 'transação', a['endereco'] or '–', fa(a['area']), fa(a['valor']),
                fa(a['fo']), fa(a['unit'])] + [fa(a['attrs'][k], 2) if a['attrs'].get(k) is not None else '–' for k in attrs]
               + [f"{a['fonte']} ({a['data']})"] for a in A]
        E.append(('tabela', ['Nº', 'Natureza', 'Endereço', 'Área (m²)', 'Valor (R$)', 'F. oferta', 'R$/m²'] + attrs + ['Fonte (data)'], lin,
                  [5, 8, 14, 9, 14, 6, 10] + [7] * len(attrs) + [20]))
        if any(a['id'] not in usados for a in A):
            E.append(('p', 'Dados não utilizados no cálculo final: ' + ', '.join(a['id'] for a in A if a['id'] not in usados) + '.'))
        if cfg.get('_mapa'):
            E.append(('img', cfg['_mapa'], 15, 'Localização do imóvel avaliando e dos dados de mercado'))
    h1('TRATAMENTO DOS DADOS E CÁLCULO DO VALOR' if r['metodo'] in ('fatores', 'regressao') else 'CÁLCULO DO VALOR')
    if r['metodo'] == 'fatores':
        fs = []
        if r['expoente_area'] is not None:
            fs.append(f"fator área = (área da amostra ÷ área do avaliando) elevado a {fa(r['expoente_area'], 3)}")
        fs += [f'fator {k} = índice do avaliando ÷ índice da amostra' for k in r['indices']]
        E.append(('p', 'Os valores unitários foram homogeneizados para a situação do imóvel avaliando pelos fatores: '
                       + ('; '.join(fs) if fs else 'nenhum (amostra homogênea)') + '. A amostra foi saneada pelo critério de Chauvenet.'))
        nomes = list(r['linhas'][0]['fatores'].keys()) if r['linhas'] else []
        lin = [[l['id'], fa(l['unit'])] + [fa(l['fatores'][k], 4) for k in nomes] + [fa(l['conjunto'], 4), fa(l['homog']),
                                                                                  'sim' if l['id'] in r['ativos'] else 'excluída'] for l in r['linhas']]
        E.append(('tabela', ['Nº', 'R$/m²'] + [f'F {k}' for k in nomes] + ['Conjunto', 'R$/m² homog.', 'Utilizada'], lin,
                  [7, 13] + [round(50 / max(len(nomes), 1))] * len(nomes) + [11, 13, 11]))
        for i, d, dc in r['excluidos']:
            E.append(('p', f'O dado {i} foi excluído pelo critério de Chauvenet: afastamento de {fa(d, 3)} desvios-padrão, acima do limite de {fa(dc, 3)}.'))
        E.append(('ficha', [('Dados utilizados', str(len(r['ativos']))), ('Média homogeneizada', f"R$ {fa(r['media'])}/m²"),
                            ('Desvio-padrão', f"R$ {fa(r['desvio'])}/m²"), ('Coeficiente de variação', f"{fa(r['cv'] * 100)} %"),
                            ('t de Student (80 %, n − 1)', fa(r['t'], 4)),
                            ('Intervalo de confiança de 80 %', f"R$ {fa(r['ic_inf'])}/m² a R$ {fa(r['ic_sup'])}/m²"),
                            ('Valor = média × área', f"R$ {fa(r['media'])}/m² × {fa(area)} m² = {AV.moeda(r['valor_central'])}")]))
        E.append(('img', _grafico(r, pasta), 15, 'Valores unitários homogeneizados, média e intervalo de confiança de 80 %'))
    elif r['metodo'] == 'regressao':
        dep = 'valor unitário (R$/m²)' if r['dependente'] == 'unitario' else 'valor total (R$)'
        eq = f"{r['transf_y'].replace('x', 'Y')} = {fa(r['coef'][0], 6)}" + ''.join(
            f" {'+' if c >= 0 else '−'} {fa(abs(c), 6)} × {r['transf_x'][v].replace('x', v)}" for v, c in zip(r['variaveis'], r['coef'][1:]))
        E.append(('p', f'Variável dependente: {dep}. Variáveis independentes: {", ".join(r["variaveis"])}. Entre as transformações testadas, '
                       'adotou-se a de maior coeficiente de determinação ajustado com todos os regressores significativos. Modelo:'))
        E.append(('destaque', eq))
        lin = [['Intercepto', fa(r['coef'][0], 6), fa(r['t'][0], 3), f"{fa(r['p_t'][0] * 100, 2)} %"]]
        lin += [[f"{v} ({r['transf_x'][v]})", fa(c, 6), fa(t, 3), f'{fa(p * 100, 2)} %'] for v, c, t, p in
                zip(r['variaveis'], r['coef'][1:], r['t'][1:], r['p_t'][1:])]
        E.append(('tabela', ['Variável', 'Coeficiente', 't calculado', 'Significância'], lin, [34, 24, 21, 21]))
        E.append(('ficha', [('Dados utilizados (n) / variáveis (k)', f"{r['n']} / {r['k']}"), ('Correlação (r)', fa(r['r'], 4)),
                            ('Determinação (R²) / R² ajustado', f"{fa(r['r2'], 4)} / {fa(r['r2a'], 4)}"),
                            ('F calculado / significância', f"{fa(r['F'], 2)} / {fa(r['p_F'] * 100, 4)} %"),
                            ('Resíduos padronizados em ±1 / ±1,64 / ±1,96', ' / '.join(f"{fa(r['normalidade'][k] * 100, 0)} %" for k in (1.0, 1.64, 1.96))
                             + ' (normal: 68 / 90 / 95 %)'),
                            ('Possíveis outliers (|resíduo| > 2)', ', '.join(r['outliers']) or 'nenhum'),
                            ('Intervalo de confiança de 80 %', f"{AV.moeda(r['ic_inf_total'])} a {AV.moeda(r['ic_sup_total'])}")]))
        E.append(('img', _grafico(r, pasta), 13, 'Valores observados × valores estimados pelo modelo'))
    elif r['metodo'] == 'evolutivo':
        E.append(('ficha', [('Valor do terreno', AV.moeda(r['valor_terreno'])), ('Área equivalente de construção', f"{fa(r['area_equivalente'])} m²"),
                            ('Custo unitário', f"{AV.moeda(r['custo_unitario'])}/m² – {r['fonte_custo']}"), ('BDI', f"{fa(r['bdi'])} %"),
                            ('Custo de reedição', AV.moeda(r['custo_reedicao'])),
                            ('Idade aparente / vida útil', f"{fa(r['idade'], 0)} / {fa(r['vida_util'], 0)} anos"),
                            ('Estado de conservação (Heidecke)', f"{r['estado']} – {AV.HEIDECKE[r['estado']][0]}"),
                            ('Valor residual', f"{fa(r['residual'])} %"), ('Coeficiente de Ross-Heidecke', fa(r['k_ross_heidecke'], 4)),
                            ('Fator de depreciação', fa(r['foc'], 4)), ('Benfeitorias depreciadas', AV.moeda(r['benfeitorias'])),
                            ('Fator de comercialização', fa(r['fc'], 3)), ('Valor = (terreno + benfeitorias) × FC', AV.moeda(r['central']))]))
    elif r['metodo'] == 'renda':
        E.append(('ficha', [('Renda mensal', AV.moeda(r['renda_mensal'])), ('Renda bruta anual', AV.moeda(r['renda_bruta_anual'])),
                            ('Vacância', f"{fa(r['vacancia'])} %"), ('Despesas', f"{fa(r['despesas'])} %"),
                            ('Renda líquida anual', AV.moeda(r['renda_liquida_anual'])), ('Taxa de capitalização', f"{fa(r['taxa'])} % a.a. – {r['fonte_taxa']}"),
                            ('Valor = renda líquida ÷ taxa', AV.moeda(r['central']))]))
    # ---------------- especificação
    if pub != 'corretor':
        h1('ESPECIFICAÇÃO DA AVALIAÇÃO')
        if r.get('itens'):
            nomes = {'fatores': {1: 'Caracterização do imóvel avaliando', 2: 'Quantidade mínima de dados de mercado', 3: 'Identificação dos dados de mercado',
                                 4: 'Intervalo admissível de ajuste para o conjunto de fatores'},
                     'regressao': {1: 'Caracterização do imóvel avaliando', 2: 'Quantidade mínima de dados de mercado', 3: 'Identificação dos dados de mercado',
                                   4: 'Extrapolação', 5: 'Nível de significância dos regressores', 6: 'Nível de significância do modelo (teste F)'}}[r['metodo']]
            E.append(('tabela', ['Item', 'Descrição', 'Grau', 'Pontos'], [[str(i), nomes[i], AV.ROMANO[g], str(g)] for i, g in r['itens'].items()], [8, 62, 15, 15]))
        E.append(('ficha', [('Grau de fundamentação', gf_txt + (f" ({r['pontos']} pontos)" if r.get('pontos') else '')),
                            ('Grau de precisão', gp_txt + (f" – amplitude de {fa(r['amplitude'] * 100)} %" if r.get('amplitude') is not None else ''))]))
    # ---------------- resultado
    h1('CONCLUSÃO')
    fic = [('Valor central', AV.moeda(r['valor_central'])), ('Campo de arbítrio (±15 %)', f"{AV.moeda(r['campo_min'])} a {AV.moeda(r['campo_max'])}")]
    if r.get('valor_sem_arredondar'):
        fic.append(('Arredondamento (até 1 %)', f"{AV.moeda(r['valor_sem_arredondar'])} → {AV.moeda(vf)}"))
    E.append(('ficha', fic))
    if cfg.get('justificativa_arbitrio'):
        E.append(('p', 'Justificativa do valor adotado: ' + cfg['justificativa_arbitrio']))
    E.append(('p', f"Considerando o exposto, atribui-se ao imóvel, na data de referência de {_v(cfg, 'data_referencia')}, o valor de mercado de:"))
    E.append(('destaque', f'{AV.moeda(vf)}\n({extenso_reais(vf)})'.replace('\n', ' ')))
    if pub == 'perito':
        h1('RESPOSTAS AOS QUESITOS')
        qs = pe.get('quesitos') or []
        if not qs:
            E.append(('p', f'Quesitos das partes e do Juízo: {AP}'))
        grupos = {}
        for q in qs:
            grupos.setdefault(q.get('parte') or 'Quesitos', []).append(q)
        for parte, lst in grupos.items():
            h2(f'Quesitos – {parte}')
            for i, q in enumerate(lst, 1):
                E.append(('p', f"<b>{i}.</b> {q.get('q') or AP}".replace('<b>', '').replace('</b>', '')))
                E.append(('p', f"Resposta: {q.get('r') or AP}"))
    # ---------------- encerramento
    h1('ENCERRAMENTO')
    if pub == 'corretor':
        E.append(('p', 'Breve currículo do avaliador: ' + (rt.get('curriculo') or AP)))
    E.append(('p', f"Nada mais havendo a relatar, encerra-se o presente {TITULO[pub].lower()}, assinado digitalmente."))
    E.append(('p', f"{_v(cfg, 'local')}, {_v(cfg, 'data_documento')}."))
    linhas = [rt.get('nome') or AP]
    if pub == 'perito':
        linhas.append('Perito do Juízo')
    linhas.append(f"{rt.get('titulo') or ('Corretor de Imóveis' if pub == 'corretor' else AP)} – {rt.get('registro') or AP}")
    if pub == 'corretor' and rt.get('cnai'):
        linhas.append(f"CNAI {rt['cnai']}")
    if pub != 'corretor':
        linhas.append(f"ART/RRT {cfg.get('art') or AP}")
    E.append(('assin', linhas))
    anexos = cfg.get('_anexos') or []
    if anexos:
        h1('ANEXOS')
        E.append(('lista', [f'Anexo {i} – {t}' for i, (_, t) in enumerate(anexos, 1)]))
    # ---------------- capa
    sub = ('Imóvel rural' if tipo == 'rural' else 'Imóvel urbano') + (f" – {_txt(car.get('tipo_imovel'))}" if car.get('tipo_imovel') else '')
    capa = {'titulo': TITULO[pub], 'subtitulo': sub, 'logo': cfg.get('_logo_rt'), 'empresa': rt.get('empresa') or rt.get('nome') or '',
            'foto': fotos[0][0] if fotos else None, 'autor': rt.get('nome') or '',
            'ficha': ([('Processo', _v(pe, 'processo')), ('Juízo', _v(pe, 'juizo'))] if pub == 'perito' else [])
            + [('Imóvel', _v(im, 'endereco')), ('Município/UF', _v(im, 'municipio')), ('Matrícula', _v(im, 'matricula')),
               ('Solicitante', _v(cfg, 'solicitante', 'nome')),
               ('Avaliador' if pub != 'perito' else 'Perito', f"{rt.get('nome') or AP} – {rt.get('registro') or AP}")],
            'local_data': f"{_v(cfg, 'local')}, {_v(cfg, 'data_documento')}"}
    rod = ' – '.join(x for x in (rt.get('nome'), rt.get('registro'), rt.get('telefone'), rt.get('email')) if x)
    cab = (TITULO[pub], (f"Processo {pe['processo']}" if pub == 'perito' and pe.get('processo') else _txt(im.get('endereco'))))
    return E, capa, rod, cab, anexos


def gerar(cfg, r, rel, pasta, nome='laudo_avaliacao'):
    os.makedirs(pasta, exist_ok=True)
    E, capa, rod, cab, anexos = blocos(cfg, r, rel, pasta)
    pdf = DOC.pdf(E, os.path.join(pasta, f'{nome}.pdf'), capa, rod, cab, anexos)
    docx = DOC.docx(E, os.path.join(pasta, f'{nome}.docx'), capa, rod, cab, anexos)
    pend = AP in repr(E) or AP in repr(capa)
    return pdf, docx, pend
