"""Avaliação de imóveis – Geoprancha (laudo NBR 14653, PTAM do corretor e laudo pericial de avaliação).

Métodos (o profissional escolhe):
  • fatores   – comparativo direto com tratamento por fatores (homogeneização + saneamento de Chauvenet)
  • regressao – comparativo direto com inferência estatística (regressão linear múltipla, MQO)
  • evolutivo – valor do terreno + custo de reedição das benfeitorias (Ross-Heidecke) × fator de comercialização
  • renda     – capitalização da renda líquida

Regras:
  • nenhum dado de mercado é inventado: cada amostra vem do profissional (ou de sugestão da internet que ele aprovou),
    com fonte e data; o que faltar sai como [A PREENCHER];
  • o resultado não é arredondado, salvo se o profissional pedir (NBR 14653-1 admite arredondar até 1 %);
  • graus de fundamentação/precisão calculados pelas tabelas da NBR 14653-2:2011 (urbano); no rural (NBR 14653-3:2019)
    o sistema calcula os itens objetivos e o enquadramento global é declarado pelo responsável técnico.
"""
import itertools
import math

import numpy as np
from scipy import stats

from .calc import fa

AP = '[A PREENCHER]'
NORMAS = {
    'urbano': 'ABNT NBR 14653-1:2019 (Procedimentos gerais) e ABNT NBR 14653-2:2011 (Imóveis urbanos)',
    'rural': 'ABNT NBR 14653-1:2019 (Procedimentos gerais) e ABNT NBR 14653-3:2019 (Imóveis rurais e seus componentes)',
}

# ------------------------------------------------------------------ tabelas da NBR 14653-2:2011 (urbano)
# Regressão (Tabela 1/2): quantidade mínima, significância dos regressores (bicaudal), teste F; enquadramento 16/10/6 pontos
REG_URB = {'n': {3: 6, 2: 4, 1: 3}, 'alfa_t': {3: .10, 2: .20, 1: .30}, 'alfa_f': {3: .01, 2: .02, 1: .05},
           'pontos': {3: 16, 2: 10, 1: 6}, 'obrig': (2, 4, 5, 6)}
# Fatores (Tabela 3/4): quantidade mínima 12/5/3; intervalo do conjunto de fatores; enquadramento 10/6/4 pontos
FAT_URB = {'n': {3: 12, 2: 5, 1: 3}, 'int': {3: (.80, 1.25), 2: (.50, 2.00), 1: (.40, 2.50)},
           'pontos': {3: 10, 2: 6, 1: 4}, 'obrig': (2, 4)}
# Precisão (Tabela 5): amplitude do intervalo de confiança de 80 % em torno da estimativa central
PRECISAO = {3: .30, 2: .40, 1: .50}
# Rural (NBR 14653-3:2019): quantidade mínima na regressão 4(k+1)/3(k+1)/2(k+1); fatores 12/5/3
REG_RUR = {'n': {3: 4, 2: 3, 1: 2}, 'alfa_t': {3: .10, 2: .20, 1: .30}, 'alfa_f': {3: .01, 2: .02, 1: .05}}
FAT_RUR = {'n': {3: 12, 2: 5, 1: 3}}
ROMANO = {0: 'sem enquadramento', 1: 'I', 2: 'II', 3: 'III'}

# Ross-Heidecke: coeficiente de Heidecke (fração depreciada) por estado de conservação
HEIDECKE = {'a': ('Novo', 0.0), 'b': ('Entre novo e regular', .0032), 'c': ('Regular', .0252),
            'd': ('Entre regular e reparos simples', .0809), 'e': ('Reparos simples', .1810),
            'f': ('Entre reparos simples e importantes', .3320), 'g': ('Reparos importantes', .5260),
            'h': ('Entre reparos importantes e sem valor', .7520), 'i': ('Sem valor', 1.0)}


def moeda(v):
    return 'R$ ' + fa(v)


def _num(v):
    if v is None or v == '':
        return None
    if isinstance(v, (int, float)):
        return float(v)
    t = str(v).strip().replace('R$', '').replace(' ', '')
    if ',' in t:
        t = t.replace('.', '').replace(',', '.')
    return float(t)


# ================================================================== amostras
def preparar_amostras(cfg, rel):
    """normaliza as amostras; valor unitário = valor × fator de oferta / área"""
    out = []
    fo_pad = _num(cfg.get('fator_oferta'))
    for i, a in enumerate(cfg.get('amostras', [])):
        if a.get('excluir'):
            continue
        try:
            v, ar = _num(a.get('valor')), _num(a.get('area'))
        except ValueError:
            rel['erros'].append(f"Amostra {a.get('id', i + 1)}: valor ou área inválido.")
            continue
        if not v or not ar or ar <= 0:
            rel['erros'].append(f"Amostra {a.get('id', i + 1)}: falta valor ou área.")
            continue
        natureza = a.get('natureza', 'oferta')
        fo = _num(a.get('fator_oferta'))
        if fo is None:
            fo = (fo_pad if fo_pad is not None else None) if natureza == 'oferta' else 1.0
        if fo is None:
            fo = 1.0
            rel['pendencias'].append(f"Amostra {a.get('id', i + 1)} é oferta e não foi informado o fator de oferta (adotado 1,00 até ser informado).")
        if not a.get('fonte'):
            rel['pendencias'].append(f"Amostra {a.get('id', i + 1)}: informe a fonte (anunciante/telefone/link).")
        attrs = {}
        for k, x in (a.get('atributos') or {}).items():
            try:
                attrs[k] = _num(x)
            except ValueError:
                rel['erros'].append(f"Amostra {a.get('id', i + 1)}: atributo {k} inválido ({x}).")
        attrs.setdefault('area', ar)
        out.append({'id': str(a.get('id', i + 1)), 'fonte': a.get('fonte') or AP, 'data': a.get('data') or AP, 'natureza': natureza,
                    'endereco': a.get('endereco') or '', 'valor': v, 'area': ar, 'fo': fo, 'unit': v * fo / ar, 'attrs': attrs,
                    'foto': bool(a.get('foto')), 'vistoriado': bool(a.get('vistoriado')), 'lat': a.get('lat'), 'lon': a.get('lon')})
    return out


def _grau_por_limite(valor, limites, maior_melhor=True):
    for g in (3, 2, 1):
        if (valor >= limites[g]) if maior_melhor else (valor <= limites[g]):
            return g
    return 0


def _ic80_media(x):
    n = len(x)
    m, s = float(np.mean(x)), float(np.std(x, ddof=1)) if n > 1 else 0.0
    t = float(stats.t.ppf(0.90, n - 1)) if n > 1 else float('nan')
    meia = t * s / math.sqrt(n) if n > 1 else float('nan')
    return m, s, t, m - meia, m + meia


def _precisao(central, inf, sup):
    amp = (sup - inf) / central if central else float('inf')
    return amp, next((g for g in (3, 2, 1) if amp <= PRECISAO[g]), 0)


def _enquadrar(itens, tab):
    """itens: {nº: grau}. Soma de pontos e itens obrigatórios (NBR 14653-2)."""
    pts = sum(itens.values())
    for g in (3, 2, 1):
        if pts < tab['pontos'][g]:
            continue
        if g == 3 and not (all(itens[i] == 3 for i in tab['obrig']) and all(v >= 2 for v in itens.values())):
            continue
        if g == 2 and not (all(itens[i] >= 2 for i in tab['obrig']) and all(v >= 1 for v in itens.values())):
            continue
        if g == 1 and not all(v >= 1 for v in itens.values()):
            continue
        return pts, g
    return pts, 0


# ================================================================== tratamento por fatores
def fatores(cfg, A, rel):
    """homogeneização: F_área = (A_amostra/A_avaliando)^n; índices: F = índice_avaliando / índice_amostra"""
    av = cfg.get('avaliando', {})
    a_av = _num(av.get('area'))
    if not a_av:
        rel['erros'].append('Informe a área do imóvel avaliando.')
        return None
    n_exp = _num(cfg.get('expoente_area'))
    usar_area = n_exp not in (None, 0)
    indices = [k for k in cfg.get('indices', []) if k != 'area']
    linhas = []
    for a in A:
        fs = {}
        if usar_area:
            fs['área'] = (a['area'] / a_av) ** n_exp
        for k in indices:
            ia, ii = _num((av.get('atributos') or {}).get(k)), a['attrs'].get(k)
            if ia is None or ii in (None, 0):
                rel['erros'].append(f"Fator {k}: falta o índice do avaliando ou da amostra {a['id']}.")
                return None
            fs[k] = ia / ii
        conj = math.prod(fs.values()) if fs else 1.0
        linhas.append(dict(a, fatores=fs, conjunto=conj, homog=a['unit'] * conj))
    # saneamento – critério de Chauvenet (iterativo, um dado por vez)
    ativos = list(linhas)
    excl = []
    while len(ativos) >= 3:
        x = np.array([l['homog'] for l in ativos])
        m, s = x.mean(), x.std(ddof=1)
        if s == 0:
            break
        d = np.abs(x - m) / s
        dcrit = float(stats.norm.ppf(1 - 1 / (4 * len(ativos))))
        j = int(np.argmax(d))
        if d[j] <= dcrit:
            break
        excl.append((ativos[j]['id'], float(d[j]), dcrit))
        ativos.pop(j)
    if len(ativos) < 3:
        rel['erros'].append('Menos de 3 dados de mercado depois do saneamento: não é possível aplicar o método.')
        return None
    x = np.array([l['homog'] for l in ativos])
    m, s, t, inf, sup = _ic80_media(x)
    amp, gp = _precisao(m, inf, sup)
    # fundamentação
    rural = cfg.get('tipo') == 'rural'
    n = len(ativos)
    it = {1: int(cfg.get('grau_caracterizacao', 2))}
    it[2] = _grau_por_limite(n, (FAT_RUR if rural else FAT_URB)['n'])
    todos_attrs = all(all(a['attrs'].get(k) is not None for k in indices) for a in ativos)
    it[3] = 3 if todos_attrs and all(a['foto'] and a['vistoriado'] for a in ativos) else 2 if todos_attrs else 1
    cj = [l['conjunto'] for l in ativos]
    lim = FAT_URB['int']
    if n < 5:
        it[4] = 3 if all(lim[3][0] <= c <= lim[3][1] for c in cj) else 0
    else:
        it[4] = next((g for g in (3, 2, 1) if all(lim[g][0] <= c <= lim[g][1] for c in cj)), 0)
    if it[4] == 0:
        rel['avisos'].append('Há dado com conjunto de fatores fora do intervalo admissível (0,40 a 2,50; com menos de 5 dados, '
                             '0,80 a 1,25): retire o dado ou revise os fatores.')
    if rural:
        pts, gf = None, int(cfg.get('grau_fundamentacao_declarado') or 0)
        if not gf:
            rel['pendencias'].append('Rural: informe o enquadramento global de fundamentação (NBR 14653-3:2019, Tabelas 4 e 5); '
                                     'o sistema calculou apenas os itens objetivos.')
    else:
        pts, gf = _enquadrar(it, FAT_URB)
    return {'metodo': 'fatores', 'linhas': linhas, 'ativos': [l['id'] for l in ativos], 'excluidos': excl,
            'media': m, 'desvio': s, 'cv': s / m if m else 0, 't': t, 'ic_inf': inf, 'ic_sup': sup, 'amplitude': amp,
            'grau_precisao': gp, 'itens': it, 'pontos': pts, 'grau_fundamentacao': gf, 'unit_central': m,
            'area_avaliando': a_av, 'expoente_area': n_exp if usar_area else None, 'indices': indices}


# ================================================================== regressão linear
TRANSF = {'x': (lambda v: v, lambda v: v), 'ln(x)': (np.log, np.exp), '1/x': (lambda v: 1 / v, lambda v: 1 / v),
          'x²': (lambda v: v ** 2, np.sqrt)}


def _ajustar(Y, X):
    n, p = X.shape
    XtX_inv = np.linalg.pinv(X.T @ X)
    b = XtX_inv @ X.T @ Y
    yh = X @ b
    res = Y - yh
    gl = n - p
    sse = float(res @ res)
    s2 = sse / gl if gl > 0 else float('nan')
    sst = float(((Y - Y.mean()) ** 2).sum())
    r2 = 1 - sse / sst if sst else 0.0
    r2a = 1 - (1 - r2) * (n - 1) / gl if gl > 0 else float('nan')
    ep = np.sqrt(np.diag(XtX_inv) * s2)
    tt = b / ep
    pt = 2 * (1 - stats.t.cdf(np.abs(tt), gl))
    k = p - 1
    F = ((sst - sse) / k) / s2 if k and s2 > 0 else float('nan')
    pF = float(1 - stats.f.cdf(F, k, gl)) if k else float('nan')
    return dict(b=b, yh=yh, res=res, gl=gl, s2=s2, r2=r2, r2a=r2a, ep=ep, t=tt, pt=pt, F=F, pF=pF, inv=XtX_inv)


def regressao(cfg, A, rel):
    """y = valor unitário (padrão) ou total; escolhe as transformações pelo maior R² ajustado com todos os regressores
    significativos (ou o profissional fixa as transformações)."""
    av = cfg.get('avaliando', {})
    vars_ = [v for v in cfg.get('variaveis', []) if v]
    if not vars_:
        rel['erros'].append('Escolha as variáveis independentes do modelo.')
        return None
    dep = cfg.get('dependente', 'unitario')
    rural = cfg.get('tipo') == 'rural'
    xav = {}
    for v in vars_:
        val = _num(av.get('area')) if v == 'area' else _num((av.get('atributos') or {}).get(v))
        if val is None:
            rel['erros'].append(f'Falta o valor da variável "{v}" no imóvel avaliando.')
            return None
        xav[v] = val
    A = [a for a in A if all(a['attrs'].get(v) is not None for v in vars_)]
    k = len(vars_)
    if len(A) < (REG_RUR if rural else REG_URB)['n'][1] * (k + 1):
        rel['erros'].append(f'Dados insuficientes: {len(A)} amostras completas para {k} variável(is); '
                            f'mínimo {(REG_RUR if rural else REG_URB)["n"][1] * (k + 1)} (grau I).')
        return None
    yv = np.array([a['unit'] if dep == 'unitario' else a['valor'] * a['fo'] for a in A])
    Xv = {v: np.array([a['attrs'][v] for a in A], dtype=float) for v in vars_}
    fixas = cfg.get('transformacoes') or {}

    def opcoes(arr):
        return [t for t in TRANSF if not ((t in ('ln(x)', '1/x')) and (arr <= 0).any())]
    cand_y = [fixas['y']] if fixas.get('y') else opcoes(yv)
    cand_x = [[fixas[v]] if fixas.get(v) else opcoes(Xv[v]) for v in vars_]
    alfa_lim = (REG_RUR if rural else REG_URB)['alfa_t'][1]
    melhor = None
    for ty in cand_y:
        Y = TRANSF[ty][0](yv)
        for combo in itertools.product(*cand_x):
            X = np.column_stack([np.ones(len(A))] + [TRANSF[tx][0](Xv[v]) for v, tx in zip(vars_, combo)])
            try:
                r = _ajustar(Y, X)
            except Exception:                            # noqa: BLE001
                continue
            if not np.isfinite(r['r2a']):
                continue
            ok = bool((r['pt'][1:] <= alfa_lim).all())
            chave = (ok, r['r2a'])
            if melhor is None or chave > melhor[0]:
                melhor = (chave, ty, combo, r, X, Y)
    if melhor is None:
        rel['erros'].append('Não foi possível ajustar o modelo (verifique as variáveis).')
        return None
    _, ty, combo, r, X, Y = melhor
    # outliers: resíduo padronizado > 2
    rp = r['res'] / math.sqrt(r['s2'])
    outl = [A[i]['id'] for i in range(len(A)) if abs(rp[i]) > 2]
    if outl:
        rel['avisos'].append('Resíduo padronizado acima de 2 nas amostras ' + ', '.join(outl) + ': verifique se são outliers '
                             '(exclua marcando a amostra e gere de novo).')
    normal = {lim: float(np.mean(np.abs(rp) <= lim)) for lim in (1.0, 1.64, 1.96)}
    # estimativa no ponto do avaliando
    x0 = np.array([1.0] + [TRANSF[tx][0](np.array([xav[v]]))[0] for v, tx in zip(vars_, combo)])
    y0 = float(x0 @ r['b'])
    ep0 = math.sqrt(float(x0 @ r['inv'] @ x0) * r['s2'])
    tc = float(stats.t.ppf(0.90, r['gl']))
    inv_y = TRANSF[ty][1]
    vals = sorted([float(inv_y(np.array([y0 - tc * ep0]))[0]), float(inv_y(np.array([y0 + tc * ep0]))[0])])
    central = float(inv_y(np.array([y0]))[0])
    amp, gp = _precisao(central, vals[0], vals[1])
    # extrapolação (item 4 urbano)
    extrap = []
    for v in vars_:
        lo, hi = float(Xv[v].min()), float(Xv[v].max())
        if xav[v] < lo or xav[v] > hi:
            cond_a = xav[v] <= 2 * hi and xav[v] >= lo / 2
            extrap.append((v, lo, hi, xav[v], cond_a))
    # fundamentação
    n = len(A)
    tab = REG_RUR if rural else REG_URB
    it = {1: int(cfg.get('grau_caracterizacao', 2)),
          2: next((g for g in (3, 2, 1) if n >= tab['n'][g] * (k + 1)), 0)}
    todos = all(a['foto'] and a['vistoriado'] for a in A)
    it[3] = 3 if todos else 2
    if not extrap:
        it[4] = 3
    else:
        # condição b (valor estimado até 15 % além do valor no limite amostral) – verificada na variável extrapolada
        conds = []
        for v, lo, hi, x, ca in extrap:
            xl = dict(xav); xl[v] = hi if x > hi else lo
            xl0 = np.array([1.0] + [TRANSF[tx][0](np.array([xl[w]]))[0] for w, tx in zip(vars_, combo)])
            vl = float(inv_y(np.array([float(xl0 @ r['b'])]))[0])
            conds.append(ca and abs(central - vl) / vl <= 0.15)
        it[4] = 2 if (len(extrap) == 1 and all(conds)) else 1 if all(conds) else 0
        rel['avisos'].append('Extrapolação em ' + ', '.join(f'{e[0]} (avaliando {fa(e[3])} fora de {fa(e[1])} a {fa(e[2])})' for e in extrap) + '.')
    pmax = float(r['pt'][1:].max())
    it[5] = next((g for g in (3, 2, 1) if pmax <= tab['alfa_t'][g]), 0)
    it[6] = next((g for g in (3, 2, 1) if r['pF'] <= tab['alfa_f'][g]), 0)
    if rural:
        pts, gf = None, int(cfg.get('grau_fundamentacao_declarado') or 0)
        if not gf:
            rel['pendencias'].append('Rural: informe o enquadramento global de fundamentação (NBR 14653-3:2019, Tabelas 2 e 3); '
                                     'o sistema calculou a quantidade de dados e os testes de significância e F.')
    else:
        pts, gf = _enquadrar(it, REG_URB)
    corr = float(math.sqrt(max(r['r2'], 0)))
    unit = central if dep == 'unitario' else central / _num(av.get('area'))
    return {'metodo': 'regressao', 'variaveis': vars_, 'transf_y': ty, 'transf_x': dict(zip(vars_, combo)), 'coef': r['b'].tolist(),
            'p_t': r['pt'].tolist(), 't': r['t'].tolist(), 'F': r['F'], 'p_F': r['pF'], 'r2': r['r2'], 'r2a': r['r2a'], 'r': corr,
            'n': n, 'k': k, 'gl': r['gl'], 'outliers': outl, 'normalidade': normal, 'residuos_pad': rp.tolist(),
            'y_obs': [float(v) for v in yv], 'y_est': [float(inv_y(np.array([q]))[0]) for q in r['yh']],
            'ids': [a['id'] for a in A], 'dependente': dep, 'central': central, 'ic_inf': vals[0], 'ic_sup': vals[1],
            'amplitude': amp, 'grau_precisao': gp, 'itens': it, 'pontos': pts, 'grau_fundamentacao': gf, 'extrapolacao': extrap,
            'unit_central': unit, 'x_avaliando': xav, 'area_avaliando': _num(av.get('area'))}


# ================================================================== evolutivo e renda
def ross_heidecke(idade, vida, estado):
    """fração do valor que permanece (sem o residual): (1 − ½(α + α²)) × (1 − C_heidecke)"""
    a = min(max(idade / vida, 0), 1)
    return (1 - 0.5 * (a + a * a)) * (1 - HEIDECKE[estado][1])


def evolutivo(cfg, rel):
    e = cfg.get('evolutivo', {})
    try:
        vt = _num(e.get('valor_terreno'))
        aeq = _num(e.get('area_equivalente'))
        cub = _num(e.get('custo_unitario'))
        bdi = _num(e.get('bdi')) or 0.0
        idade, vida = _num(e.get('idade')), _num(e.get('vida_util'))
        resid = _num(e.get('valor_residual')) or 0.0
        fc = _num(e.get('fator_comercializacao'))
    except ValueError:
        rel['erros'].append('Evolutivo: número inválido.')
        return None
    faltam = [n for n, v in (('valor do terreno', vt), ('área equivalente de construção', aeq), ('custo unitário (CUB ou orçamento)', cub),
                              ('idade aparente', idade), ('vida útil', vida)) if v is None]
    if faltam:
        rel['erros'].append('Evolutivo: falta ' + ', '.join(faltam) + '.')
        return None
    est = e.get('estado', 'c')
    if est not in HEIDECKE:
        rel['erros'].append('Evolutivo: estado de conservação inválido.')
        return None
    if fc is None:
        fc = 1.0
        rel['pendencias'].append('Evolutivo: informe o fator de comercialização (adotado 1,00) – NBR 14653-2, método evolutivo.')
    cr = aeq * cub * (1 + bdi / 100)
    k = ross_heidecke(idade, vida, est)
    foc = resid / 100 + (1 - resid / 100) * k
    cb = cr * foc
    v = (vt + cb) * fc
    return {'metodo': 'evolutivo', 'valor_terreno': vt, 'custo_reedicao': cr, 'k_ross_heidecke': k, 'foc': foc, 'benfeitorias': cb,
            'fc': fc, 'central': v, 'area_equivalente': aeq, 'custo_unitario': cub, 'bdi': bdi, 'idade': idade, 'vida_util': vida,
            'estado': est, 'residual': resid, 'fonte_custo': e.get('fonte_custo') or AP, 'grau_fundamentacao': int(cfg.get('grau_fundamentacao_declarado') or 0)}


def renda(cfg, rel):
    e = cfg.get('renda', {})
    try:
        rm = _num(e.get('renda_mensal'))
        desp = _num(e.get('despesas_pct')) or 0.0
        vac = _num(e.get('vacancia_pct')) or 0.0
        taxa = _num(e.get('taxa_anual'))
    except ValueError:
        rel['erros'].append('Renda: número inválido.')
        return None
    if rm is None or not taxa:
        rel['erros'].append('Renda: informe a renda mensal e a taxa de capitalização anual (%).')
        return None
    bruta = rm * 12
    liquida = bruta * (1 - vac / 100) * (1 - desp / 100)
    v = liquida / (taxa / 100)
    if not e.get('fonte_taxa'):
        rel['pendencias'].append('Renda: informe a fonte/justificativa da taxa de capitalização.')
    return {'metodo': 'renda', 'renda_mensal': rm, 'renda_bruta_anual': bruta, 'vacancia': vac, 'despesas': desp,
            'renda_liquida_anual': liquida, 'taxa': taxa, 'central': v, 'fonte_taxa': e.get('fonte_taxa') or AP,
            'grau_fundamentacao': int(cfg.get('grau_fundamentacao_declarado') or 0)}


# ================================================================== orquestração
def calcular(cfg):
    rel = {'erros': [], 'avisos': [], 'pendencias': [], 'conferencias': []}
    met = cfg.get('metodo', 'fatores')
    if cfg.get('tipo') not in ('urbano', 'rural'):
        rel['erros'].append('Informe se o imóvel é urbano ou rural.')
        return None, rel
    A = preparar_amostras(cfg, rel) if met in ('fatores', 'regressao') else []
    r = {'fatores': lambda: fatores(cfg, A, rel), 'regressao': lambda: regressao(cfg, A, rel),
         'evolutivo': lambda: evolutivo(cfg, rel), 'renda': lambda: renda(cfg, rel)}.get(met, lambda: None)()
    if r is None:
        if not rel['erros']:
            rel['erros'].append('Método não reconhecido.')
        return None, rel
    area = _num(cfg.get('avaliando', {}).get('area'))
    if met in ('fatores', 'regressao'):
        r['valor_central'] = r['unit_central'] * area
        if r.get('ic_inf') is not None:
            f = area if (met == 'fatores' or r['dependente'] == 'unitario') else 1.0
            r['ic_inf_total'], r['ic_sup_total'] = r['ic_inf'] * f, r['ic_sup'] * f
    else:
        r['valor_central'] = r['central']
    vc = r['valor_central']
    r['campo_min'], r['campo_max'] = vc * 0.85, vc * 1.15
    adot = _num(cfg.get('valor_adotado'))
    if adot is not None:
        if not (r['campo_min'] <= adot <= r['campo_max']):
            rel['erros'].append('O valor adotado está fora do campo de arbítrio (±15 % do valor central).')
        if not cfg.get('justificativa_arbitrio'):
            rel['pendencias'].append('Justifique a escolha do valor adotado diferente do central (campo de arbítrio).')
    else:
        adot = vc
    if cfg.get('arredondar'):
        mag = 10 ** max(int(math.log10(abs(adot))) - 2, 0)
        arr = round(adot / mag) * mag
        if abs(arr - adot) / adot <= 0.01:
            r['valor_sem_arredondar'] = adot
            adot = arr
    r['valor_final'] = adot
    # conferência independente do valor (refaz a conta por outro caminho)
    if met == 'fatores':
        x = [l['homog'] for l in r['linhas'] if l['id'] in r['ativos']]
        conf = sum(x) / len(x) * area
        rel['conferencias'].append(f'Conferência: média homogeneizada × área = {moeda(conf)} (diferença {moeda(conf - vc)}).')
    elif met == 'regressao':
        rel['conferencias'].append(f"Modelo: R² = {fa(r['r2'], 4)}, R² ajustado = {fa(r['r2a'], 4)}, F = {fa(r['F'], 2)} "
                                   f"(significância {fa(r['p_F'] * 100, 4)} %), {r['n']} dados, {r['k']} variável(is).")
    if r.get('amplitude') is not None:
        rel['conferencias'].append(f"Amplitude do intervalo de confiança de 80 %: {fa(r['amplitude'] * 100)} % – "
                                   f"precisão grau {ROMANO[r['grau_precisao']]}.")
        if r['grau_precisao'] == 0:
            rel['avisos'].append('Amplitude acima de 50 %: sem enquadramento de precisão – justifique pelo diagnóstico de mercado.')
    return r, rel
