"""Correções do profissional que valem para os próximos trabalhos – Geoprancha.

Pedido do profissional (dez/2026): "tudo que eu corrigir tem que ser gravado, para não precisar corrigir novamente".
Cada correção de padrão feita pelo chat vira uma regra do profissional (chave: registro do responsável técnico,
CREA/CFT). As regras ficam no armazém (Supabase Storage, pasta regras/) com uma cópia local, e são usadas assim:
- o chat recebe a lista em toda conversa e revisa a prancha contra ela (layout, cálculos, arquivos);
- a regra que é um valor fixo de configuração (ex.: datum vertical, normas, curva mestra) vira padrão e é aplicada
  sozinha nas próximas pranchas, quando o profissional não informar outro valor.
"""
import datetime
import hashlib
import json
import os
import re
import tempfile
import threading

from servidor import externos as ext

LOCAL = os.environ.get('REGRAS_DIR', os.path.join(tempfile.gettempdir(), 'altogeo_regras'))
MAX_REGRAS = 200
_trava = threading.Lock()


def chave(cfg):
    """identificador do profissional: hash do registro do RT (não guarda o número em claro no nome do arquivo)"""
    reg = str(((cfg or {}).get('responsavel') or {}).get('registro') or '')
    norm = re.sub(r'[^0-9A-Za-z]', '', reg).upper()
    if len(norm) < 4:
        return None
    return hashlib.sha256(('geoprancha-regras:' + norm).encode()).hexdigest()[:32]


def _local(k):
    return os.path.join(LOCAL, f'{k}.json')


def carregar(k):
    vazio = {'regras': []}
    if not k:
        return vazio
    bruto = None
    try:
        bruto = ext.buscar(f'regras/{k}.json')
    except Exception:                                # noqa: BLE001
        bruto = None
    if bruto is None and os.path.exists(_local(k)):
        bruto = open(_local(k), 'rb').read()
    try:
        d = json.loads(bruto) if bruto else vazio
        return d if isinstance(d.get('regras'), list) else vazio
    except Exception:                                # noqa: BLE001
        return vazio


def _salvar(k, d):
    os.makedirs(LOCAL, exist_ok=True)
    corpo = json.dumps(d, ensure_ascii=False, indent=1).encode()
    open(_local(k), 'wb').write(corpo)
    try:
        ext.guardar_bytes(corpo, f'regras/{k}.json')
    except Exception:                                # noqa: BLE001
        pass                                         # fica a cópia local; o próximo salvamento tenta o armazém de novo


def do_profissional(cfg):
    return carregar(chave(cfg))['regras']


def gravar(cfg, texto, finalidade='todas', padrao=None, validar=None):
    """grava uma regra; padrao: [{'campo', 'valor'}] já filtrado pelos campos permitidos (validar(campo) -> bool).
    Devolve (ok, mensagem)."""
    k = chave(cfg)
    if not k:
        return False, 'Sem o registro do responsável técnico não dá para gravar a regra (ela fica ligada ao profissional).'
    texto = re.sub(r'\s+', ' ', str(texto or '')).strip()[:500]
    if len(texto) < 5:
        return False, 'Regra vazia.'
    pad = []
    for a in padrao or []:
        campo = str((a or {}).get('campo', '')).strip()
        if campo and (validar is None or validar(campo)):
            pad.append({'campo': campo, 'valor': a.get('valor')})
    fin = str(finalidade or 'todas').strip().lower() or 'todas'
    with _trava:
        d = carregar(k)
        regs = d['regras']
        igual = next((r for r in regs if r.get('texto', '').lower() == texto.lower() and r.get('finalidade') == fin), None)
        if igual:
            igual['padrao'] = pad or igual.get('padrao', [])
            igual['data'] = datetime.date.today().isoformat()
        else:
            regs.append({'texto': texto, 'finalidade': fin, 'padrao': pad, 'data': datetime.date.today().isoformat()})
        d['regras'] = regs[-MAX_REGRAS:]
        _salvar(k, d)
    return True, f'Regra gravada ({len(d["regras"])} no total): {texto}'


def esquecer(cfg, numero):
    k = chave(cfg)
    if not k:
        return False, 'Sem o registro do responsável técnico.'
    with _trava:
        d = carregar(k)
        try:
            r = d['regras'].pop(int(numero) - 1)
        except (ValueError, IndexError):
            return False, f'Não existe a regra {numero}.'
        _salvar(k, d)
    return True, f'Regra apagada: {r.get("texto")}'


def vale(r, finalidade):
    f = r.get('finalidade') or 'todas'
    return f == 'todas' or f == str(finalidade or 'planialtimetrico').lower()


def para_prompt(regras, finalidade):
    """lista numerada (a numeração é a mesma usada para apagar)"""
    linhas = []
    for i, r in enumerate(regras, 1):
        if vale(r, finalidade):
            onde = '' if (r.get('finalidade') or 'todas') == 'todas' else f" [{r['finalidade']}]"
            pad = '; '.join(f"{p['campo']} = {json.dumps(p['valor'], ensure_ascii=False)}" for p in r.get('padrao') or [])
            linhas.append(f"{i}. {r['texto']}{onde}" + (f' (padrão aplicado sozinho: {pad})' if pad else ''))
    return '\n'.join(linhas) if linhas else '(nenhuma regra gravada ainda)'


def _tem(cfg, campo):
    alvo = cfg
    for p in campo.split('.'):
        if isinstance(alvo, list):
            try:
                alvo = alvo[int(p)]
            except (ValueError, IndexError):
                return False
        elif isinstance(alvo, dict):
            if p not in alvo:
                return False
            alvo = alvo[p]
        else:
            return False
    return alvo not in (None, '', [], {})


def aplicar_padroes(cfg, regras, aplicar, validar=None):
    """preenche os campos que o profissional não informou com os padrões das regras gravadas.
    aplicar(cfg, alteracoes) -> (cfg, msgs) é o mesmo filtro de campos permitidos do chat. Devolve (cfg, aplicados)."""
    fin = cfg.get('finalidade') or 'planialtimetrico'
    alt = []
    for r in regras:
        if not vale(r, fin):
            continue
        for p in r.get('padrao') or []:
            if validar is not None and not validar(p['campo']):
                continue
            if not _tem(cfg, p['campo']) and not any(a['campo'] == p['campo'] for a in alt):
                alt.append({'campo': p['campo'], 'valor': p['valor']})
    if not alt:
        return cfg, []
    novo, msgs = aplicar(cfg, alt)
    return novo, [m for m in msgs if '=' in m]


# ------------------------------------------------------------------ regras da REGIÃO (município)
# Exigência de prefeitura, cartório (RI) ou órgão de um município, aprendida com o ajuste de um profissional.
# Vale para TODOS os profissionais daquele município, mas só depois que o dono do Geoprancha aprovar
# (pedido do dono, dez/2026: "cada um que fizer ajustes, aprenda a maneira para aquela região – e pergunte pra mim o que acho").
# Enquanto pendente, vale só para quem ensinou (ela também fica nas regras dele).
import unicodedata
import uuid as _uuid


def municipio_chave(texto):
    """'Itapema/SC', 'ITAPEMA - SC', 'Itapema' → 'itapema-sc' (ou 'itapema' sem UF)"""
    t = unicodedata.normalize('NFKD', str(texto or '')).encode('ascii', 'ignore').decode().lower()
    t = re.sub(r'[^a-z0-9]+', ' ', t).strip()
    if not t:
        return None
    partes = t.split()
    uf = partes[-1] if len(partes) > 1 and len(partes[-1]) == 2 else ''
    nome = ' '.join(partes[:-1] if uf else partes)
    return re.sub(r'\s+', '-', nome) + (f'-{uf}' if uf else '')


def _municipio_cfg(cfg):
    c = (cfg or {}).get('carimbo') or {}
    return c.get('municipio') or (cfg or {}).get('municipio') or ''


def _reg_carregar(m):
    vazio = {'municipio': m, 'regras': []}
    bruto = None
    try:
        bruto = ext.buscar(f'regras/regiao/{m}.json')
    except Exception:                                # noqa: BLE001
        bruto = None
    p = os.path.join(LOCAL, 'regiao', f'{m}.json')
    if bruto is None and os.path.exists(p):
        bruto = open(p, 'rb').read()
    try:
        d = json.loads(bruto) if bruto else vazio
        return d if isinstance(d.get('regras'), list) else vazio
    except Exception:                                # noqa: BLE001
        return vazio


def _reg_salvar(m, d):
    os.makedirs(os.path.join(LOCAL, 'regiao'), exist_ok=True)
    corpo = json.dumps(d, ensure_ascii=False, indent=1).encode()
    open(os.path.join(LOCAL, 'regiao', f'{m}.json'), 'wb').write(corpo)
    try:
        ext.guardar_bytes(corpo, f'regras/regiao/{m}.json')
        idx = set(json.loads(ext.buscar('regras/regiao/_indice.json') or b'[]'))
        if m not in idx:
            idx.add(m)
            ext.guardar_bytes(json.dumps(sorted(idx)).encode(), 'regras/regiao/_indice.json')
    except Exception:                                # noqa: BLE001
        pass


def propor_regiao(cfg, texto, finalidade='todas', padrao=None, orgao='', validar=None):
    """proposta de regra regional (fica PENDENTE até o dono aprovar). Devolve (ok, msg, proposta|None)."""
    mun_txt = _municipio_cfg(cfg)
    m = municipio_chave(mun_txt)
    if not m:
        return False, 'Sem o município no carimbo não dá para ligar a regra à região.', None
    texto = re.sub(r'\s+', ' ', str(texto or '')).strip()[:500]
    if len(texto) < 5:
        return False, 'Regra vazia.', None
    pad = [{'campo': a['campo'], 'valor': a.get('valor')} for a in (padrao or [])
           if a and a.get('campo') and (validar is None or validar(a['campo']))]
    with _trava:
        d = _reg_carregar(m)
        d['municipio_nome'] = mun_txt
        igual = next((r for r in d['regras'] if r['texto'].lower() == texto.lower()), None)
        if igual:
            autores = set(igual.get('autores', []))
            autores.add(chave(cfg) or '?')
            igual['autores'] = sorted(autores)
            return True, ('Essa exigência da região já está ' + ('aprovada.' if igual['status'] == 'aprovada' else 'aguardando aprovação.')), None
        r = {'id': _uuid.uuid4().hex[:10], 'texto': texto, 'finalidade': str(finalidade or 'todas').lower(), 'padrao': pad,
             'orgao': str(orgao or '')[:120], 'status': 'pendente', 'autores': [chave(cfg) or '?'],
             'data': datetime.date.today().isoformat()}
        d['regras'].append(r)
        _reg_salvar(m, d)
    return True, f'Proposta de exigência da região ({mun_txt}) enviada para aprovação: {texto}', dict(r, municipio=m, municipio_nome=mun_txt)


def da_regiao(cfg, so_aprovadas=True):
    m = municipio_chave(_municipio_cfg(cfg))
    if not m:
        return []
    return [r for r in _reg_carregar(m)['regras'] if (r['status'] == 'aprovada' or not so_aprovadas)]


def regiao_para_prompt(cfg, finalidade):
    regs = [r for r in da_regiao(cfg) if vale(r, finalidade)]
    if not regs:
        return '(nenhuma exigência aprovada para este município)'
    return '\n'.join(f"- {r['texto']}" + (f" [{r['orgao']}]" if r.get('orgao') else '') for r in regs)


def pendentes():
    """todas as propostas (para o painel do dono), mais novas primeiro"""
    try:
        idx = json.loads(ext.buscar('regras/regiao/_indice.json') or b'[]')
    except Exception:                                # noqa: BLE001
        idx = []
    pasta = os.path.join(LOCAL, 'regiao')
    if os.path.isdir(pasta):
        idx = sorted(set(idx) | {f[:-5] for f in os.listdir(pasta) if f.endswith('.json') and not f.startswith('_')})
    out = []
    for m in idx:
        d = _reg_carregar(m)
        for r in d['regras']:
            out.append(dict(r, municipio=m, municipio_nome=d.get('municipio_nome', m), n_autores=len(r.get('autores', []))))
    return sorted(out, key=lambda r: (r['status'] != 'pendente', r['data']), reverse=False)


def decidir(m, rid, decisao, texto=None):
    """decisao: aprovar | recusar | remover"""
    m = municipio_chave(m) or m
    with _trava:
        d = _reg_carregar(m)
        r = next((x for x in d['regras'] if x['id'] == rid), None)
        if not r:
            return False, 'Regra não encontrada.'
        if decisao == 'remover':
            d['regras'].remove(r)
        else:
            r['status'] = 'aprovada' if decisao == 'aprovar' else 'recusada'
            r['decidida'] = datetime.date.today().isoformat()
            if texto and len(texto.strip()) >= 5:
                r['texto'] = re.sub(r'\s+', ' ', texto).strip()[:500]
        _reg_salvar(m, d)
    return True, 'ok'


# ------------------------------------------------------------------ PADRÃO GEOPRANCHA (treinamento do dono)
# Pedido do dono (dez/2026): "cada profissional treina o seu próprio Geoprancha, além de receber os meus treinamentos e ajustes".
# O que o dono ensina (pelo chat, entrando com a chave de administrador, ou escrevendo no painel) vale para TODOS os profissionais.
# Ordem de força nos padrões aplicados sozinhos: regra do próprio profissional > exigência aprovada da região > padrão do dono.
# Campos de identidade (carimbo, responsável, confrontantes…) nunca viram padrão – já filtrados por validar().
_BASE = 'regras/base.json'


def _base_carregar():
    vazio = {'regras': []}
    bruto = None
    try:
        bruto = ext.buscar(_BASE)
    except Exception:                                # noqa: BLE001
        bruto = None
    p = os.path.join(LOCAL, 'base.json')
    if bruto is None and os.path.exists(p):
        bruto = open(p, 'rb').read()
    try:
        d = json.loads(bruto) if bruto else vazio
        return d if isinstance(d.get('regras'), list) else vazio
    except Exception:                                # noqa: BLE001
        return vazio


def _base_salvar(d):
    os.makedirs(LOCAL, exist_ok=True)
    corpo = json.dumps(d, ensure_ascii=False, indent=1).encode()
    open(os.path.join(LOCAL, 'base.json'), 'wb').write(corpo)
    try:
        ext.guardar_bytes(corpo, _BASE)
    except Exception:                                # noqa: BLE001
        pass


def base():
    return _base_carregar()['regras']


def gravar_base(texto, finalidade='todas', padrao=None, validar=None):
    texto = re.sub(r'\s+', ' ', str(texto or '')).strip()[:500]
    if len(texto) < 5:
        return False, 'Regra vazia.'
    pad = [{'campo': a['campo'], 'valor': a.get('valor')} for a in (padrao or [])
           if a and a.get('campo') and (validar is None or validar(a['campo']))]
    fin = str(finalidade or 'todas').strip().lower() or 'todas'
    with _trava:
        d = _base_carregar()
        igual = next((r for r in d['regras'] if r['texto'].lower() == texto.lower() and r.get('finalidade') == fin), None)
        if igual:
            igual['padrao'] = pad or igual.get('padrao', [])
            igual['data'] = datetime.date.today().isoformat()
        else:
            d['regras'].append({'id': _uuid.uuid4().hex[:10], 'texto': texto, 'finalidade': fin, 'padrao': pad,
                                'data': datetime.date.today().isoformat()})
        d['regras'] = d['regras'][-MAX_REGRAS:]
        _base_salvar(d)
    return True, f'Gravado no padrão Geoprancha (vale para todos os profissionais): {texto}'


def editar_base(rid, decisao, texto=None):
    """decisao: salvar (corrige o texto) | remover"""
    with _trava:
        d = _base_carregar()
        r = next((x for x in d['regras'] if x.get('id') == rid), None)
        if not r:
            return False, 'Regra não encontrada.'
        if decisao == 'remover':
            d['regras'].remove(r)
        elif texto and len(texto.strip()) >= 5:
            r['texto'] = re.sub(r'\s+', ' ', texto).strip()[:500]
            r['data'] = datetime.date.today().isoformat()
        _base_salvar(d)
    return True, 'ok'


def base_para_prompt(finalidade):
    regs = [r for r in base() if vale(r, finalidade)]
    return '\n'.join(f"- {r['texto']}" for r in regs) if regs else '(nenhuma)'


def todas_para_aplicar(cfg):
    """lista na ordem de força para aplicar_padroes (o primeiro que define o campo vence)"""
    return do_profissional(cfg) + da_regiao(cfg) + base()
