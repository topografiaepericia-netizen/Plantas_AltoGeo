"""Serviços externos do gerador: armazenamento (Supabase Storage) e pagamento Pix (Asaas).

Variáveis de ambiente (configuradas no Render, nunca no código):
  SUPABASE_URL           https://xxxx.supabase.co
  SUPABASE_SERVICE_KEY   chave "service_role" do projeto (secreta)
  ASAAS_API_KEY          chave da API do Asaas (secreta)
  ASAAS_AMBIENTE         "sandbox" (testes) ou "producao"
  ASAAS_WEBHOOK_TOKEN    texto secreto que o Asaas envia no aviso de pagamento
  PRECO                  valor da prancha + memorial (padrão 67.00)
  KML_PRECO              valor do KML/KMZ da matrícula ou planta (padrão 9.97)
"""
import json
import os
import urllib.error
import urllib.parse
import urllib.request

BUCKET = 'trabalhos'


def _req(metodo, url, headers=None, dados=None, bruto=None, timeout=30):
    corpo = bruto if bruto is not None else (json.dumps(dados).encode() if dados is not None else None)
    h = dict(headers or {})
    if dados is not None:
        h.setdefault('Content-Type', 'application/json')
    r = urllib.request.Request(url, data=corpo, method=metodo, headers=h)
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except (urllib.error.URLError, OSError) as e:        # sem rede/DNS/tempo esgotado: devolve 0, quem chamou decide (nunca derruba o pedido)
        print(f'[externos] falha de conexão {metodo} {url.split("?")[0][:80]}: {e}', flush=True)
        return 0, str(e).encode()


# ------------------------------------------------------------------ Supabase Storage
def armazem_ativo():
    return bool(os.environ.get('SUPABASE_URL') and os.environ.get('SUPABASE_SERVICE_KEY'))


def _sb():
    url = os.environ['SUPABASE_URL'].rstrip('/')
    key = os.environ['SUPABASE_SERVICE_KEY'].strip()
    if key.startswith('sb_'):                        # chave nova (sb_secret_...): não é JWT, vai só no cabeçalho apikey
        return url, {'apikey': key}
    return url, {'Authorization': f'Bearer {key}', 'apikey': key}   # chave antiga service_role (JWT)


def pulso_banco():
    """atividade real no banco do Supabase (o plano grátis pausa o projeto após ~7 dias sem uso do banco):
    grava a hora atual na tabela 'pulso' (1 linha só). Devolve True se o banco respondeu."""
    if not armazem_ativo():
        return False
    import datetime
    url, h = _sb()
    h = dict(h, **{'Content-Type': 'application/json', 'Prefer': 'resolution=merge-duplicates'})
    st, _ = _req('POST', f'{url}/rest/v1/pulso?on_conflict=id', h,
                 dados={'id': 1, 'em': datetime.datetime.now(datetime.timezone.utc).isoformat()}, timeout=20)
    return st in (200, 201, 204)


def armazem_preparar():
    """cria o bucket privado 'trabalhos' se ainda não existir"""
    if not armazem_ativo():
        return
    url, h = _sb()
    _req('POST', f'{url}/storage/v1/bucket', h, {'id': BUCKET, 'name': BUCKET, 'public': False})


def guardar(caminho_local, chave, tipo='application/octet-stream'):
    if not armazem_ativo():
        return False
    url, h = _sb()
    h = dict(h, **{'Content-Type': tipo, 'x-upsert': 'true'})
    with open(caminho_local, 'rb') as f:
        st, _ = _req('POST', f'{url}/storage/v1/object/{BUCKET}/{urllib.parse.quote(chave)}', h, bruto=f.read(), timeout=120)
    return st in (200, 201)


def guardar_bytes(conteudo: bytes, chave, tipo='application/json'):
    if not armazem_ativo():
        return False
    url, h = _sb()
    h = dict(h, **{'Content-Type': tipo, 'x-upsert': 'true'})
    st, _ = _req('POST', f'{url}/storage/v1/object/{BUCKET}/{urllib.parse.quote(chave)}', h, bruto=conteudo)
    return st in (200, 201)


def buscar(chave):
    """devolve os bytes do objeto ou None"""
    if not armazem_ativo():
        return None
    url, h = _sb()
    st, corpo = _req('GET', f'{url}/storage/v1/object/{BUCKET}/{urllib.parse.quote(chave)}', h, timeout=120)
    return corpo if st == 200 else None


# ------------------------------------------------------------------ Asaas (Pix)
def asaas_ativo():
    return bool(os.environ.get('ASAAS_API_KEY'))


def _asaas():
    base = 'https://api.asaas.com/v3' if os.environ.get('ASAAS_AMBIENTE', 'sandbox') == 'producao' else 'https://api-sandbox.asaas.com/v3'
    return base, {'access_token': os.environ['ASAAS_API_KEY'].strip(), 'accept': 'application/json',
                  'User-Agent': 'geoprancha'}


def preco():
    return float(os.environ.get('PRECO', '67.00'))


def preco_kml():
    """KML/KMZ da matrícula ou planta (Google Earth)"""
    return float(os.environ.get('KML_PRECO', '9.97'))


def _erro(corpo):
    try:
        j = json.loads(corpo)
        return '; '.join(e.get('description', '') for e in j.get('errors', [])) or str(j)
    except Exception:                                        # noqa: BLE001
        return corpo[:300].decode(errors='replace')


def criar_cobranca_pix(job, nome, cpf_cnpj, email, vencimento_iso, valor=None, descricao=None, ref=None):
    """cria (ou reaproveita) o cliente, cria a cobrança Pix e devolve id, QR Code (base64) e copia e cola"""
    base, h = _asaas()
    doc = ''.join(ch for ch in cpf_cnpj if ch.isdigit())
    st, corpo = _req('GET', f'{base}/customers?cpfCnpj={doc}', h)
    cliente = None
    if st == 200:
        dados = json.loads(corpo).get('data', [])
        cliente = dados[0]['id'] if dados else None
    if not cliente:
        st, corpo = _req('POST', f'{base}/customers', h, {'name': nome, 'cpfCnpj': doc, 'email': email or None,
                                                          'notificationDisabled': True})
        if st not in (200, 201):
            raise RuntimeError('Asaas (cliente): ' + _erro(corpo))
        cliente = json.loads(corpo)['id']
    st, corpo = _req('POST', f'{base}/payments', h, {
        'customer': cliente, 'billingType': 'PIX', 'value': valor if valor is not None else preco(), 'dueDate': vencimento_iso,
        'description': descricao or 'Geoprancha – prancha + memorial descritivo', 'externalReference': ref or job})
    if st not in (200, 201):
        raise RuntimeError('Asaas (cobrança): ' + _erro(corpo))
    pag = json.loads(corpo)
    st, corpo = _req('GET', f"{base}/payments/{pag['id']}/pixQrCode", h)
    if st != 200:
        raise RuntimeError('Asaas (QR Code): ' + _erro(corpo))
    qr = json.loads(corpo)
    return {'id': pag['id'], 'valor': pag['value'], 'qr_base64': qr.get('encodedImage'), 'copia_cola': qr.get('payload'),
            'expira': qr.get('expirationDate')}


def status_cobranca(pagamento_id):
    base, h = _asaas()
    st, corpo = _req('GET', f'{base}/payments/{urllib.parse.quote(pagamento_id)}', h)
    if st != 200:
        return None, None
    j = json.loads(corpo)
    return j.get('status'), j.get('externalReference')


PAGO = {'RECEIVED', 'CONFIRMED', 'RECEIVED_IN_CASH'}


def diagnostico():
    """confere as ligações externas sem expor nenhuma chave"""
    d = {'asaas_configurado': asaas_ativo(), 'asaas_ambiente': os.environ.get('ASAAS_AMBIENTE', 'sandbox'),
         'webhook_token_configurado': bool(os.environ.get('ASAAS_WEBHOOK_TOKEN')),
         'armazenamento_configurado': armazem_ativo(), 'preco': preco(),
         'aviso_venda_configurado': bool(os.environ.get('NTFY_TOPIC')),
         'chat_ia_configurado': bool(os.environ.get('ANTHROPIC_API_KEY'))}
    if asaas_ativo():
        chave = os.environ['ASAAS_API_KEY'].strip()
        d['chave_formato_asaas'] = chave.startswith('$aact_')
        try:
            base, h = _asaas()
            st, _ = _req('GET', f'{base}/customers?limit=1', h, timeout=20)
            d['asaas_resposta_http'] = st
            d['asaas_ok'] = st == 200
        except Exception as e:                       # noqa: BLE001
            d['asaas_ok'] = False
            d['asaas_erro'] = type(e).__name__
    if armazem_ativo():
        try:
            url, h = _sb()
            st, _ = _req('GET', f'{url}/storage/v1/bucket/{BUCKET}', h, timeout=20)
            d['armazenamento_ok'] = st == 200
        except Exception as e:                       # noqa: BLE001
            d['armazenamento_ok'] = False
            d['armazenamento_erro'] = type(e).__name__
    return d


# ------------------------------------------------------------------ aviso de venda (push pelo app ntfy)
def avisar_venda(titulo, texto):
    """manda push para o celular do dono (app ntfy, canal em NTFY_TOPIC); nunca derruba o fluxo"""
    canal = os.environ.get('NTFY_TOPIC', '').strip()
    if not canal:
        return False
    try:
        st, _ = _req('POST', f'https://ntfy.sh/{urllib.parse.quote(canal)}',
                     {'Title': titulo.encode('utf-8').decode('latin-1', 'ignore'), 'Tags': 'moneybag', 'Priority': 'high'},
                     bruto=texto.encode('utf-8'), timeout=10)
        return st == 200
    except Exception:                                # noqa: BLE001
        return False


def avisar_suporte(titulo, texto):
    """mensagem de suporte do formulário do app: push no celular (mesmo canal NTFY_TOPIC das vendas)"""
    canal = os.environ.get('NTFY_TOPIC', '').strip()
    if not canal:
        return False
    try:
        st, _ = _req('POST', f'https://ntfy.sh/{urllib.parse.quote(canal)}',
                     {'Title': titulo.encode('utf-8').decode('latin-1', 'ignore'), 'Tags': 'speech_balloon', 'Priority': 'high'},
                     bruto=texto.encode('utf-8'), timeout=10)
        return st == 200
    except Exception:                                # noqa: BLE001
        return False


def apagar(chave):
    if not armazem_ativo():
        return
    try:
        url, h = _sb()
        _req('DELETE', f'{url}/storage/v1/object/{BUCKET}', dict(h, **{'Content-Type': 'application/json'}), dados={'prefixes': [chave]}, timeout=20)
    except Exception:                                # noqa: BLE001
        pass


# ------------------------------------------------------------------ chat: mensagens grátis e recarga
def chat_gratis():
    return int(os.environ.get('CHAT_GRATIS', '10'))


def chat_recarga():
    """(mensagens por recarga, preço)"""
    return int(os.environ.get('CHAT_RECARGA_MSGS', '10')), float(os.environ.get('CHAT_RECARGA_PRECO', '10.00'))
