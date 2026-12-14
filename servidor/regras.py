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
