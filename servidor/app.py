"""Servidor do Gerador de Plantas ALTO GEO (FastAPI).

Rotas:
  GET  /api/saude                     – teste de vida do servidor
  POST /api/ler                       – lê o levantamento (DXF/TXT/CSV/KML/KMZ) e devolve pontos, linhas e avisos
  POST /api/gerar                     – gera a prancha (levantamento + config JSON [+ imagem da situação])
  GET  /api/previa/{job}.jpg          – prévia com marca d'água (sem valor técnico)
  GET  /api/conferencias/{job}        – relatório das conferências
  GET  /api/download/{job}/{tipo}     – PDF/DXF (fase 1: só com a chave ADMIN_TOKEN; fase 2: após o Pix)

Variáveis de ambiente:
  ADMIN_TOKEN      chave do administrador para baixar sem pagamento (testes)
  ALLOWED_ORIGINS  origens liberadas no navegador (ex.: https://altogeo-plantas.netlify.app)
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


def _job_dir(job: str) -> str:
    if not RE_JOB.match(job):
        raise HTTPException(404, 'Trabalho não encontrado.')
    d = os.path.join(JOBS, job)
    if not os.path.isdir(d):
        raise HTTPException(404, 'Trabalho não encontrado ou expirado.')
    return d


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
    return os.path.exists(os.path.join(job_dir, 'PAGO'))      # fase 2: gravado pelo aviso do Pix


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
    json.dump(cfg, open(os.path.join(pasta, 'config.json'), 'w'), ensure_ascii=False, indent=1)
    try:
        pr = Prancha(cfg, pasta)
        pdf, dxf, rel = await run_in_threadpool(pr.gerar, os.path.join(pasta, 'saida'), 'prancha')
        await run_in_threadpool(_previa, pdf, os.path.join(pasta, 'previa.jpg'))
    except Exception as e:                                   # noqa: BLE001
        return JSONResponse({'job': job, 'ok': False, 'erro': f'Falha ao gerar a prancha: {e}'}, status_code=422)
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
    if tipo not in ('pdf', 'dxf'):
        raise HTTPException(404, 'Tipo inválido.')
    rel = json.load(open(os.path.join(d, 'saida', 'prancha_conferencias.json')))
    if rel['erros']:
        raise HTTPException(409, 'A prancha tem erros bloqueantes e não pode ser baixada.')
    if not _autorizado(request, d):
        raise HTTPException(402, 'Pagamento pendente.')
    p = os.path.join(d, 'saida', f'prancha.{tipo}')
    return FileResponse(p, filename=f'Planta_ALTO_GEO.{tipo}',
                        media_type='application/pdf' if tipo == 'pdf' else 'application/dxf')


# tela (mesmo endereço do servidor): https://altogeo-motor.onrender.com/
_WEB = os.path.join(RAIZ, 'web')
if os.path.isdir(_WEB):
    app.mount('/', StaticFiles(directory=_WEB, html=True), name='web')
