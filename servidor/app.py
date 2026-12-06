"""Servidor do Gerador de Plantas ALTO GEO (FastAPI).

Rotas:
  GET  /api/saude                     – teste de vida do servidor
  POST /api/ler                       – lê o levantamento (DXF/TXT/CSV/KML/KMZ) e devolve pontos, linhas e avisos
  POST /api/gerar                     – gera a prancha (levantamento + config JSON [+ imagem da situação])
  GET  /api/previa/{job}.jpg          – prévia com marca d'água (sem valor técnico)
  GET  /api/conferencias/{job}        – relatório das conferências
  GET  /api/download/{job}/{tipo}     – PDF/DXF (fase 1: só com a chave ADMIN_TOKEN; fase 2: após o Pix)

  POST /api/pagar/{job}               – cria a cobrança Pix (Asaas) e devolve o QR Code
  GET  /api/pagamento/{job}           – situação do pagamento (a tela consulta até cair)
  POST /api/asaas/webhook             – aviso automático de pagamento do Asaas

Variáveis de ambiente:
  ADMIN_TOKEN      chave do administrador para baixar sem pagamento (testes)
  ALLOWED_ORIGINS  origens liberadas no navegador
  (pagamento e armazenamento: ver servidor/externos.py)
"""
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
import uuid

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, RAIZ)
import leitor                                    # noqa: E402
from motor.planialt import Prancha               # noqa: E402
from motor import memorial, conferencia         # noqa: E402
from types import SimpleNamespace                # noqa: E402
from servidor import externos as ext            # noqa: E402
import datetime                                  # noqa: E402
import threading                                 # noqa: E402

JOBS = os.environ.get('JOBS_DIR', os.path.join(tempfile.gettempdir(), 'altogeo_jobs'))
os.makedirs(JOBS, exist_ok=True)
MAX_MB = 20
EXT_LEV = {'.dxf', '.txt', '.csv', '.kml', '.kmz'}
EXT_IMG = {'.png', '.jpg', '.jpeg'}
VALIDADE_H = 24
RE_JOB = re.compile(r'^[0-9a-f]{32}$')

app = FastAPI(title='Gerador de Plantas ALTO GEO', docs_url=None, redoc_url=None)
origens = [o.strip() for o in os.environ.get('ALLOWED_ORIGINS', 'https://altogeo-plantas.netlify.app').split(',') if o.strip()]
app.add_middleware(CORSMiddleware, allow_origins=origens, allow_methods=['GET', 'POST'], allow_headers=['*'])


# ------------------------------------------------------------------ utilitários
def _limpar_antigos():
    agora = time.time()
    for d in os.listdir(JOBS):
        p = os.path.join(JOBS, d)
        if os.path.isdir(p) and agora - os.path.getmtime(p) > VALIDADE_H * 3600:
            shutil.rmtree(p, ignore_errors=True)


async def _salvar(arq: UploadFile, pasta: str, nome_base: str, permitidas: set) -> str:
    ext = os.path.splitext(arq.filename or '')[1].lower()
    if ext not in permitidas:
        raise HTTPException(400, f'Formato não aceito ({ext or "sem extensão"}). Use: {", ".join(sorted(permitidas))}.')
    destino = os.path.join(pasta, nome_base + ext)
    tam = 0
    with open(destino, 'wb') as f:
        while True:
            bloco = await arq.read(1024 * 1024)
            if not bloco:
                break
            tam += len(bloco)
            if tam > MAX_MB * 1024 * 1024:
                raise HTTPException(413, f'Arquivo maior que {MAX_MB} MB.')
            f.write(bloco)
    return destino


ARQS = {'previa.jpg': 'image/jpeg', 'saida/prancha.pdf': 'application/pdf', 'saida/prancha.dxf': 'application/dxf',
        'saida/prancha_conferencias.json': 'application/json', 'config.json': 'application/json',
        'saida/memorial.pdf': 'application/pdf', 'saida/dados_memorial.json': 'application/json',
        'saida/memorial_conferencia.json': 'application/json',
        'saida/memorial.docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'}


def _job_dir(job: str) -> str:
    """pasta local do trabalho; se o servidor reiniciou (plano grátis apaga o disco), restaura do armazenamento"""
    if not RE_JOB.match(job):
        raise HTTPException(404, 'Trabalho não encontrado.')
    d = os.path.join(JOBS, job)
    if not os.path.isdir(d) and ext.armazem_ativo():
        rel = ext.buscar(f'{job}/saida/prancha_conferencias.json')
        if rel is not None:
            for nome in list(ARQS) + ['pagamento.json', 'PAGO']:
                dados = ext.buscar(f'{job}/{nome}')
                if dados is not None:
                    os.makedirs(os.path.dirname(os.path.join(d, nome)), exist_ok=True)
                    open(os.path.join(d, nome), 'wb').write(dados)
    if not os.path.isdir(d):
        raise HTTPException(404, 'Trabalho não encontrado ou expirado.')
    return d


def _guardar_job(job: str):
    d = os.path.join(JOBS, job)
    for nome, tipo in ARQS.items():
        p = os.path.join(d, nome)
        if os.path.exists(p):
            ext.guardar(p, f'{job}/{nome}', tipo)


def _marcar_pago(job: str, origem: str):
    d = os.path.join(JOBS, job)
    ja_pago = os.path.exists(os.path.join(d, 'PAGO')) or (ext.armazem_ativo() and ext.buscar(f'{job}/PAGO') is not None)
    marca = json.dumps({'pago_em': datetime.datetime.now(datetime.timezone.utc).isoformat(), 'origem': origem}).encode()
    if os.path.isdir(d):
        open(os.path.join(d, 'PAGO'), 'wb').write(marca)
    ext.guardar_bytes(marca, f'{job}/PAGO')
    if not ja_pago:                                          # avisa uma vez só por venda
        info = {}
        try:
            info = json.load(open(os.path.join(d, 'pagamento.json')))
        except Exception:                                    # noqa: BLE001
            pass
        valor = info.get('valor')
        quem = info.get('nome', '')
        threading.Thread(target=ext.avisar_venda, daemon=True, args=(
            'Venda no Gerador de Plantas',
            f"Pix recebido{f' de R$ {valor:.2f}'.replace('.', ',') if valor else ''}{f' – {quem}' if quem else ''}. Trabalho {job[:8]}.")).start()


def _previa(pdf: str, destino: str):
    """rasteriza a 1ª folha e aplica a marca d'água PRÉVIA – SEM VALOR TÉCNICO"""
    from PIL import Image, ImageDraw, ImageFont
    base = destino[:-4]
    subprocess.run(['pdftoppm', '-r', '130', '-png', '-f', '1', '-l', '1', '-singlefile', pdf, base], check=True, timeout=120)
    im = Image.open(base + '.png').convert('RGBA')
    W, H = im.size
    fonte = None
    for p in ('/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf', '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf'):
        if os.path.exists(p):
            fonte = ImageFont.truetype(p, int(H * 0.055))
            break
    camada = Image.new('RGBA', (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(camada)
    for k, y in enumerate(range(int(H * 0.08), H, int(H * 0.28))):
        for x in range(-W // 3 + (k % 2) * W // 4, W, int(W * 0.62)):
            d.text((x, y), 'PRÉVIA – SEM VALOR TÉCNICO', font=fonte, fill=(200, 0, 0, 52))
    camada = camada.rotate(18, resample=Image.BICUBIC)
    Image.alpha_composite(im, camada).convert('RGB').save(destino, quality=82)
    os.remove(base + '.png')


def _autorizado(request: Request, job_dir: str) -> bool:
    token = os.environ.get('ADMIN_TOKEN', '')
    enviado = request.headers.get('x-admin-token') or request.query_params.get('token', '')
    if token and enviado and secrets.compare_digest(token, enviado):
        return True
    return os.path.exists(os.path.join(job_dir, 'PAGO'))      # gravado pelo aviso do Pix (ou pela consulta ao Asaas)


# ------------------------------------------------------------------ rotas
@app.get('/api/saude')
def saude():
    return {'ok': True, 'servico': 'gerador-plantas-altogeo'}


_TESTE = {}


@app.get('/api/teste')
async def teste():
    """gera a prancha do caso de teste (Florianópolis) no servidor; resultado guardado (roda uma vez por instância)"""
    if 'r' not in _TESTE:
        t0 = time.time()
        pasta = os.path.join(JOBS, 'teste_floripa')
        shutil.rmtree(pasta, ignore_errors=True)
        shutil.copytree(os.path.join(RAIZ, 'teste'), pasta)
        cfg = json.load(open(os.path.join(pasta, 'floripa_motor.json')))
        cfg.pop('saida', None)
        try:
            pr = Prancha(cfg, pasta)
            _, _, rel = await run_in_threadpool(pr.gerar, os.path.join(pasta, 'saida'), 'prancha')
            _TESTE['r'] = {'ok': not rel['erros'], 'segundos': round(time.time() - t0, 1), 'area_m2': round(pr.per['area'], 4),
                           'perimetro_m': round(pr.per['perimetro'], 4), 'erros': rel['erros'], 'conferencias': rel['conferencias']}
        except Exception as e:                               # noqa: BLE001
            _TESTE['r'] = {'ok': False, 'erro': str(e)}
    return _TESTE['r']


@app.post('/api/ler')
async def ler(levantamento: UploadFile = File(...)):
    _limpar_antigos()
    pasta = tempfile.mkdtemp(dir=JOBS, prefix='ler_')
    try:
        caminho = await _salvar(levantamento, pasta, 'levantamento', EXT_LEV)
        r = await run_in_threadpool(leitor.ler, caminho)
        return {'formato': r['formato'], 'crs': r['crs'], 'avisos': r['avisos'],
                'pontos': [{k: p.get(k) for k in ('n', 'E', 'N', 'Z', 'cod')} for p in r['pontos']],
                'linhas': [{'nome': l['nome'], 'camada': l['camada'], 'fechada': l['fechada'], 'coords': l['coords']} for l in r['linhas']]}
    except HTTPException:
        raise
    except Exception as e:                                   # noqa: BLE001
        raise HTTPException(422, f'Não foi possível ler o arquivo: {e}')
    finally:
        shutil.rmtree(pasta, ignore_errors=True)


@app.post('/api/gerar')
async def gerar(levantamento: UploadFile = File(...), config: str = Form(...), situacao: UploadFile | None = File(None)):
    _limpar_antigos()
    try:
        cfg = json.loads(config)
        assert isinstance(cfg, dict)
    except Exception:                                        # noqa: BLE001
        raise HTTPException(400, 'Configuração inválida (JSON).')
    if not cfg.get('perimetro') or len(cfg['perimetro']) < 3:
        raise HTTPException(400, 'Informe pelo menos 3 vértices do perímetro, em sentido horário a partir da frente.')
    job = uuid.uuid4().hex
    pasta = os.path.join(JOBS, job)
    os.makedirs(pasta)
    lev = await _salvar(levantamento, pasta, 'levantamento', EXT_LEV)
    cfg['levantamento'] = os.path.basename(lev)              # caminhos sempre definidos pelo servidor
    cfg.pop('situacao_img', None)
    if situacao is not None and situacao.filename:
        cfg['situacao_img'] = os.path.basename(await _salvar(situacao, pasta, 'situacao', EXT_IMG))
    cfg.pop('saida', None)
    return await _gerar_job(job, pasta, cfg)


@app.post('/api/exemplo')
async def exemplo():
    """gera a prancha de exemplo (Florianópolis) como um trabalho normal – demonstração e teste do Pix"""
    _limpar_antigos()
    job = uuid.uuid4().hex
    pasta = os.path.join(JOBS, job)
    shutil.copytree(os.path.join(RAIZ, 'teste'), pasta, ignore=shutil.ignore_patterns('saida'))
    cfg = json.load(open(os.path.join(pasta, 'floripa_motor.json')))
    cfg.pop('saida', None)
    return await _gerar_job(job, pasta, cfg)


def _salvar_dados_memorial(pr, caminho):
    """guarda os números da prancha para o memorial (gerado só depois que o profissional confere a prancha)"""
    per = {k: v for k, v in pr.per.items() if k != 'poligono'}
    d = dict(cfg=pr.cfg, per=per, epsg=pr.epsg, RNp=[pr.RNp[0]] if getattr(pr, 'RNp', None) else [], larguras=getattr(pr, 'larguras', None),
             RV_AREA=getattr(pr, 'RV_AREA', None), D_ESQ=getattr(pr, 'D_ESQ', None))
    json.dump(d, open(caminho, 'w'), ensure_ascii=False, default=float)


def _carregar_dados_memorial(caminho):
    d = json.load(open(caminho))
    return SimpleNamespace(**d)


async def _gerar_job(job, pasta, cfg):
    json.dump(cfg, open(os.path.join(pasta, 'config.json'), 'w'), ensure_ascii=False, indent=1)
    try:
        pr = Prancha(cfg, pasta)
        pdf, dxf, rel = await run_in_threadpool(pr.gerar, os.path.join(pasta, 'saida'), 'prancha')
        await run_in_threadpool(_previa, pdf, os.path.join(pasta, 'previa.jpg'))
        _salvar_dados_memorial(pr, os.path.join(pasta, 'saida', 'dados_memorial.json'))
    except Exception as e:                                   # noqa: BLE001
        return JSONResponse({'job': job, 'ok': False, 'erro': f'Falha ao gerar a prancha: {e}'}, status_code=422)
    threading.Thread(target=_guardar_job, args=(job,), daemon=True).start()
    bloqueada = bool(rel['erros'])
    return {'job': job, 'ok': not bloqueada, 'bloqueada': bloqueada, 'previa': f'/api/previa/{job}.jpg',
            'area_m2': round(pr.per['area'], 4), 'perimetro_m': round(pr.per['perimetro'], 4), 'escala': pr.esc,
            'erros': rel['erros'], 'avisos': rel['avisos'], 'pendencias': rel['pendencias'], 'conferencias': rel['conferencias']}


@app.get('/api/previa/{job}.jpg')
def previa(job: str):
    p = os.path.join(_job_dir(job), 'previa.jpg')
    if not os.path.exists(p):
        raise HTTPException(404, 'Prévia não disponível.')
    return FileResponse(p, media_type='image/jpeg', headers={'Cache-Control': 'no-store'})


@app.get('/api/conferencias/{job}')
def conferencias(job: str):
    p = os.path.join(_job_dir(job), 'saida', 'prancha_conferencias.json')
    if not os.path.exists(p):
        raise HTTPException(404, 'Relatório não disponível.')
    return json.load(open(p))


@app.get('/api/download/{job}/{tipo}')
def download(job: str, tipo: str, request: Request):
    d = _job_dir(job)
    ARQ = {'pdf': ('prancha.pdf', 'Planta_ALTO_GEO.pdf', 'application/pdf'),
           'dxf': ('prancha.dxf', 'Planta_ALTO_GEO.dxf', 'application/dxf'),
           'memorial_pdf': ('memorial.pdf', 'Memorial_Descritivo.pdf', 'application/pdf'),
           'memorial_docx': ('memorial.docx', 'Memorial_Descritivo.docx',
                             'application/vnd.openxmlformats-officedocument.wordprocessingml.document')}
    if tipo not in ARQ:
        raise HTTPException(404, 'Tipo inválido.')
    rel = json.load(open(os.path.join(d, 'saida', 'prancha_conferencias.json')))
    if rel['erros']:
        raise HTTPException(409, 'A prancha tem erros bloqueantes e não pode ser baixada.')
    if not _autorizado(request, d):
        raise HTTPException(402, 'Pagamento pendente.')
    arq, nome, mime = ARQ[tipo]
    p = os.path.join(d, 'saida', arq)
    if not os.path.exists(p):
        raise HTTPException(404, 'Arquivo não encontrado.')
    return FileResponse(p, filename=nome, media_type=mime)



# ------------------------------------------------------------------ memorial (só depois de o profissional conferir a prancha)
@app.post('/api/memorial/{job}')
async def gerar_memorial(job: str, confirmo: str = Form(''), finalidade: str = Form('')):
    d = _job_dir(job)
    if confirmo != 'sim':
        raise HTTPException(400, 'Confirme que conferiu a prancha antes de gerar o memorial.')
    rel = json.load(open(os.path.join(d, 'saida', 'prancha_conferencias.json')))
    if rel['erros']:
        raise HTTPException(409, 'A prancha tem erros bloqueantes. Corrija antes do memorial.')
    fin = finalidade.strip()[:120]
    if len(fin) < 3:
        raise HTTPException(400, 'Informe a finalidade do memorial (ex.: Para projeto arquitetônico).')
    pr = _carregar_dados_memorial(os.path.join(d, 'saida', 'dados_memorial.json'))
    pr.cfg['finalidade_memorial'] = fin
    saida = os.path.join(d, 'saida')

    def _fazer():
        mp, md, pend = memorial.gerar(pr, saida)
        ok, erros, resumo = conferencia.conferir(pr, os.path.join(saida, 'prancha.pdf'), mp, md)
        return dict(ok=ok, erros=erros, resumo=resumo, pendencias=pend, finalidade=fin,
                    confirmado_em=datetime.datetime.now(datetime.timezone.utc).isoformat())
    try:
        res = await run_in_threadpool(_fazer)
    except Exception as e:                                   # noqa: BLE001
        raise HTTPException(500, f'Falha ao gerar o memorial: {e}')
    json.dump(res, open(os.path.join(saida, 'memorial_conferencia.json'), 'w'), ensure_ascii=False, indent=1)
    threading.Thread(target=_guardar_job, args=(job,), daemon=True).start()
    return res


def _memorial_ok(d):
    p = os.path.join(d, 'saida', 'memorial_conferencia.json')
    if not os.path.exists(p):
        return False
    r = json.load(open(p))
    return r.get('ok') is True and not r.get('pendencias')


# ------------------------------------------------------------------ pagamento Pix (Asaas)
@app.on_event('startup')
def _preparar():
    try:
        ext.armazem_preparar()
    except Exception:                                        # noqa: BLE001
        pass


@app.get('/api/diagnostico')
async def diagnostico():
    return await run_in_threadpool(ext.diagnostico)


@app.get('/api/preco')
def preco():
    return {'preco': ext.preco(), 'pix_ativo': ext.asaas_ativo()}


@app.post('/api/pagar/{job}')
async def pagar(job: str, nome: str = Form(...), cpf_cnpj: str = Form(...), email: str = Form('')):
    d = _job_dir(job)
    if not ext.asaas_ativo():
        raise HTTPException(503, 'Pagamento por Pix ainda não configurado.')
    rel = json.load(open(os.path.join(d, 'saida', 'prancha_conferencias.json')))
    if rel['erros']:
        raise HTTPException(409, 'A prancha tem erros bloqueantes. Corrija antes de pagar.')
    if not _memorial_ok(d):
        raise HTTPException(409, 'Gere e confira o memorial descritivo antes do pagamento.')
    if any('[A PREENCHER]' in p for p in rel.get('pendencias', [])):
        raise HTTPException(409, 'A prancha ainda tem campos [A PREENCHER]. Preencha todos os dados antes de pagar.')
    doc = ''.join(ch for ch in cpf_cnpj if ch.isdigit())
    if len(doc) not in (11, 14) or len(nome.strip()) < 3:
        raise HTTPException(400, 'Informe nome e CPF (11 dígitos) ou CNPJ (14 dígitos) válidos.')
    if os.path.exists(os.path.join(d, 'PAGO')):
        return {'pago': True}
    vence = (datetime.date.today() + datetime.timedelta(days=1)).isoformat()
    try:
        cob = await run_in_threadpool(ext.criar_cobranca_pix, job, nome.strip(), doc, email.strip(), vence)
    except RuntimeError as e:
        raise HTTPException(502, str(e))
    info = json.dumps({'pagamento_id': cob['id'], 'valor': cob['valor'], 'nome': nome.strip()[:60]}).encode()
    open(os.path.join(d, 'pagamento.json'), 'wb').write(info)
    ext.guardar_bytes(info, f'{job}/pagamento.json')
    return {'pago': False, **cob}


@app.get('/api/pagamento/{job}')
async def pagamento(job: str):
    d = _job_dir(job)
    if os.path.exists(os.path.join(d, 'PAGO')):
        return {'pago': True}
    p = os.path.join(d, 'pagamento.json')
    if not os.path.exists(p):
        return {'pago': False, 'cobranca': False}
    pid = json.load(open(p))['pagamento_id']
    if ext.asaas_ativo():
        status, ref = await run_in_threadpool(ext.status_cobranca, pid)
        if status in ext.PAGO and ref == job:
            _marcar_pago(job, 'consulta')
            return {'pago': True}
        return {'pago': False, 'cobranca': True, 'status': status}
    return {'pago': False, 'cobranca': True}


@app.post('/api/asaas/webhook')
async def asaas_webhook(request: Request):
    token = os.environ.get('ASAAS_WEBHOOK_TOKEN', '')
    if not token or not secrets.compare_digest(token, request.headers.get('asaas-access-token', '')):
        raise HTTPException(401, 'Token inválido.')
    try:
        ev = await request.json()
    except Exception:                                        # noqa: BLE001
        return {'ok': True}
    pag = ev.get('payment') or {}
    job = pag.get('externalReference') or ''
    if ev.get('event') in ('PAYMENT_RECEIVED', 'PAYMENT_CONFIRMED') and RE_JOB.match(job):
        _marcar_pago(job, 'webhook')
    return {'ok': True}


# tela (mesmo endereço do servidor): https://altogeo-motor.onrender.com/
_WEB = os.path.join(RAIZ, 'web')
if os.path.isdir(_WEB):
    app.mount('/', StaticFiles(directory=_WEB, html=True), name='web')
