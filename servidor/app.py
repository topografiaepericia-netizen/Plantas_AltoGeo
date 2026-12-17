"""Servidor do Geoprancha – plantas, memoriais e locação (FastAPI).

Rotas:
  GET  /api/saude                     – teste de vida do servidor
  POST /api/ler                       – lê o levantamento (DXF/TXT/CSV/KML/KMZ) e devolve pontos, linhas e avisos
  POST /api/gerar                     – gera a prancha (levantamento + config JSON [+ imagem da situação])
  GET  /api/previa/{job}.jpg          – prévia com marca d'água (sem valor técnico)
  GET  /api/conferencias/{job}        – relatório das conferências
  GET  /api/download/{job}/{tipo}     – PDF/DXF (fase 1: só com a chave ADMIN_TOKEN; fase 2: após o Pix)

  GET  /api/sigef/modelo.csv          – modelo do CSV de vértices (georreferenciamento rural)
  POST /api/sigef/gerar               – confere os vértices e gera a Planilha Eletrônica do SIGEF (ODS)
  POST /api/sigef/aceite/{job}        – termo de responsabilidade do credenciado (libera o pagamento)

  POST /api/rural/gerar               – imóvel rural pelas regras do INCRA: planta + memorial (+ planilha ODS se for certificação)

  POST /api/matricula/ler            – uma ou mais fotos/PDFs (páginas) da matrícula georreferenciada → tabela de vértices para conferir (grátis)
  POST /api/matricula/kml            – vértices conferidos → croqui (prévia grátis) + KML/KMZ liberados após o Pix

  POST /api/avaliacao/calcular        – avaliação de imóvel: cálculo, graus e avisos (sem gerar documento)
  POST /api/avaliacao/gerar           – laudo NBR 14653 / PTAM / laudo pericial (PDF + Word)
  POST /api/avaliacao/sugerir         – anúncios da internet para o profissional conferir e aprovar

  POST /api/pagar/{job}               – cria a cobrança Pix (Asaas) e devolve o QR Code
  GET  /api/pagamento/{job}           – situação do pagamento (a tela consulta até cair)
  POST /api/asaas/webhook             – aviso automático de pagamento do Asaas

Variáveis de ambiente:
  ADMIN_TOKEN      chave do administrador para baixar sem pagamento (testes)
  ALLOWED_ORIGINS  origens liberadas no navegador
  (pagamento e armazenamento: ver servidor/externos.py)
"""
import io
import json
from collections import defaultdict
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
from motor import locacao, locacao_pdf, kml      # noqa: E402
from motor import sigef                          # noqa: E402
from motor import matricula as mat               # noqa: E402
from motor import avaliacao as aval, laudo_avaliacao, avaliacao_web, croqui as croq   # noqa: E402
from motor.rural import PranchaRural             # noqa: E402
from motor.cadastral import PranchaCadastral, FIN as CAD_FIN   # noqa: E402
from motor.parcelamento import Parcelamento       # noqa: E402
PARC_FIN = ('desmembramento', 'unificacao')
from motor.terreno import PranchaDeclividade, PranchaVolumetria   # noqa: E402
SEM_MEMORIAL = ('declividade', 'volumetria')
from types import SimpleNamespace                # noqa: E402
from servidor import externos as ext            # noqa: E402
from servidor import chat                        # noqa: E402
from servidor import regras                      # noqa: E402
import datetime                                  # noqa: E402
import threading                                 # noqa: E402

JOBS = os.environ.get('JOBS_DIR', os.path.join(tempfile.gettempdir(), 'altogeo_jobs'))
os.makedirs(JOBS, exist_ok=True)
MAX_MB = 20
EXT_LEV = {'.dxf', '.txt', '.csv', '.kml', '.kmz'}
EXT_IMG = {'.png', '.jpg', '.jpeg'}
VALIDADE_H = 24
RE_JOB = re.compile(r'^[0-9a-f]{32}$')
RE_RECARGA = re.compile(r'^([0-9a-f]{32})-chat-([A-Za-z0-9_]+)$')

app = FastAPI(title='Geoprancha', docs_url=None, redoc_url=None)
origens = [o.strip() for o in os.environ.get('ALLOWED_ORIGINS', 'https://altogeo-plantas.netlify.app').split(',') if o.strip()]
app.add_middleware(CORSMiddleware, allow_origins=origens, allow_methods=['GET', 'POST'], allow_headers=['*'], expose_headers=['Content-Disposition'])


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


KML_MIME, KMZ_MIME = 'application/vnd.google-earth.kml+xml', 'application/vnd.google-earth.kmz'
ARQS = {'previa.jpg': 'image/jpeg', 'saida/prancha.pdf': 'application/pdf', 'saida/prancha.dxf': 'application/dxf',
        'saida/prancha_conferencias.json': 'application/json', 'config.json': 'application/json',
        'saida/memorial.pdf': 'application/pdf', 'saida/dados_memorial.json': 'application/json',
        'saida/memorial_conferencia.json': 'application/json', 'tipo.txt': 'text/plain', 'chat.json': 'application/json',
        'chat_creditos.json': 'application/json', 'saida/resposta.json': 'application/json',
        'saida/locacao.pdf': 'application/pdf', 'saida/locacao.dxf': 'application/dxf',
        'saida/pontos_locacao.csv': 'text/csv', 'saida/pontos_locacao.txt': 'text/plain', 'saida/pontos_locacao.gsi': 'text/plain',
        'saida/pontos_locacao.dat': 'text/plain', 'saida/pontos_locacao.dxf': 'application/dxf',
        'saida/memorial.docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
        'saida/locacao_pontos.json': 'application/json', 'saida/prancha_aceite.json': 'application/json', 'saida/locacao_conferida.json': 'application/json',
        'saida/prancha.kml': KML_MIME, 'saida/prancha.kmz': KMZ_MIME, 'saida/locacao.kml': KML_MIME, 'saida/locacao.kmz': KMZ_MIME,
        'saida/sigef.ods': 'application/vnd.oasis.opendocument.spreadsheet', 'saida/sigef_aceite.json': 'application/json',
        'saida/sigef_relatorio.json': 'application/json', 'saida/pecas.json': 'application/json',
        'saida/pranchas.pdf': 'application/pdf', 'saida/pacote.zip': 'application/zip', 'logo_rt.png': 'image/png',
        'saida/laudo_avaliacao.pdf': 'application/pdf',
        'saida/laudo_avaliacao.docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'}


def _extras(d):
    """arquivos das peças múltiplas (desmembramento): plantas e memoriais de cada lote"""
    p = os.path.join(d, 'saida', 'pecas.json')
    if not os.path.exists(p):
        return []
    out = []
    for pc in json.load(open(p)).get('lotes', []):
        b = pc['arquivo']
        out += [f'saida/{b}.pdf', f'saida/{b}.dxf', f'saida/dados_memorial_{b}.json', f'saida/memorial_{b}.pdf', f'saida/memorial_{b}.docx']
    return out


def _job_dir(job: str) -> str:
    """pasta local do trabalho; se o servidor reiniciou (plano grátis apaga o disco), restaura do armazenamento"""
    if not RE_JOB.match(job):
        raise HTTPException(404, 'Trabalho não encontrado.')
    d = os.path.join(JOBS, job)
    if not os.path.isdir(d) and ext.armazem_ativo():
        rel = ext.buscar(f'{job}/saida/prancha_conferencias.json')
        if rel is not None:
            for rodada in (0, 1):                             # 2ª rodada: arquivos dos lotes listados em pecas.json
                for nome in (list(ARQS) + ['pagamento.json', 'PAGO']) if rodada == 0 else _extras(d):
                    dados = ext.buscar(f'{job}/{nome}')
                    if dados is not None:
                        os.makedirs(os.path.dirname(os.path.join(d, nome)), exist_ok=True)
                        open(os.path.join(d, nome), 'wb').write(dados)
    if not os.path.isdir(d):
        raise HTTPException(404, 'Trabalho não encontrado ou expirado.')
    return d


def _guardar_job(job: str):
    d = os.path.join(JOBS, job)
    for nome, tipo in list(ARQS.items()) + [(x, 'application/octet-stream') for x in _extras(d)]:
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
            fonte = ImageFont.truetype(p, int(min(W, H) * 0.055))
            break
    camada = Image.new('RGBA', (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(camada)
    txt = 'PRÉVIA – SEM VALOR TÉCNICO'
    tw = int(d.textlength(txt, font=fonte)) if fonte else W // 2
    passo_y = int(min(W, H) * 0.28)
    for k, y in enumerate(range(int(H * 0.06), H, passo_y)):
        for x in range(-tw // 2 + (k % 2) * tw // 2, W, tw + int(min(W, H) * 0.12)):
            d.text((x, y), txt, font=fonte, fill=(200, 0, 0, 52))
    camada = camada.rotate(18, resample=Image.BICUBIC)
    Image.alpha_composite(im, camada).convert('RGB').save(destino, quality=82)
    os.remove(base + '.png')


def _autorizado(request: Request, job_dir: str) -> bool:
    token = os.environ.get('ADMIN_TOKEN', '')
    enviado = request.headers.get('x-admin-token') or request.query_params.get('token', '')
    if token and enviado and secrets.compare_digest(token, enviado):
        return True
    return os.path.exists(os.path.join(job_dir, 'PAGO'))      # gravado pelo aviso do Pix (ou pela consulta ao Asaas)


def _admin(request: Request) -> bool:
    token = os.environ.get('ADMIN_TOKEN', '')
    enviado = request.headers.get('x-admin-token') or ''
    return bool(token and enviado and secrets.compare_digest(token, enviado))


# ------------------------------------------------------------------ rotas
_PULSO = {'ultimo': 0.0}


def _pulsar():
    """no máximo 1 vez a cada 6 h: mantém o Supabase ativo (o plano grátis pausa sem uso do banco)"""
    if time.time() - _PULSO['ultimo'] < 6 * 3600:
        return
    _PULSO['ultimo'] = time.time()
    threading.Thread(target=ext.pulso_banco, daemon=True).start()


SUPORTE_EMAIL = os.environ.get('SUPORTE_EMAIL', 'suporte@geoprancha.com.br')
_SUP_USO = defaultdict(list)


@app.post('/api/suporte')
async def suporte(request: Request, nome: str = Form(''), contato: str = Form(...), mensagem: str = Form(...),
                  job: str = Form(''), pagina: str = Form('')):
    """formulário "Fale com o suporte": push no celular do dono + cópia guardada no armazenamento (suporte/AAAA-MM-DD/...json)"""
    contato, mensagem = contato.strip()[:200], mensagem.strip()[:4000]
    if len(contato) < 5 or len(mensagem) < 5:
        raise HTTPException(400, 'Informe um e-mail ou WhatsApp para resposta e escreva a mensagem.')
    ip = (request.headers.get('x-forwarded-for') or (request.client.host if request.client else '?')).split(',')[0].strip()
    agora = time.time()
    _SUP_USO[ip] = [t for t in _SUP_USO[ip] if agora - t < 3600]
    if len(_SUP_USO[ip]) >= 5:
        raise HTTPException(429, f'Muitas mensagens seguidas. Tente de novo em uma hora ou escreva para {SUPORTE_EMAIL}.')
    _SUP_USO[ip].append(agora)
    reg = {'quando': datetime.datetime.now().isoformat(timespec='seconds'), 'nome': nome.strip()[:120], 'contato': contato,
           'mensagem': mensagem, 'trabalho': re.sub(r'[^0-9a-f]', '', job)[:32], 'pagina': pagina[:200]}
    chave = f"suporte/{reg['quando'][:10]}/{uuid.uuid4().hex[:10]}.json"
    try:
        await run_in_threadpool(ext.guardar_bytes, json.dumps(reg, ensure_ascii=False, indent=1).encode(), chave)
    except Exception:                                        # noqa: BLE001
        pass
    txt = f"{reg['nome'] or 'Sem nome'} – {contato}\n{mensagem}" + (f"\nTrabalho: {reg['trabalho']}" if reg['trabalho'] else '')
    await run_in_threadpool(ext.avisar_suporte, 'Geoprancha - suporte', txt)
    print(f'[suporte] {reg["quando"]} {contato}: {mensagem[:200]!r}', flush=True)
    return {'ok': True, 'email': SUPORTE_EMAIL}


@app.get('/api/saude')
def saude():
    _pulsar()
    return {'ok': True, 'servico': 'geoprancha'}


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
    if not _rt_ok(cfg):
        raise HTTPException(400, RT_MSG)
    job = uuid.uuid4().hex
    pasta = os.path.join(JOBS, job)
    os.makedirs(pasta)
    lev = await _salvar(levantamento, pasta, 'levantamento', EXT_LEV)
    cfg['levantamento'] = os.path.basename(lev)              # caminhos sempre definidos pelo servidor
    cfg.pop('situacao_img', None)
    if situacao is not None and situacao.filename:
        cfg['situacao_img'] = os.path.basename(await _salvar(situacao, pasta, 'situacao', EXT_IMG))
    cfg.pop('saida', None)
    try:                                                     # correções gravadas do profissional que viram padrão
        cfg, aplicados = regras.aplicar_padroes(cfg, regras.todas_para_aplicar(cfg), chat.aplicar, chat.permitido_padrao)
        if aplicados:
            cfg['regras_aplicadas'] = aplicados
    except Exception:                                        # noqa: BLE001
        pass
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
    cfg['responsavel'] = {'nome': 'PROFISSIONAL DE DEMONSTRAÇÃO', 'titulo': 'Exemplo Geoprancha', 'registro': 'Sem validade técnica'}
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


RT_CAMPOS = ('nome', 'titulo', 'registro')
RT_MSG = 'Informe nome, título e registro do responsável técnico. Eles saem no carimbo e na assinatura da peça.'


def _rt_ok(cfg):
    """peça vendida sempre sai com o RT do comprador (nunca com dados de terceiros)"""
    rt = cfg.get('responsavel') or {}
    return isinstance(rt, dict) and all(str(rt.get(k) or '').strip() and '[A PREENCHER]' not in str(rt.get(k)) for k in RT_CAMPOS)


def _logo_rt(cfg, pasta):
    """logomarca do profissional (cadastro): vem como data URL PNG/JPEG; vira logo_rt.png (fundo branco) na pasta do trabalho"""
    rt = cfg.get('responsavel') or {}
    dado = rt.pop('logo', None)
    if not dado:
        return
    import base64
    from PIL import Image
    try:
        cab, b64 = dado.split(',', 1)
        assert cab.startswith('data:image/') and ('png' in cab or 'jpeg' in cab or 'jpg' in cab)
        bruto = base64.b64decode(b64)
        assert len(bruto) <= 3 * 1024 * 1024
        im = Image.open(io.BytesIO(bruto))
        im.load()
    except Exception:                                        # noqa: BLE001
        raise HTTPException(400, 'Logomarca inválida: use PNG ou JPG de até 3 MB.')
    if im.mode in ('RGBA', 'LA', 'P'):
        im = im.convert('RGBA')
        fundo = Image.new('RGB', im.size, (255, 255, 255))
        fundo.paste(im, mask=im.split()[-1])
        im = fundo
    im = im.convert('RGB')
    im.thumbnail((1200, 600))
    im.save(os.path.join(pasta, 'logo_rt.png'))
    rt['logo_arquivo'] = 'logo_rt.png'


def _gerar_sync(job, pasta, cfg):
    """gera a prancha (bloqueante). Devolve (rel, resposta)."""
    if not _rt_ok(cfg):
        raise ValueError(RT_MSG)
    _logo_rt(cfg, pasta)
    json.dump(cfg, open(os.path.join(pasta, 'config.json'), 'w'), ensure_ascii=False, indent=1)
    saida = os.path.join(pasta, 'saida')
    lotes = []
    if cfg.get('finalidade') in PARC_FIN:                   # desmembramento / unificação: planta geral (+ plantas dos lotes)
        pa = Parcelamento(cfg, pasta)
        rel = pa.gerar(saida)
        pr = pa.geral
        pdf = os.path.join(saida, 'prancha.pdf')
        for nome_lote, arq, pl in pa.lotes:
            _salvar_dados_memorial(pl, os.path.join(saida, f'dados_memorial_{arq}.json'))
            lotes.append({'nome': nome_lote, 'arquivo': arq, 'area': round(pl.per['area'], 4)})
        json.dump({'modo': cfg['finalidade'], 'lotes': lotes}, open(os.path.join(saida, 'pecas.json'), 'w'), ensure_ascii=False)
        _pacote_pranchas(saida, lotes)
        json.dump(rel, open(os.path.join(saida, 'prancha_conferencias.json'), 'w'), ensure_ascii=False, indent=1)
    else:
        fin = cfg.get('finalidade')
        pr = (PranchaDeclividade(cfg, pasta) if fin == 'declividade' else PranchaVolumetria(cfg, pasta) if fin == 'volumetria'
              else PranchaCadastral(cfg, pasta) if fin in CAD_FIN else Prancha(cfg, pasta))
        pdf, dxf, rel = pr.gerar(saida, 'prancha')
    if cfg.get('regras_aplicadas'):
        rel['conferencias'].append('Padrões gravados do profissional aplicados: ' + '; '.join(cfg['regras_aplicadas']))
        json.dump(rel, open(os.path.join(saida, 'prancha_conferencias.json'), 'w'), ensure_ascii=False, indent=1)
    _previa(pdf, os.path.join(pasta, 'previa.jpg'))
    _salvar_dados_memorial(pr, os.path.join(pasta, 'saida', 'dados_memorial.json'))
    try:                                                     # Google Earth: mesmas coordenadas da tabela analítica
        rt = cfg.get('responsavel') or {}
        kml.salvar(os.path.join(pasta, 'saida', 'prancha'),
                   kml.prancha(pr.per, pr.epsg, pr.lev.get('pontos', []),
                               titulo='Geoprancha – ' + str((cfg.get('carimbo') or {}).get('endereco') or 'prancha'),
                               rodape=f"RT: {rt.get('nome', '')} – {rt.get('registro', '')}"))
    except Exception as e:                                   # noqa: BLE001
        rel['avisos'].append(f'KML/KMZ não gerado: {e}')
    for f in ('memorial.pdf', 'memorial.docx', 'memorial_conferencia.json'):    # prancha mudou: memorial tem de ser refeito
        q = os.path.join(pasta, 'saida', f)
        if os.path.exists(q):
            os.remove(q)
            ext.apagar(f'{job}/saida/{f}') if hasattr(ext, 'apagar') else None
    bloqueada = bool(rel['erros'])
    resp = {'job': job, 'ok': not bloqueada, 'bloqueada': bloqueada, 'previa': f'/api/previa/{job}.jpg', 'lotes': lotes,
            'area_m2': round(pr.per['area'], 4), 'perimetro_m': round(pr.per['perimetro'], 4), 'escala': pr.esc,
            'erros': rel['erros'], 'avisos': rel['avisos'], 'pendencias': rel['pendencias'], 'conferencias': rel['conferencias']}
    try:                                                     # para reabrir o trabalho depois ("Meus trabalhos")
        json.dump(resp, open(os.path.join(pasta, 'saida', 'resposta.json'), 'w'), ensure_ascii=False)
    except Exception:                                        # noqa: BLE001
        pass
    threading.Thread(target=_guardar_job, args=(job,), daemon=True).start()
    return rel, resp


def _pacote_pranchas(saida, lotes):
    """PDF único com todas as pranchas (geral + lotes)"""
    from pypdf import PdfWriter
    w = PdfWriter()
    for b in ['prancha'] + [x['arquivo'] for x in lotes]:
        w.append(os.path.join(saida, b + '.pdf'))
    w.write(os.path.join(saida, 'pranchas.pdf'))


def _pacote_zip(d):
    """ZIP com todas as peças do trabalho (PDF, DXF, KML/KMZ, memoriais)"""
    import zipfile
    saida = os.path.join(d, 'saida')
    z = os.path.join(saida, 'pacote.zip')
    nomes = ['prancha.pdf', 'prancha.dxf', 'prancha.kml', 'prancha.kmz', 'memorial.pdf', 'memorial.docx', 'sigef.ods']
    nomes += [x.split('/', 1)[1] for x in _extras(d) if x.endswith(('.pdf', '.dxf', '.docx'))]
    with zipfile.ZipFile(z, 'w', zipfile.ZIP_DEFLATED) as zf:
        for n in nomes:
            p = os.path.join(saida, n)
            if os.path.exists(p):
                zf.write(p, n.replace('prancha', 'Planta_Geral') if os.path.exists(os.path.join(saida, 'pecas.json')) else n)
    return z


async def _gerar_job(job, pasta, cfg):
    try:
        _, resp = await run_in_threadpool(_gerar_sync, job, pasta, cfg)
    except Exception as e:                                   # noqa: BLE001
        return JSONResponse({'job': job, 'ok': False, 'erro': f'Falha ao gerar a prancha: {e}'}, status_code=422)
    return resp


# ------------------------------------------------------------------ chat de comandos (IA)
@app.post('/api/chat/{job}')
async def chat_prancha(job: str, request: Request, mensagem: str = Form(''), anexos: list[UploadFile] | None = File(None)):
    d = _job_dir(job)
    dono = _admin(request)                 # o dono do Geoprancha treinando: o que ele ensina vale para todos
    if _tipo_job(d) in ('locacao', 'rural', 'sigef'):
        raise HTTPException(400, 'O chat ainda não está disponível para a locação de obra e o imóvel rural.')
    if not chat.ativo():
        raise HTTPException(503, 'Chat ainda não configurado no servidor.')
    msg = mensagem.strip()[:2000]
    anexos = [a for a in (anexos or []) if a is not None and a.filename]
    if not msg and not anexos:
        raise HTTPException(400, 'Escreva o comando ou anexe um arquivo.')
    if len(anexos) > 5:
        raise HTTPException(400, 'Anexe no máximo 5 arquivos por mensagem.')
    arqs = []
    if anexos:
        pa = os.path.join(d, 'anexos_chat')
        os.makedirs(pa, exist_ok=True)
        total = 0
        for a in anexos:
            nome = os.path.basename(a.filename)
            if os.path.splitext(nome)[1].lower() not in chat.ANEXOS_OK:
                raise HTTPException(400, f'{nome}: formato não aceito no chat (foto, PDF, Word, TXT/CSV, DXF, KML, KMZ).')
            dado = await a.read()
            total += len(dado)
            if total > 25 * 1024 * 1024:
                raise HTTPException(400, 'Anexos acima de 25 MB por mensagem.')
            cam = os.path.join(pa, f'{uuid.uuid4().hex[:8]}_{nome}')
            open(cam, 'wb').write(dado)
            arqs.append((nome, cam))
        msg = msg or 'Analise o(s) anexo(s) e me diga o que encontrou em relação a esta prancha.'
    hp = os.path.join(d, 'chat.json')
    hist = json.load(open(hp)) if os.path.exists(hp) else []
    usadas = sum(1 for m in hist if chat.e_mensagem_do_usuario(m))
    if usadas >= _chat_limite(d):
        n, v = ext.chat_recarga()
        return JSONResponse({'recarga': True, 'usadas': usadas, 'limite': _chat_limite(d), 'msgs_recarga': n, 'preco_recarga': v,
                             'erro': f'Você usou as {usadas} mensagens disponíveis neste trabalho. Faça uma recarga por Pix para liberar mais {n} mensagens.'},
                            status_code=402)
    cfg = json.load(open(os.path.join(d, 'config.json')))
    rel = json.load(open(os.path.join(d, 'saida', 'prancha_conferencias.json')))
    dm = json.load(open(os.path.join(d, 'saida', 'dados_memorial.json')))
    lados = [dict(de=l['v'], para=l['to'], dist=round(l['dist'], 2), az=round(l['az'], 6), confrontante=l.get('conf'), doc=l.get('conf_doc'))
             for l in dm['per']['lados']] + [{'area_m2': round(dm['per']['area'], 2), 'perimetro_m': round(dm['per']['perimetro'], 2)}]

    fin = cfg.get('finalidade') or 'planialtimetrico'
    def _gravar(t, f, p, abr='minha', orgao=''):
        if dono and abr == 'todos':                                              # treinamento do dono: vale para todos
            return regras.gravar_base(t, f, p, validar=chat.permitido_padrao)
        if dono and abr == 'regiao':                                             # exigência da região ensinada pelo dono: já aprovada
            ok, m, prop = regras.propor_regiao(cfg, t, f, p, orgao, validar=chat.permitido_padrao)
            if prop:
                regras.decidir(prop['municipio'], prop['id'], 'aprovar')
                m = f"Exigência da região ({prop['municipio_nome']}) gravada e aprovada: vale para todos os profissionais dali."
            return ok, m
        ok, m = regras.gravar(cfg, t, f, p, validar=chat.permitido_padrao)       # vale na hora para quem ensinou
        if ok and abr == 'regiao':                                               # e vai para a aprovação do dono
            ok2, m2, prop = regras.propor_regiao(cfg, t, f, p, orgao, validar=chat.permitido_padrao)
            if prop:
                ext.avisar_suporte('Geoprancha - regra da região para aprovar',
                                   f"{prop['municipio_nome']} ({prop.get('orgao') or 'órgão não informado'}):\n{prop['texto']}\n"
                                   f"Aprovar: {os.environ.get('SITE_URL', 'https://geoprancha.com.br')}/app?admin=regras")
            m = m + ' ' + m2
        return ok, m

    reg = SimpleNamespace(
        texto=lambda: regras.para_prompt(regras.do_profissional(cfg), fin)
        + '\n\nEXIGÊNCIAS APROVADAS DA REGIÃO (' + str((cfg.get('carimbo') or {}).get('municipio') or 'município não informado') + '):\n'
        + regras.regiao_para_prompt(cfg, fin)
        + '\n\nPADRÃO GEOPRANCHA (treinamento do dono do sistema; vale para todos, salvo regra contrária do profissional acima):\n'
        + regras.base_para_prompt(fin)
        + ('\n\n[QUEM ESTÁ FALANDO É O DONO DO GEOPRANCHA: o que ele corrigir grave com abrangencia "todos" (vale para todos os '
           'profissionais); use "minha" só para dado da identidade do escritório dele (logo, empresa, carimbo).]' if dono else ''),
        gravar=_gravar,
        esquecer=lambda n: regras.esquecer(cfg, n))

    def _fazer():
        blocos, av = chat.blocos_anexos(arqs, leitor.ler) if arqs else ([], [])
        texto, h2, c2, res = chat.conversar(hist, msg + (('\n(Avisos dos anexos: ' + '; '.join(av) + ')') if av else ''), cfg, rel, lados,
                                            lambda c: _gerar_sync(job, d, c), anexos=blocos, regras=reg)
        return texto, chat.limpar_historico(h2), c2, res
    try:
        texto, hist2, cfg2, resultado = await run_in_threadpool(_fazer)
    except RuntimeError as e:
        raise HTTPException(502, str(e))
    json.dump(hist2, open(hp, 'w'), ensure_ascii=False)
    if cfg2 != cfg and resultado is None:                    # alterou mas não refez: grava a config para a próxima
        json.dump(cfg2, open(os.path.join(d, 'config.json'), 'w'), ensure_ascii=False, indent=1)
    threading.Thread(target=_guardar_job, args=(job,), daemon=True).start()
    return {'resposta': texto, 'resultado': resultado, 'usadas': usadas + 1, 'limite': _chat_limite(d)}


def _creditos(d):
    p = os.path.join(d, 'chat_creditos.json')
    return json.load(open(p)) if os.path.exists(p) else {'extras': 0, 'pagos': [], 'pendente': None}


def _salvar_creditos(job, d, c):
    b = json.dumps(c).encode()
    open(os.path.join(d, 'chat_creditos.json'), 'wb').write(b)
    ext.guardar_bytes(b, f'{job}/chat_creditos.json')


def _chat_limite(d):
    return ext.chat_gratis() + int(_creditos(d).get('extras', 0))


def _aplicar_recarga(job, pagamento_id):
    d = os.path.join(JOBS, job)
    if not os.path.isdir(d):
        try:
            d = _job_dir(job)
        except HTTPException:
            return False
    c = _creditos(d)
    if pagamento_id in c['pagos']:                           # idempotente: webhook e consulta não somam duas vezes
        return True
    n, _ = ext.chat_recarga()
    c['extras'] = int(c.get('extras', 0)) + n
    c['pagos'].append(pagamento_id)
    c['pendente'] = None
    _salvar_creditos(job, d, c)
    threading.Thread(target=ext.avisar_venda, daemon=True, args=('Recarga do chat', f'Recarga de chat paga. Trabalho {job[:8]}.')).start()
    return True


@app.post('/api/chat_recarga/{job}')
async def chat_recarga(job: str, nome: str = Form(...), cpf_cnpj: str = Form(...), email: str = Form('')):
    d = _job_dir(job)
    if not ext.asaas_ativo():
        raise HTTPException(503, 'Pagamento por Pix ainda não configurado.')
    doc = ''.join(ch for ch in cpf_cnpj if ch.isdigit())
    if len(doc) not in (11, 14) or len(nome.strip()) < 3:
        raise HTTPException(400, 'Informe nome e CPF (11 dígitos) ou CNPJ (14 dígitos) válidos.')
    n, v = ext.chat_recarga()
    c = _creditos(d)
    ref = f'{job}-chat-{len(c["pagos"]) + 1}x{uuid.uuid4().hex[:6]}'
    vence = (datetime.date.today() + datetime.timedelta(days=1)).isoformat()
    try:
        cob = await run_in_threadpool(ext.criar_cobranca_pix, job, nome.strip(), doc, email.strip(), vence, v,
                                      f'Geoprancha – recarga do chat ({n} mensagens)', ref)
    except RuntimeError as e:
        raise HTTPException(502, str(e))
    c['pendente'] = cob['id']
    _salvar_creditos(job, d, c)
    return {**cob, 'msgs_recarga': n}


@app.get('/api/chat_recarga/{job}')
async def chat_recarga_status(job: str):
    d = _job_dir(job)
    c = _creditos(d)
    if c.get('pendente') and ext.asaas_ativo():
        status, ref = await run_in_threadpool(ext.status_cobranca, c['pendente'])
        m = RE_RECARGA.match(ref or '')
        if status in ext.PAGO and m and m.group(1) == job:
            _aplicar_recarga(job, c['pendente'])
            c = _creditos(d)
    return {'liberado': not c.get('pendente'), 'limite': _chat_limite(d)}


@app.get('/api/previa/{job}.jpg')
def previa(job: str):
    p = os.path.join(_job_dir(job), 'previa.jpg')
    if not os.path.exists(p):
        raise HTTPException(404, 'Prévia não disponível.')
    return FileResponse(p, media_type='image/jpeg', headers={'Cache-Control': 'no-store'})


@app.get('/api/admin/regras_regiao')
def admin_regras_regiao(request: Request):
    """painel do dono: exigências da região propostas pelos profissionais (pendentes, aprovadas, recusadas)"""
    if not _admin(request):
        raise HTTPException(403, 'Só o administrador.')
    return {'regras': regras.pendentes()}


@app.post('/api/admin/regras_regiao')
def admin_decidir(request: Request, municipio: str = Form(...), id: str = Form(...), decisao: str = Form(...), texto: str = Form('')):
    if not _admin(request):
        raise HTTPException(403, 'Só o administrador.')
    if decisao not in ('aprovar', 'recusar', 'remover'):
        raise HTTPException(400, 'Decisão inválida.')
    ok, m = regras.decidir(municipio, id, decisao, texto)
    if not ok:
        raise HTTPException(404, m)
    return {'ok': True}


@app.get('/api/admin/regras_base')
def admin_regras_base(request: Request):
    """painel do dono: padrão Geoprancha (treinamentos do dono que valem para todos)"""
    if not _admin(request):
        raise HTTPException(403, 'Só o administrador.')
    return {'regras': list(reversed(regras.base()))}


@app.post('/api/admin/regras_base')
def admin_regras_base_editar(request: Request, decisao: str = Form(...), id: str = Form(''), texto: str = Form(''),
                             finalidade: str = Form('todas')):
    if not _admin(request):
        raise HTTPException(403, 'Só o administrador.')
    if decisao == 'nova':
        ok, m = regras.gravar_base(texto, finalidade)
    elif decisao in ('salvar', 'remover'):
        ok, m = regras.editar_base(id, decisao, texto)
    else:
        raise HTTPException(400, 'Decisão inválida.')
    if not ok:
        raise HTTPException(400, m)
    return {'ok': True}


@app.get('/api/trabalho/{job}')
def trabalho(job: str):
    """estado do trabalho para reabrir (Meus trabalhos / link do trabalho): tipo, pago, prévia e resumo"""
    d = _job_dir(job)
    tipo = _tipo_job(d)
    out = {'job': job, 'tipo': tipo, 'pago': os.path.exists(os.path.join(d, 'PAGO')),
           'previa': f'/api/previa/{job}.jpg' if os.path.exists(os.path.join(d, 'previa.jpg')) else None,
           'memorial': os.path.exists(os.path.join(d, 'saida', 'memorial.pdf'))}
    p = os.path.join(d, 'saida', 'resposta.json')
    if os.path.exists(p):
        out['resposta'] = json.load(open(p))
    q = os.path.join(d, 'saida', 'prancha_conferencias.json')
    if os.path.exists(q):
        rel = json.load(open(q))
        out['rel'] = {k: rel.get(k) for k in ('erros', 'avisos', 'pendencias', 'conferencias', 'nome_arquivo')}
    return out


@app.get('/api/conferencias/{job}')
def conferencias(job: str):
    p = os.path.join(_job_dir(job), 'saida', 'prancha_conferencias.json')
    if not os.path.exists(p):
        raise HTTPException(404, 'Relatório não disponível.')
    return json.load(open(p))


@app.get('/api/download/{job}/{tipo}')
def download(job: str, tipo: str, request: Request):
    d = _job_dir(job)
    ARQ = {'pdf': ('prancha.pdf', 'Prancha_Geoprancha.pdf', 'application/pdf'),
           'dxf': ('prancha.dxf', 'Prancha_Geoprancha.dxf', 'application/dxf'),
           'kml': ('prancha.kml', 'Prancha_Geoprancha.kml', KML_MIME), 'kmz': ('prancha.kmz', 'Prancha_Geoprancha.kmz', KMZ_MIME),
           'memorial_pdf': ('memorial.pdf', 'Memorial_Descritivo.pdf', 'application/pdf'),
           'memorial_docx': ('memorial.docx', 'Memorial_Descritivo.docx',
                             'application/vnd.openxmlformats-officedocument.wordprocessingml.document')}
    conf_loc = os.path.join(d, 'saida', 'locacao_conferida.json')
    pts_ext = json.load(open(conf_loc)).get('ext', 'csv') if os.path.exists(conf_loc) else 'csv'
    ARQ.update({'loc_pdf': ('locacao.pdf', 'Locacao_de_Obra.pdf', 'application/pdf'),
                'loc_dxf': ('locacao.dxf', 'Locacao_de_Obra.dxf', 'application/dxf'),
                'loc_pontos': (f'pontos_locacao.{pts_ext}', f'Pontos_Locacao.{pts_ext}', 'text/plain'),
                'loc_kml': ('locacao.kml', 'Locacao_de_Obra.kml', KML_MIME), 'loc_kmz': ('locacao.kmz', 'Locacao_de_Obra.kmz', KMZ_MIME)})
    ARQ['sigef_ods'] = ('sigef.ods', 'Planilha_SIGEF.ods', 'application/vnd.oasis.opendocument.spreadsheet')
    ARQ['pacote'] = ('pacote.zip', 'Geoprancha_pecas.zip', 'application/zip')
    ARQ['laudo_pdf'] = ('laudo_avaliacao.pdf', 'Laudo_Avaliacao.pdf', 'application/pdf')
    ARQ['laudo_docx'] = ('laudo_avaliacao.docx', 'Laudo_Avaliacao.docx',
                         'application/vnd.openxmlformats-officedocument.wordprocessingml.document')
    if os.path.exists(os.path.join(d, 'saida', 'pecas.json')) and json.load(open(os.path.join(d, 'saida', 'pecas.json'))).get('lotes'):
        ARQ['pdf'] = ('pranchas.pdf', 'Pranchas_Desmembramento.pdf', 'application/pdf')
        ARQ['memorial_docx'] = ('memorial.docx', 'Memoriais_Word.zip', 'application/zip')
    if tipo not in ARQ:
        raise HTTPException(404, 'Tipo inválido.')
    if tipo == 'sigef_ods' and _tipo_job(d) not in ('sigef', 'rural'):
        raise HTTPException(404, 'Arquivo não pertence a este trabalho.')
    if (_tipo_job(d) == 'avaliacao') != tipo.startswith('laudo_'):
        raise HTTPException(404, 'Arquivo não pertence a este trabalho.')
    if _tipo_job(d) == 'sigef' and tipo != 'sigef_ods':
        raise HTTPException(404, 'Arquivo não pertence a este trabalho.')
    rel = json.load(open(os.path.join(d, 'saida', 'prancha_conferencias.json')))
    if _tipo_job(d) == 'kml':                                # matrícula/planta → Google Earth: só o KML e o KMZ
        if tipo not in ('kml', 'kmz'):
            raise HTTPException(404, 'Arquivo não pertence a este trabalho.')
        nm = rel.get('nome_arquivo') or 'Matricula'
        ARQ[tipo] = (f'prancha.{tipo}', f'{nm}.{tipo}', ARQ[tipo][2])
    if rel['erros']:
        raise HTTPException(409, 'A prancha tem erros bloqueantes e não pode ser baixada.')
    if not _autorizado(request, d):
        raise HTTPException(402, 'Pagamento pendente.')
    if tipo == 'sigef_ods' and _tipo_job(d) == 'sigef' and not os.path.exists(os.path.join(d, 'saida', 'sigef_aceite.json')):
        raise HTTPException(409, 'Confira a tabela de vértices e aceite o termo de responsabilidade antes de baixar a planilha.')
    if tipo == 'loc_pontos' and not os.path.exists(os.path.join(d, 'saida', 'locacao_conferida.json')):
        raise HTTPException(409, 'Confira o encaixe no PDF/DXF e aceite o termo de responsabilidade antes de baixar os pontos para a estação/RTK.')
    if tipo == 'pacote':
        _pacote_zip(d)
    arq, nome, mime = ARQ[tipo]
    p = os.path.join(d, 'saida', arq)
    if not os.path.exists(p):
        raise HTTPException(404, 'Arquivo não encontrado.')
    return FileResponse(p, filename=nome, media_type=mime)



# ------------------------------------------------------------------ encaixe de projeto – locação de obra
EXT_PROJ = {'.dxf'}


LOC_EXTS = ('csv', 'txt', 'gsi', 'dat', 'dxf')
TERMO_PRANCHA = ('Declaro, como responsável técnico, que conferi a prancha (medidas, azimutes, rumos, coordenadas, confrontantes, '
                 'textos e layout) e que assumo a responsabilidade técnica pelas peças (ART/TRT). O Geoprancha é ferramenta de '
                 'apoio e não substitui a análise do profissional.')
TERMO_LOCACAO_VERSAO = 'loc-2026-12-06'
TERMO_LOCACAO = ('Declaro, como responsável técnico, que analisei e conferi o encaixe do projeto e os arquivos gerados '
                 '(PDF, DXF e pontos) antes da locação. A conferência em campo dos pontos de referência, a locação e '
                 'eventuais erros dela decorrentes são de minha exclusiva responsabilidade técnica (ART/TRT). '
                 'O Geoprancha é ferramenta de apoio ao cálculo e não substitui a análise do profissional.')
LOC_POS_CONFERENCIA = tuple(f'pontos_locacao.{e}' for e in LOC_EXTS) + ('locacao_conferida.json',)


def _epsg_loc(r, cfg):
    """EPSG SIRGAS 2000 / UTM do levantamento: do arquivo, ou do fuso informado (ex.: '22 S')."""
    m = re.match(r'^EPSG:(\d+)$', str(r.get('crs') or ''))
    if m:
        return int(m.group(1))
    m = re.match(r'^\s*(\d{1,2})\s*([NS])', str(cfg.get('fuso') or ''), re.I)
    if not m:
        raise ValueError('informe o fuso UTM do levantamento')
    return (31960 if m.group(2).upper() == 'S' else 31954) + int(m.group(1))


@app.get('/api/locacao/formatos')
def locacao_formatos():
    return {k: v[0] for k, v in locacao.FORMATOS.items()} | {'tipos': locacao.ROTULO}


@app.post('/api/locacao/ler')
async def locacao_ler(levantamento: UploadFile = File(...), projeto: UploadFile = File(...)):
    _limpar_antigos()
    job = uuid.uuid4().hex
    pasta = os.path.join(JOBS, job)
    os.makedirs(os.path.join(pasta, 'saida'))
    open(os.path.join(pasta, 'tipo.txt'), 'w').write('locacao')
    lev = await _salvar(levantamento, pasta, 'levantamento', EXT_LEV)
    prj = await _salvar(projeto, pasta, 'projeto', EXT_PROJ)
    try:
        r = await run_in_threadpool(leitor.ler, lev)
        p = await run_in_threadpool(locacao.ler_projeto, prj)
    except Exception as e:                                   # noqa: BLE001
        raise HTTPException(422, f'Não foi possível ler os arquivos: {e}')
    grupos = defaultdict(list)
    for pt in r['pontos']:
        grupos[pt.get('cod') or pt.get('camada') or 'sem código'].append(pt['n'])
    return {'job': job, 'crs': r['crs'], 'avisos': r['avisos'], 'grupos': grupos,
            'pontos': [{k: q.get(k) for k in ('n', 'E', 'N', 'cod')} for q in r['pontos']],
            'camadas': p['resumo'], 'sistema': locacao.detectar_sistema(p)}


@app.post('/api/locacao/gerar/{job}')
async def locacao_gerar(job: str, config: str = Form(...)):
    d = _job_dir(job)
    if _tipo_job(d) != 'locacao':
        raise HTTPException(400, 'Trabalho não é de locação.')
    try:
        cfg = json.loads(config)
    except Exception:                                        # noqa: BLE001
        raise HTTPException(400, 'Configuração inválida.')
    if not _rt_ok(cfg):
        raise HTTPException(400, RT_MSG)
    _logo_rt(cfg, d)

    def _fazer():
        json.dump(cfg, open(os.path.join(d, 'config.json'), 'w'), ensure_ascii=False, indent=1)
        lev = [f for f in os.listdir(d) if f.startswith('levantamento')][0]
        r = leitor.ler(os.path.join(d, lev))
        P = {}
        for pt in r['pontos']:
            P.setdefault(pt['n'], (pt['E'], pt['N']))
        proj = locacao.ler_projeto(os.path.join(d, 'projeto.dxf'))
        sistema = locacao.detectar_sistema(proj)
        refs, refs_info, faltam = [], [], []
        for rf in cfg.get('refs', []):
            g = locacao.geometria_ref(proj, rf.get('camadas', []))
            en = [P[n] for n in rf.get('pontos', []) if n in P]
            faltam += [n for n in rf.get('pontos', []) if n not in P]
            if g is not None and en:
                refs.append((g, en, rf.get('nome', 'referência')))
                refs_info.append((rf.get('nome', 'referência'), en))
        rel = dict(erros=[], avisos=[], pendencias=[], conferencias=[])
        try:                                                 # fuso / MC a partir do sistema do levantamento
            ep = int(str(r['crs']).split(':')[1])
            fz = ep - 31960 if 31960 < ep < 32000 else ep - 31954
            cfg.setdefault('fuso', f'{fz} S' if 31960 < ep < 32000 else f'{fz} N')
            cfg.setdefault('mc', f'{abs(fz * 6 - 183)}° {"O" if fz * 6 - 183 < 0 else "L"}')
        except Exception:                                    # noqa: BLE001
            rel['pendencias'].append('[A PREENCHER] Sistema de coordenadas do levantamento (fuso UTM).')
        kc = cfg.get('carimbo', {})
        for campo_, nome_ in (('proprietario', 'Obra / proprietário'), ('endereco', 'Endereço'), ('art', 'ART/TRT nº'), ('data', 'Data')):
            if not kc.get(campo_):
                rel['pendencias'].append(f'[A PREENCHER] {nome_} no carimbo.')
        if faltam:
            rel['erros'].append(f"Pontos de campo não encontrados: {', '.join(faltam)}")
        if not refs:
            rel['erros'].append('Escolha a referência do encaixe (meio-fio ou muro): camada do projeto e pontos de campo.')
            return rel, None
        enc = locacao.encaixar(refs, sistema=sistema)
        if not enc.get('ok'):
            rel['erros'].append(enc.get('erro', 'Falha no encaixe.'))
            return rel, None
        enc['sistema'] = sistema
        tol = float(cfg.get('tolerancia_m', 0.05))
        if not enc['determinado']:
            rel['erros'].append('As referências não definem a posição do projeto ao longo da via (ex.: só um meio-fio reto). '
                                'Acrescente uma segunda referência: muro lateral, divisa ou outro meio-fio em outra direção.')
        if enc['max'] > tol:
            rel['erros'].append(f"Resíduo máximo do encaixe {enc['max'] * 1000:.1f} mm acima da tolerância de {tol * 1000:.0f} mm: "
                                f"conferir se a camada do projeto e os pontos de campo são do mesmo elemento.")
        rel['conferencias'].append(f"Projeto em coordenadas {'UTM' if sistema == 'UTM' else 'locais'}; encaixe rígido sem escala; rotação {enc['rotacao']:.4f}°.".replace('.', ',', 1) if False else
                                  f"Projeto em coordenadas {'UTM' if sistema == 'UTM' else 'locais'}; encaixe rígido sem escala; rotação {enc['rotacao']:.4f}°".replace('.', ',') + '.')
        rel['conferencias'].append(f"Resíduo RMS {enc['rms'] * 1000:.1f} mm; máximo {enc['max'] * 1000:.1f} mm".replace('.', ',') + f" em {sum(len(e) for _, e in refs_info)} pontos de referência.")
        pts, avisos, malha = locacao.elementos(proj, cfg.get('mapa', {}), float(cfg.get('tol_esquadro', 0.5)))
        if not pts:
            rel['erros'].append('Nenhum elemento a locar: indique as camadas de pilares, estacas, eixos, lamelas ou cantos.')
        for p in pts:
            p['E'], p['N'] = locacao.aplicar(enc, p['x'], p['y'])
        perim = [P[n] for n in cfg.get('perimetro', []) if n in P]
        if len(perim) >= 3:
            from shapely.geometry import Polygon as _Pg, Point as _Pt
            lote = _Pg(perim)
            fora = [p['id'] for p in pts if p['tipo'] in ('pilar', 'bloco', 'estaca', 'cantos', 'lamela') and not lote.buffer(0.001).contains(_Pt(p['E'], p['N']))]
            if fora:
                rel['avisos'].append(f"Pontos fora do terreno levantado: {', '.join(fora[:12])}{'…' if len(fora) > 12 else ''} – conferir o encaixe.")
        rel['avisos'] += avisos
        rel['conferencias'].append((f"{len(pts)} pontos de locação; malha da obra a {malha:.2f}° (desvios acima de {cfg.get('tol_esquadro', 0.5)}° são avisados).").replace('.', ',').rstrip(',') + '.' if malha is not None
                                   else f'{len(pts)} pontos de locação.')
        saida = os.path.join(d, 'saida')
        for f in LOC_POS_CONFERENCIA:                        # encaixe refeito: a conferência anterior perde a validade
            if os.path.exists(os.path.join(saida, f)):
                os.remove(os.path.join(saida, f))
                ext.apagar(f'{job}/saida/{f}')
        # pontos guardados com precisão total; o arquivo da estação/RTK só sai depois da conferência do encaixe
        json.dump({'pontos': [{k: p[k] for k in ('id', 'tipo', 'E', 'N', 'desc') if k in p} | ({'Z': p['Z']} if 'Z' in p else {}) for p in pts]},
                  open(os.path.join(saida, 'locacao_pontos.json'), 'w'), ensure_ascii=False)
        locacao.dxf_locacao(os.path.join(saida, 'locacao.dxf'), proj, enc, pts, [e for _, en in refs_info for e in en], perim or None)
        pl = []
        for gs in proj['camadas'].values():
            for k, g in gs:
                if k in ('lin', 'pol'):
                    pl.append(([locacao.aplicar(enc, *q) for q in g], k == 'pol'))
        cfg['_base'] = d
        locacao_pdf.gerar(os.path.join(saida, 'locacao.pdf'), pl, pts, enc, refs_info, perim or None, cfg, avisos)
        try:
            rt = cfg.get('responsavel') or {}
            kml.salvar(os.path.join(saida, 'locacao'),
                       kml.locacao(pts, _epsg_loc(r, cfg), perim or None, pl,
                                   titulo='Geoprancha – locação ' + str(kc.get('proprietario') or ''),
                                   rodape=f"RT: {rt.get('nome', '')} – {rt.get('registro', '')}"))
        except Exception as e:                               # noqa: BLE001
            rel['avisos'].append(f'KML/KMZ não gerado: {e}')
        _previa(os.path.join(saida, 'locacao.pdf'), os.path.join(d, 'previa.jpg'))
        json.dump(rel, open(os.path.join(saida, 'prancha_conferencias.json'), 'w'), ensure_ascii=False, indent=1)
        return rel, enc
    try:
        rel, enc = await run_in_threadpool(_fazer)
    except Exception as e:                                   # noqa: BLE001
        raise HTTPException(500, f'Falha no encaixe: {e}')
    if enc is None:
        json.dump(rel, open(os.path.join(d, 'saida', 'prancha_conferencias.json'), 'w'), ensure_ascii=False, indent=1)
    threading.Thread(target=_guardar_job, args=(job,), daemon=True).start()
    bloqueada = bool(rel['erros'])
    return {'job': job, 'ok': not bloqueada, 'bloqueada': bloqueada, 'previa': f'/api/previa/{job}.jpg' if enc else None,
            'erros': rel['erros'], 'avisos': rel['avisos'], 'pendencias': rel['pendencias'], 'conferencias': rel['conferencias'],
            'rms_mm': round(enc['rms'] * 1000, 2) if enc else None, 'max_mm': round(enc['max'] * 1000, 2) if enc else None,
            'residuos': [dict(ref=x['ref'], residuo_mm=round(x['residuo'] * 1000, 1)) for x in enc['detalhe']] if enc else []}


@app.post('/api/locacao/pontos/{job}')
def locacao_pontos(job: str, request: Request, confirmo: str = Form(''), formato: str = Form('csv_pnezd'), termo: str = Form('')):
    """arquivo para estação total / RTK – só depois do pagamento e da conferência do encaixe (PDF/DXF)"""
    d = _job_dir(job)
    q = os.path.join(d, 'saida', 'locacao_pontos.json')
    if not os.path.exists(q):
        raise HTTPException(404, 'Gere o encaixe primeiro.')
    if json.load(open(os.path.join(d, 'saida', 'prancha_conferencias.json')))['erros']:
        raise HTTPException(409, 'O encaixe tem erros bloqueantes.')
    if not _autorizado(request, d):
        raise HTTPException(402, 'Pagamento pendente.')
    if confirmo != 'sim' or termo != TERMO_LOCACAO_VERSAO:
        raise HTTPException(400, 'Leia e aceite o termo de responsabilidade técnica: confirme que conferiu o encaixe no PDF/DXF.')
    if formato not in locacao.FORMATOS:
        raise HTTPException(400, 'Formato inválido.')
    pts = json.load(open(q))['pontos']
    saida = os.path.join(d, 'saida')
    for e in LOC_EXTS:
        if os.path.exists(os.path.join(saida, f'pontos_locacao.{e}')):
            os.remove(os.path.join(saida, f'pontos_locacao.{e}'))
    try:
        extensao, conteudo = locacao.arquivo_pontos(pts, formato, os.path.join(saida, 'locacao.dxf'))
    except ValueError as e:
        raise HTTPException(400, str(e))
    open(os.path.join(saida, f'pontos_locacao.{extensao}'), 'w', encoding='utf-8', newline='').write(conteudo)
    cfg_job = json.load(open(os.path.join(d, 'config.json'))) if os.path.exists(os.path.join(d, 'config.json')) else {}
    aceite = {'termo_versao': TERMO_LOCACAO_VERSAO, 'termo': TERMO_LOCACAO, 'responsavel': cfg_job.get('responsavel'),
              'ip': (request.headers.get('x-forwarded-for') or (request.client.host if request.client else '')).split(',')[0].strip(),
              'navegador': request.headers.get('user-agent', '')[:200]}
    json.dump({'formato': formato, 'ext': extensao, 'em': datetime.datetime.now().isoformat(timespec='seconds'), 'pontos': len(pts), 'aceite': aceite},
              open(os.path.join(saida, 'locacao_conferida.json'), 'w'))
    threading.Thread(target=_guardar_job, args=(job,), daemon=True).start()
    return {'ok': True, 'ext': extensao, 'pontos': len(pts), 'formato': locacao.FORMATOS[formato][0]}


# ------------------------------------------------------------------ georreferenciamento rural – planilha do SIGEF
TERMO_SIGEF_VERSAO = 'sigef-2026-12-06'
TERMO_SIGEF = ('Declaro, como credenciado no INCRA e responsável técnico, que os vértices, coordenadas, precisões, métodos de '
               'posicionamento, tipos de limite e confrontantes da planilha vêm do meu levantamento e pós-processamento, que '
               'conferi a planilha gerada e que assumo a responsabilidade técnica pelo georreferenciamento (ART/TRT). '
               'O Geoprancha é ferramenta de apoio ao preenchimento e não substitui a análise do profissional nem a '
               'validação do SIGEF.')
EXT_SIGEF = {'.csv', '.txt'}


@app.get('/api/sigef/modelo.csv')
def sigef_modelo():
    from fastapi.responses import Response
    return Response(sigef.MODELO_CSV.encode('utf-8-sig'), media_type='text/csv',
                    headers={'Content-Disposition': 'attachment; filename="modelo_vertices_sigef.csv"'})


@app.post('/api/sigef/gerar')
async def sigef_gerar(vertices: UploadFile = File(...), config: str = Form(...)):
    try:
        cfg = json.loads(config)
    except Exception:                                        # noqa: BLE001
        raise HTTPException(400, 'Configuração inválida.')
    if not _rt_ok(cfg):
        raise HTTPException(400, 'Informe nome, título e registro do responsável técnico (credenciado).')
    _limpar_antigos()
    job = uuid.uuid4().hex
    pasta = os.path.join(JOBS, job)
    os.makedirs(os.path.join(pasta, 'saida'))
    open(os.path.join(pasta, 'tipo.txt'), 'w').write('sigef')
    arq = await _salvar(vertices, pasta, 'vertices', EXT_SIGEF)

    def _fazer():
        bruto = open(arq, 'rb').read()
        try:
            texto = bruto.decode('utf-8-sig')
        except UnicodeDecodeError:
            texto = bruto.decode('latin-1')
        vs, avisos = sigef.ler_csv(texto)
        if any(v.get('lat') is None for v in vs):
            cfg['epsg'] = _epsg_loc({}, cfg)
        json.dump(cfg, open(os.path.join(pasta, 'config.json'), 'w'), ensure_ascii=False, indent=1)
        rel = sigef.gerar(vs, cfg, os.path.join(pasta, 'saida', 'sigef.ods'))
        rel['avisos'] = avisos + rel['avisos']
        rel.setdefault('pendencias', [])
        return rel
    try:
        rel = await run_in_threadpool(_fazer)
    except ValueError as e:
        shutil.rmtree(pasta, ignore_errors=True)
        raise HTTPException(422, f'Não foi possível ler os vértices: {e}')
    except Exception as e:                                   # noqa: BLE001
        shutil.rmtree(pasta, ignore_errors=True)
        raise HTTPException(500, f'Falha ao gerar a planilha: {e}')
    saida = os.path.join(pasta, 'saida')
    json.dump({k: rel.get(k, []) for k in ('erros', 'avisos', 'pendencias', 'conferencias')},
              open(os.path.join(saida, 'prancha_conferencias.json'), 'w'), ensure_ascii=False, indent=1)
    json.dump(rel, open(os.path.join(saida, 'sigef_relatorio.json'), 'w'), ensure_ascii=False, indent=1)
    threading.Thread(target=_guardar_job, args=(job,), daemon=True).start()
    bloqueada = bool(rel['erros'])
    return {'job': job, 'ok': not bloqueada, 'bloqueada': bloqueada, 'erros': rel['erros'], 'avisos': rel['avisos'],
            'pendencias': rel['pendencias'], 'conferencias': rel['conferencias'],
            'area_sgl': rel.get('area_sgl'), 'perimetro_sgl': rel.get('perimetro_sgl'),
            'vertices': rel.get('vertices', [])}


@app.post('/api/sigef/aceite/{job}')
def sigef_aceite(job: str, request: Request, confirmo: str = Form(''), termo: str = Form('')):
    d = _job_dir(job)
    if _tipo_job(d) != 'sigef':
        raise HTTPException(400, 'Trabalho não é de georreferenciamento.')
    if json.load(open(os.path.join(d, 'saida', 'prancha_conferencias.json')))['erros']:
        raise HTTPException(409, 'A planilha tem erros bloqueantes.')
    if confirmo != 'sim' or termo != TERMO_SIGEF_VERSAO:
        raise HTTPException(400, 'Leia e aceite o termo de responsabilidade técnica.')
    cfg_job = json.load(open(os.path.join(d, 'config.json')))
    aceite = {'termo_versao': TERMO_SIGEF_VERSAO, 'termo': TERMO_SIGEF, 'responsavel': cfg_job.get('responsavel'),
              'credenciado': cfg_job.get('credenciado'), 'em': datetime.datetime.now().isoformat(timespec='seconds'),
              'ip': (request.headers.get('x-forwarded-for') or (request.client.host if request.client else '')).split(',')[0].strip(),
              'navegador': request.headers.get('user-agent', '')[:200]}
    json.dump(aceite, open(os.path.join(d, 'saida', 'sigef_aceite.json'), 'w'), ensure_ascii=False)
    threading.Thread(target=_guardar_job, args=(job,), daemon=True).start()
    return {'ok': True}


# ------------------------------------------------------------------ imóvel rural – planta e memorial pelas regras do INCRA
@app.post('/api/rural/gerar')
async def rural_gerar(vertices: UploadFile = File(...), config: str = Form(...), situacao: UploadFile | None = File(None)):
    """planta + memorial de imóvel rural (MTGIR 2ª ed.); planilha ODS do SIGEF só quando for para certificação"""
    try:
        cfg = json.loads(config)
        assert isinstance(cfg, dict)
    except Exception:                                        # noqa: BLE001
        raise HTTPException(400, 'Configuração inválida.')
    if not _rt_ok(cfg):
        raise HTTPException(400, RT_MSG)
    _limpar_antigos()
    job = uuid.uuid4().hex
    pasta = os.path.join(JOBS, job)
    os.makedirs(os.path.join(pasta, 'saida'))
    open(os.path.join(pasta, 'tipo.txt'), 'w').write('rural')
    arq = await _salvar(vertices, pasta, 'vertices', EXT_SIGEF)
    cfg.pop('situacao_img', None)
    if situacao is not None and situacao.filename:
        cfg['situacao_img'] = os.path.basename(await _salvar(situacao, pasta, 'situacao', EXT_IMG))
    cert = bool(cfg.get('certificacao'))

    def _fazer():
        bruto = open(arq, 'rb').read()
        try:
            texto = bruto.decode('utf-8-sig')
        except UnicodeDecodeError:
            texto = bruto.decode('latin-1')
        vs, avisos = sigef.ler_csv(texto, certificacao=cert)
        cfg['epsg'] = _epsg_loc({}, cfg) if cfg.get('fuso') else None
        if not cfg['epsg']:                                  # fuso pela longitude média (só desenho/UTM da tabela)
            lons = [v['lon'] for v in vs if v.get('lon') is not None]
            if len(lons) != len(vs):
                raise ValueError('informe o fuso UTM (coordenadas E/N no arquivo)')
            fz = int((sum(lons) / len(lons) + 180) // 6) + 1
            sul = sum(v['lat'] for v in vs) < 0
            cfg['epsg'] = (31960 if sul else 31954) + fz
            cfg['fuso'] = f"{fz} {'S' if sul else 'N'}"
        cfg['vertices'] = vs
        _logo_rt(cfg, pasta)
        json.dump({k: v for k, v in cfg.items()}, open(os.path.join(pasta, 'config.json'), 'w'), ensure_ascii=False, indent=1)
        pr = PranchaRural(cfg, pasta)
        pdf, dxf, rel = pr.gerar(os.path.join(pasta, 'saida'), 'prancha')
        rel['avisos'] = avisos + rel['avisos']
        _previa(pdf, os.path.join(pasta, 'previa.jpg'))
        _salvar_dados_memorial(pr, os.path.join(pasta, 'saida', 'dados_memorial.json'))
        try:
            rt = cfg.get('responsavel') or {}
            kml.salvar(os.path.join(pasta, 'saida', 'prancha'),
                       kml.prancha(pr.per, pr.epsg, [], titulo='Geoprancha – ' + str((cfg.get('carimbo') or {}).get('endereco') or 'imóvel rural'),
                                   rodape=f"RT: {rt.get('nome', '')} – {rt.get('registro', '')}"))
        except Exception as e:                               # noqa: BLE001
            rel['avisos'].append(f'KML/KMZ não gerado: {e}')
        if cert:                                             # mesma lista de vértices → planilha do SIGEF
            rs = sigef.gerar(vs, cfg, os.path.join(pasta, 'saida', 'sigef.ods'))
            rel['erros'] += [f'SIGEF: {e}' for e in rs['erros'] if e not in rel['erros']]
            rel['pendencias'] += rs.get('pendencias', [])
            if not rs['erros']:
                rel['conferencias'].append('Planilha ODS do SIGEF gerada com os mesmos vértices da planta.')
        json.dump(rel, open(os.path.join(pasta, 'saida', 'prancha_conferencias.json'), 'w'), ensure_ascii=False, indent=1)
        return pr, rel
    try:
        pr, rel = await run_in_threadpool(_fazer)
    except ValueError as e:
        shutil.rmtree(pasta, ignore_errors=True)
        raise HTTPException(422, f'Não foi possível gerar: {e}')
    except Exception as e:                                   # noqa: BLE001
        shutil.rmtree(pasta, ignore_errors=True)
        raise HTTPException(500, f'Falha ao gerar a planta rural: {e}')
    threading.Thread(target=_guardar_job, args=(job,), daemon=True).start()
    bloqueada = bool(rel['erros'])
    return {'job': job, 'ok': not bloqueada, 'bloqueada': bloqueada, 'previa': f'/api/previa/{job}.jpg',
            'area_m2': round(pr.per['area'], 4), 'perimetro_m': round(pr.per['perimetro'], 4), 'escala': pr.esc, 'folha': pr.folha_nome,
            'sigef': cert and os.path.exists(os.path.join(pasta, 'saida', 'sigef.ods')),
            'erros': rel['erros'], 'avisos': rel['avisos'], 'pendencias': rel['pendencias'], 'conferencias': rel['conferencias']}


# ------------------------------------------------------------------ memorial (só depois de o profissional conferir a prancha)
@app.post('/api/memorial/{job}')
async def gerar_memorial(job: str, request: Request, confirmo: str = Form(''), finalidade: str = Form('')):
    d = _job_dir(job)
    if confirmo != 'sim':
        raise HTTPException(400, 'Confirme que conferiu a prancha antes de gerar o memorial.')
    cfg_job = json.load(open(os.path.join(d, 'config.json'))) if os.path.exists(os.path.join(d, 'config.json')) else {}
    json.dump({'termo': TERMO_PRANCHA, 'em': datetime.datetime.now().isoformat(timespec='seconds'), 'responsavel': cfg_job.get('responsavel'),
               'ip': (request.headers.get('x-forwarded-for') or (request.client.host if request.client else '')).split(',')[0].strip(),
               'navegador': request.headers.get('user-agent', '')[:200]},
              open(os.path.join(d, 'saida', 'prancha_aceite.json'), 'w'), ensure_ascii=False)
    rel = json.load(open(os.path.join(d, 'saida', 'prancha_conferencias.json')))
    if rel['erros']:
        raise HTTPException(409, 'A prancha tem erros bloqueantes. Corrija antes do memorial.')
    fin = finalidade.strip()[:120]
    if len(fin) < 3:
        raise HTTPException(400, 'Informe a finalidade do memorial (ex.: Para projeto arquitetônico).')
    pr = _carregar_dados_memorial(os.path.join(d, 'saida', 'dados_memorial.json'))
    pr.cfg['finalidade_memorial'] = fin
    saida = os.path.join(d, 'saida')

    pecas = json.load(open(os.path.join(saida, 'pecas.json'))) if os.path.exists(os.path.join(saida, 'pecas.json')) else {}

    def _fazer():
        if pr.cfg.get('finalidade') in SEM_MEMORIAL:        # mapa de declividade / volumetria: peça sem memorial descritivo
            return dict(ok=True, erros=[], resumo=['Conferência da prancha registrada (esta peça não tem memorial descritivo).'],
                        pendencias=False, finalidade=fin, sem_memorial=True,
                        confirmado_em=datetime.datetime.now(datetime.timezone.utc).isoformat())
        if pecas.get('modo') == 'desmembramento':          # um memorial por lote, cada um conferido com a sua planta
            from pypdf import PdfWriter
            ok_t, erros_t, resumo_t, pend_t = True, [], [], False
            w = PdfWriter()
            for lt in pecas['lotes']:
                prl = _carregar_dados_memorial(os.path.join(saida, f"dados_memorial_{lt['arquivo']}.json"))
                prl.cfg['finalidade_memorial'] = fin
                mp, md, pend = memorial.gerar(prl, saida, nome=f"memorial_{lt['arquivo']}")
                ok, erros, resumo = conferencia.conferir(prl, os.path.join(saida, lt['arquivo'] + '.pdf'), mp, md)
                ok_t &= ok
                pend_t |= pend
                erros_t += [f"{lt['nome']}: {e}" for e in erros]
                resumo_t += [f"{lt['nome']} – {r}" for r in resumo]
                w.append(mp)
            w.write(os.path.join(saida, 'memorial.pdf'))
            import zipfile
            with zipfile.ZipFile(os.path.join(saida, 'memorial.docx'), 'w') as zf:   # Word: um arquivo por lote (entregue em ZIP)
                for lt in pecas['lotes']:
                    zf.write(os.path.join(saida, f"memorial_{lt['arquivo']}.docx"), f"Memorial_{lt['nome'].replace(' ', '_')}.docx")
            return dict(ok=ok_t, erros=erros_t, resumo=resumo_t, pendencias=pend_t, finalidade=fin,
                        confirmado_em=datetime.datetime.now(datetime.timezone.utc).isoformat())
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


def _tipo_job(d):
    p = os.path.join(d, 'tipo.txt')
    return open(p).read().strip() if os.path.exists(p) else 'planta'


def _memorial_ok(d):
    if _tipo_job(d) in ('locacao', 'kml'):
        return True
    if _tipo_job(d) == 'sigef':
        return os.path.exists(os.path.join(d, 'saida', 'sigef_aceite.json'))
    p = os.path.join(d, 'saida', 'memorial_conferencia.json')
    if not os.path.exists(p):
        return False
    r = json.load(open(p))
    return r.get('ok') is True and not r.get('pendencias')


# ------------------------------------------------------------------ matrícula georreferenciada → KML (grátis)
EXT_MAT = {'.pdf', '.png', '.jpg', '.jpeg', '.webp', '.heic'}
MAT_MAX_ARQ = 6                                  # páginas (fotos/PDFs) por matrícula
_IA_USO = defaultdict(list)                               # ip → horários de leituras por IA (limite diário)
IA_LIMITE_DIA = int(os.environ.get('MATRICULA_IA_LIMITE', '10'))


def _resumo_areas(d):
    out = []
    for i, a in enumerate(d.get('areas') or [{'vertices': d['vertices'], 'area_escrita_m2': d.get('area_escrita_m2')}]):
        dd = dict(d, vertices=[dict(v) for v in a['vertices']], area_escrita_m2=a.get('area_escrita_m2'))
        vs, rel = mat.processar(dd)
        out.append({'vertices': [{k: v.get(k) for k in ('nome', 'N', 'E', 'lat', 'lon') if v.get(k) is not None} for v in a['vertices']],
                    'area_escrita_m2': a.get('area_escrita_m2'), 'rel': {k: rel.get(k) for k in ('erros', 'avisos', 'conferencias', 'area_m2', 'perimetro_m')}})
    return out


@app.post('/api/matricula/ler')
async def matricula_ler(request: Request, arquivo: list[UploadFile] = File(...)):
    """uma ou mais fotos/PDFs da mesma matrícula (páginas em ordem: o perímetro que continua na página seguinte é lido junto)"""
    if len(arquivo) > MAT_MAX_ARQ:
        raise HTTPException(400, f'Envie no máximo {MAT_MAX_ARQ} fotos ou PDFs por matrícula.')
    pasta = tempfile.mkdtemp(prefix='mat_')
    try:
        cams = [await _salvar(a, pasta, f'matricula_{i + 1:02d}', EXT_MAT) for i, a in enumerate(arquivo)]
        d = None
        if all(c.lower().endswith('.pdf') for c in cams):
            txt = '\n'.join(subprocess.run(['pdftotext', '-enc', 'UTF-8', c, '-'], capture_output=True, text=True, timeout=60).stdout for c in cams)
            d = mat.ler_texto(txt)
            if len(d['vertices']) < 3:                    # planta topográfica: tabela de coordenadas
                lay = '\n'.join(subprocess.run(['pdftotext', '-layout', '-enc', 'UTF-8', c, '-'], capture_output=True, text=True,
                                               timeout=60).stdout for c in cams)
                vt = mat.ler_tabela(lay)
                if len(vt) >= 3:
                    d['vertices'] = vt
                    d['areas'] = [{'vertices': vt, 'area_escrita_m2': d.get('area_escrita_m2')}]
                    d['fonte'] = 'tabela de coordenadas da planta (PDF)'
            if len(d['vertices']) < 3:
                d = None                                  # PDF escaneado (imagem): vai para a leitura por IA
        if d is None:
            ip = (request.headers.get('x-forwarded-for') or (request.client.host if request.client else '?')).split(',')[0].strip()
            agora = time.time()
            _IA_USO[ip] = [t for t in _IA_USO[ip] if agora - t < 86400]
            if len(_IA_USO[ip]) >= IA_LIMITE_DIA:
                raise HTTPException(429, f'Limite de {IA_LIMITE_DIA} leituras de foto/PDF escaneado por dia atingido. Tente amanhã ou envie o PDF com texto.')
            blocos, avisos = chat.blocos_anexos([(os.path.basename(c), c) for c in cams], leitor.ler)
            if not blocos:
                raise HTTPException(422, '; '.join(avisos) or 'Não foi possível ler o arquivo.')
            if len(cams) > 1:
                blocos = [{'type': 'text', 'text': f'Os {len(cams)} anexos são páginas seguidas da MESMA matrícula, nesta ordem. '
                                                    'A descrição do perímetro pode começar numa página e continuar na seguinte: '
                                                    'leia tudo como um único texto e não repita vértices.'}] + blocos
            try:
                d = await run_in_threadpool(mat.ler_com_ia, blocos)
                _IA_USO[ip].append(agora)
                d['areas'] = [{'vertices': d['vertices'], 'area_escrita_m2': d.get('area_escrita_m2')}]
            except mat.SemChaveIA:                         # sem chave da IA: leitura por OCR (Tesseract)
                try:
                    d = await run_in_threadpool(mat.ler_com_ocr, cams)
                except RuntimeError as e:
                    raise HTTPException(503, str(e))
                if len(d['vertices']) < 3:
                    raise HTTPException(422, 'Não consegui ler as coordenadas na imagem. Tire a foto de frente, com boa luz, só da página '
                                             'com a descrição do perímetro (sem cortar as bordas), ou envie o PDF original.')
            except RuntimeError as e:
                raise HTTPException(503, str(e))
            except Exception as e:                        # noqa: BLE001
                raise HTTPException(422, f'Não consegui extrair os vértices: {e}')
        if not d['vertices']:
            raise HTTPException(422, 'Não encontrei coordenadas de vértices no documento. A matrícula precisa ser georreferenciada '
                                     '(com coordenadas N/E ou latitude/longitude na descrição do perímetro).')
        return {'fonte': d.get('fonte'), 'datum': d.get('datum'), 'fuso': d.get('fuso'), 'mc': d.get('mc'),
                'observacoes': d.get('observacoes'), 'areas': await run_in_threadpool(_resumo_areas, d)}
    finally:
        shutil.rmtree(pasta, ignore_errors=True)


@app.post('/api/matricula/conferir')
async def matricula_conferir(dados: str = Form(...)):
    """refaz as conferências depois que o profissional corrige algum número na tabela"""
    try:
        d = json.loads(dados)
        for a in d['areas']:
            a['vertices'] = [{k: (float(v[k]) if k != 'nome' else str(v[k])[:30]) for k in ('nome', 'N', 'E', 'lat', 'lon')
                              if v.get(k) not in (None, '')} for v in a['vertices']]
    except Exception:                                        # noqa: BLE001
        raise HTTPException(400, 'Dados inválidos (confira se todos os números estão preenchidos).')
    d['vertices'] = d['areas'][0]['vertices'] if d['areas'] else []
    return {'areas': await run_in_threadpool(_resumo_areas, d)}


@app.post('/api/matricula/kml')
async def matricula_kml(dados: str = Form(...), confirmo: str = Form('')):
    """cria o trabalho do KML/KMZ: croqui (prévia) grátis; o download dos arquivos sai após o Pix (KML_PRECO)"""
    if confirmo != 'sim':
        raise HTTPException(400, 'Confira a tabela de vértices e marque a confirmação antes de continuar.')
    try:
        d = json.loads(dados)
        areas = d['areas']
        assert areas and all(len(a['vertices']) >= 3 for a in areas)
    except Exception:                                        # noqa: BLE001
        raise HTTPException(400, 'Dados inválidos: cada área precisa de pelo menos 3 vértices.')
    titulo = (str(d.get('titulo') or '').strip() or 'Matrícula')[:80]
    pms, pts, descs, aneis = [], [], [], []
    for i, a in enumerate(areas):
        vs = []
        for v in a['vertices']:
            try:
                if v.get('N') not in (None, '') and v.get('E') not in (None, ''):
                    vs.append({'nome': str(v.get('nome') or f'V{len(vs) + 1}')[:30], 'N': float(v['N']), 'E': float(v['E'])})
                else:
                    vs.append({'nome': str(v.get('nome') or f'V{len(vs) + 1}')[:30], 'lat': float(v['lat']), 'lon': float(v['lon'])})
            except (TypeError, ValueError, KeyError):
                raise HTTPException(400, f'Vértice com coordenada inválida: {v.get("nome")}.')
        vs, rel = mat.processar({'vertices': vs, 'datum': d.get('datum'), 'fuso': d.get('fuso'), 'mc': d.get('mc'),
                                 'area_escrita_m2': a.get('area_escrita_m2')})
        if rel['erros']:
            raise HTTPException(422, ' '.join(rel['erros']))
        nome = titulo if len(areas) == 1 else f'{titulo} – área {i + 1}'
        desc = '<br>'.join(rel['conferencias'])
        ll = [(v.get('lon84', v['lon']), v.get('lat84', v['lat'])) for v in vs]
        pms.append(kml._pm(nome, 'perimetro', kml._anel(ll), desc))
        pts += [kml._pm(v['nome'], 'vertice', kml._ponto(*c)) for v, c in zip(vs, ll)]
        descs.append(desc)
        aneis.append((nome if len(areas) == 1 else f'Área {i + 1}', [(c[1], c[0]) for c in ll]))
    texto = kml._doc(titulo, 'Perímetro lido da matrícula/memorial e conferido pelo profissional – Geoprancha.<br>'
                     'Visualização apenas; não substitui levantamento nem peça técnica.<br>' + '<br>'.join(descs),
                     [kml._pasta('Perímetro', pms, aberta=True), kml._pasta('Vértices', pts)])
    _limpar_antigos()
    job = uuid.uuid4().hex
    pasta = os.path.join(JOBS, job)
    os.makedirs(os.path.join(pasta, 'saida'))
    open(os.path.join(pasta, 'tipo.txt'), 'w').write('kml')
    kml.salvar(os.path.join(pasta, 'saida', 'prancha'), texto)
    todos = [v for _, a in aneis for v in a]
    clat, clon = sum(v[0] for v in todos) / len(todos), sum(v[1] for v in todos) / len(todos)
    cam = os.path.join(pasta, 'saida', 'croqui.jpg')
    _, usou, _ = await run_in_threadpool(croq.croqui, clat, clon, cam, 60, (), 'satelite', 1600, 1000, titulo[:60], aneis)
    from PIL import Image as PI
    with PI.open(cam) as im:                                  # prévia (com marca) = o próprio croqui
        im.convert('RGB').save(os.path.join(pasta, 'previa.jpg'), quality=85)
    nome_arq = re.sub(r'[^\w\-]+', '_', titulo)[:40].strip('_') or 'Matricula'
    rel = {'erros': [], 'avisos': [], 'pendencias': [], 'conferencias': descs, 'nome_arquivo': nome_arq}
    json.dump(rel, open(os.path.join(pasta, 'saida', 'prancha_conferencias.json'), 'w'), ensure_ascii=False)
    _guardar_job(job)
    return {'job': job, 'previa': f'/api/previa/{job}.jpg', 'imagem_fundo': usou, 'preco': ext.preco_kml(),
            'pix_ativo': ext.asaas_ativo()}


# ------------------------------------------------------------------ avaliação de imóveis (laudo NBR 14653, PTAM, laudo pericial)
_WEB_USO = defaultdict(list)
WEB_LIMITE_DIA = int(os.environ.get('AVALIACAO_WEB_LIMITE', '5'))


def _cfg_aval(config):
    try:
        cfg = json.loads(config)
        assert isinstance(cfg, dict)
    except Exception:                                        # noqa: BLE001
        raise HTTPException(400, 'Configuração inválida.')
    if cfg.get('publico') not in ('engenheiro', 'corretor', 'perito'):
        raise HTTPException(400, 'Escolha o tipo de documento (laudo, PTAM ou laudo pericial).')
    return cfg


def _resumo_aval(r):
    if not r:
        return None
    ch = ('metodo', 'valor_central', 'valor_final', 'campo_min', 'campo_max', 'grau_fundamentacao', 'grau_precisao', 'amplitude',
          'pontos', 'itens', 'ativos', 'excluidos', 'r2', 'r2a', 'F', 'p_F', 'transf_y', 'transf_x', 'outliers', 'n', 'k',
          'media', 'ic_inf_total', 'ic_sup_total', 'unit_central')
    return {k: r.get(k) for k in ch if k in r}


@app.post('/api/avaliacao/calcular')
async def avaliacao_calcular(config: str = Form(...)):
    cfg = _cfg_aval(config)
    r, rel = await run_in_threadpool(aval.calcular, cfg)
    return {'ok': not rel['erros'], 'resultado': _resumo_aval(r), **rel}


async def _salvar_midia(arqs, pasta, prefixo, limite_n, limite_mb, aceitos):
    out = []
    for i, a in enumerate((arqs or [])[:limite_n]):
        ext_ = os.path.splitext(a.filename or '')[1].lower()
        if ext_ not in aceitos:
            raise HTTPException(400, f'{a.filename}: formato não aceito ({", ".join(sorted(aceitos))}).')
        dados = await a.read()
        if len(dados) > limite_mb * 1048576:
            raise HTTPException(413, f'{a.filename}: acima de {limite_mb} MB.')
        cam = os.path.join(pasta, f'{prefixo}_{i + 1:02d}{ext_}')
        open(cam, 'wb').write(dados)
        if ext_ != '.pdf':                                  # foto: corrige a rotação do celular e reduz
            try:
                from PIL import Image as PI, ImageOps
                with PI.open(cam) as im:
                    im = ImageOps.exif_transpose(im).convert('RGB')
                    im.thumbnail((1800, 1800))
                    cam2 = os.path.splitext(cam)[0] + '.jpg'
                    im.save(cam2, quality=85)
                if cam2 != cam:
                    os.remove(cam)
                cam = cam2
            except Exception:                               # noqa: BLE001
                raise HTTPException(400, f'{a.filename}: imagem inválida.')
        out.append(cam)
    return out


@app.post('/api/avaliacao/gerar')
async def avaliacao_gerar(config: str = Form(...), fotos: list[UploadFile] | None = File(None),
                          anexos: list[UploadFile] | None = File(None)):
    cfg = _cfg_aval(config)
    if not _rt_ok(cfg):
        raise HTTPException(400, RT_MSG)
    _limpar_antigos()
    job = uuid.uuid4().hex
    pasta = os.path.join(JOBS, job)
    os.makedirs(os.path.join(pasta, 'saida'))
    os.makedirs(os.path.join(pasta, 'midia'))
    open(os.path.join(pasta, 'tipo.txt'), 'w').write('avaliacao')
    _logo_rt(cfg, pasta)
    rtc = cfg.get('responsavel') or {}
    if rtc.get('logo_arquivo'):
        cfg['_logo_rt'] = os.path.join(pasta, rtc['logo_arquivo'])
    try:
        fs = await _salvar_midia(fotos, os.path.join(pasta, 'midia'), 'foto', 24, 15, {'.jpg', '.jpeg', '.png', '.webp', '.heic'})
        ax = await _salvar_midia(anexos, os.path.join(pasta, 'midia'), 'anexo', 6, 25, {'.pdf', '.jpg', '.jpeg', '.png'})
    except HTTPException:
        shutil.rmtree(pasta, ignore_errors=True)
        raise
    legs = cfg.get('fotos_legendas') or []
    cfg['_fotos'] = [(c, str(legs[i]) if i < len(legs) and legs[i] else '') for i, c in enumerate(fs)]
    tits = cfg.get('anexos_titulos') or []
    cfg['_anexos'] = [(c, str(tits[i]) if i < len(tits) and tits[i] else f'Documento {i + 1}') for i, c in enumerate(ax)]

    def _fazer():
        r, rel = aval.calcular(cfg)
        if r is None:
            return None, rel
        try:
            cfg['_croquis'] = croq.croquis_laudo(cfg, os.path.join(pasta, 'midia'))
        except Exception as e:                              # noqa: BLE001
            rel['avisos'].append(f'Croqui de localização não gerado: {e}')
        if not (cfg.get('imovel') or {}).get('lat'):
            rel['pendencias'].append('Marque o ponto do imóvel (GPS ou mapa) para sair o croqui de localização.')
        json.dump({k: v for k, v in cfg.items() if not k.startswith('_')}, open(os.path.join(pasta, 'config.json'), 'w'), ensure_ascii=False, indent=1)
        pdf, docx, pend = laudo_avaliacao.gerar(cfg, r, rel, os.path.join(pasta, 'saida'))
        if pend:
            rel['pendencias'].append('Há campos [A PREENCHER] no documento (em vermelho na prévia).')
        _previa(pdf, os.path.join(pasta, 'previa.jpg'))
        json.dump(rel, open(os.path.join(pasta, 'saida', 'prancha_conferencias.json'), 'w'), ensure_ascii=False, indent=1)
        return r, rel
    try:
        r, rel = await run_in_threadpool(_fazer)
    except Exception as e:                                   # noqa: BLE001
        shutil.rmtree(pasta, ignore_errors=True)
        raise HTTPException(500, f'Falha ao gerar o documento: {e}')
    if r is None:
        shutil.rmtree(pasta, ignore_errors=True)
        return {'ok': False, 'bloqueada': True, 'job': None, **rel}
    threading.Thread(target=_guardar_job, args=(job,), daemon=True).start()
    return {'job': job, 'ok': not rel['erros'], 'bloqueada': bool(rel['erros']), 'previa': f'/api/previa/{job}.jpg',
            'resultado': _resumo_aval(r), **rel}


@app.post('/api/avaliacao/sugerir')
async def avaliacao_sugerir(request: Request, descricao: str = Form(...)):
    descricao = descricao.strip()[:600]
    if len(descricao) < 15:
        raise HTTPException(400, 'Descreva o imóvel: tipo, município, bairro e área.')
    ip = (request.headers.get('x-forwarded-for') or (request.client.host if request.client else '?')).split(',')[0].strip()
    agora = time.time()
    _WEB_USO[ip] = [t for t in _WEB_USO[ip] if agora - t < 86400]
    if len(_WEB_USO[ip]) >= WEB_LIMITE_DIA:
        raise HTTPException(429, f'Limite de {WEB_LIMITE_DIA} pesquisas na internet por dia atingido.')
    try:
        d = await run_in_threadpool(avaliacao_web.sugerir, descricao)
    except RuntimeError as e:
        raise HTTPException(503, str(e))
    except Exception as e:                                   # noqa: BLE001
        raise HTTPException(502, f'Falha na pesquisa: {e}')
    _WEB_USO[ip].append(agora)
    return d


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
    return {'preco': ext.preco(), 'preco_kml': ext.preco_kml(), 'pix_ativo': ext.asaas_ativo()}


@app.post('/api/pagar/{job}')
async def pagar(job: str, nome: str = Form(...), cpf_cnpj: str = Form(...), email: str = Form('')):
    d = _job_dir(job)
    if not ext.asaas_ativo():
        raise HTTPException(503, 'Pagamento por Pix ainda não configurado.')
    rel = json.load(open(os.path.join(d, 'saida', 'prancha_conferencias.json')))
    if rel['erros']:
        raise HTTPException(409, 'A prancha tem erros bloqueantes. Corrija antes de pagar.')
    if not _memorial_ok(d):
        raise HTTPException(409, 'Confira a tabela de vértices e aceite o termo antes do pagamento.' if _tipo_job(d) == 'sigef'
                            else 'Gere e confira o memorial descritivo antes do pagamento.')
    if any('[A PREENCHER]' in p for p in rel.get('pendencias', [])):
        raise HTTPException(409, 'A prancha ainda tem campos [A PREENCHER]. Preencha todos os dados antes de pagar.')
    doc = ''.join(ch for ch in cpf_cnpj if ch.isdigit())
    if len(doc) not in (11, 14) or len(nome.strip()) < 3:
        raise HTTPException(400, 'Informe nome e CPF (11 dígitos) ou CNPJ (14 dígitos) válidos.')
    if os.path.exists(os.path.join(d, 'PAGO')):
        return {'pago': True}
    vence = (datetime.date.today() + datetime.timedelta(days=1)).isoformat()
    valor, descr = (ext.preco_kml(), 'Geoprancha – KML/KMZ do perímetro (Google Earth)') if _tipo_job(d) == 'kml' else (None, None)
    try:
        cob = await run_in_threadpool(ext.criar_cobranca_pix, job, nome.strip(), doc, email.strip(), vence, valor, descr)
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
    if ev.get('event') in ('PAYMENT_RECEIVED', 'PAYMENT_CONFIRMED'):
        m = RE_RECARGA.match(job)
        if RE_JOB.match(job):
            _marcar_pago(job, 'webhook')
        elif m and pag.get('id'):
            _aplicar_recarga(m.group(1), pag['id'])
    return {'ok': True}


# páginas públicas ("/" = apresentação, "/app" = tela, robots.txt, sitemap.xml); antes da tela estática
from servidor import site_publico               # noqa: E402
site_publico.instalar(app)

# tela (mesmo endereço do servidor): https://altogeo-motor.onrender.com/app
_WEB = os.path.join(RAIZ, 'web')
if os.path.isdir(_WEB):
    app.mount('/', StaticFiles(directory=_WEB, html=True), name='web')
