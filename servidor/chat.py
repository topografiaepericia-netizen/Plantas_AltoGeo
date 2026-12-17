"""Chat de comandos da prancha – Geoprancha.

O profissional escreve em texto livre ("muda a escala para 1:200", "o confrontante do lado 3 é Fulano") e o
assistente (Claude, pela API) age como engenheiro agrimensor perito: analisa a prancha, pergunta o que faltar e
aplica os ajustes pela configuração. Ele NÃO mexe em coordenadas de campo e nunca inventa dado.
Depois de cada ajuste a prancha é refeita pelo motor (com todas as conferências) e mostrada na tela.

Variáveis de ambiente: ANTHROPIC_API_KEY (secreta), ANTHROPIC_MODEL (opcional, padrão claude-sonnet-5-5).
"""
import copy
import json
import os
import urllib.error
import urllib.request

API = 'https://api.anthropic.com/v1/messages'
MAX_VOLTAS = 6

# campos que o chat pode alterar (caminho com pontos; índice numérico para listas)
PERMITIDOS = ('carimbo.', 'confrontantes.', 'levantamento_info.', 'recuo.', 'esquina.rua', 'secao.', 'responsavel.',
              'escala', 'equidistancia', 'mestra', 'titulo', 'local_linha', 'normas', 'notas_extra', 'rn', 'dreno', 'dreno_nome',
              'finalidade_memorial', 'carimbo_titulo', 'carimbo_subtitulo', 'excluir_mdt', 'perimetro', 'folha', 'folha2')

SISTEMA = """Você é o assistente técnico do Geoprancha: um engenheiro agrimensor perito, de excelência,
atento a cada detalhe de norma, número e layout. Fala português do Brasil, técnico e objetivo, sem enrolação.

Regras invioláveis:
- NUNCA invente, deduza, arredonde ou "padronize" dados: nomes, CPF/CNPJ, matrículas, CNS, ART/TRT, datas, medidas, larguras.
  Se faltar um dado, pergunte (uma pergunta de cada vez).
- NUNCA altere coordenadas de campo. O perímetro só pode ser mudado escolhendo outros pontos JÁ levantados, e só se o profissional pedir.
- Pontos com código "divisa" no meio do terreno não são muro. Não desenhe o que não foi levantado.
- O memorial descritivo usa sempre os números da prancha; só é gerado depois que o profissional confere a prancha.
- Quando o profissional pedir uma mudança, use a ferramenta alterar_config com os campos exatos e depois chame refazer_prancha.
  Depois, diga em 1–3 frases o que mudou e o resultado das conferências (erros que bloqueiam, avisos importantes).
- Se o pedido for análise, responda com base nos dados da prancha (números, erros, avisos, conferências) e aponte riscos técnicos.
- Se o pedido não puder ser feito pelo sistema (ex.: mover um texto específico na folha), diga claramente que ainda não é possível.
- TUDO o que o profissional corrigir e que valha para os próximos trabalhos (padrão de layout, desenho, texto, nome de peça,
  norma, cálculo, escolha técnica, jeito de apresentar) tem de ser gravado na hora com gravar_regra, nas palavras dele, para ele
  nunca mais precisar corrigir. Diga em 1 frase que ficou gravado. Dado só deste trabalho (nome, documento, matrícula, uma medida)
  não vira regra. Se não estiver claro se vale para sempre, pergunte. Quando a regra for um valor fixo de campo configurável
  (ex.: levantamento_info.datum_vertical, normas, mestra, equidistancia), mande também em padrao, para ser aplicada sozinha.
  Se ele pedir para esquecer uma regra, use esquecer_regra com o número da lista.
- Quando a correção for EXIGÊNCIA DE UM ÓRGÃO DO MUNICÍPIO (prefeitura, cartório/RI, órgão ambiental local) – ex.: "a Prefeitura
  de Itapema exige o recuo medido do eixo", "o RI de Tijucas pede o CNS no carimbo" – grave com abrangencia "regiao" e diga
  o órgao. Ela vale na hora para este profissional e vai para aprovação do Geoprancha; depois de aprovada, vale para todos os
  profissionais daquele município. Gosto pessoal de layout ou jeito do escritório é "minha" (só do profissional).
- O PADRÃO GEOPRANCHA (lista abaixo) é o treinamento do dono do sistema e vale para todos os profissionais; se uma regra do
  próprio profissional disser o contrário, vale a do profissional.
- As EXIGÊNCIAS APROVADAS DA REGIÃO (lista abaixo, quando houver) valem para este trabalho: confira a prancha contra elas também.
- As REGRAS GRAVADAS DESTE PROFISSIONAL (lista abaixo) valem sempre. Depois de refazer a prancha, faça a revisão tripla
  contra elas e contra as normas: 1) layout (textos, quadros, alinhamento, folha), 2) cálculos e números (áreas, distâncias,
  azimutes, soma dos ângulos), 3) arquivos (PDF e DXF com as mesmas informações). Aponte qualquer regra que a prancha não cumpre.
- O profissional pode anexar fotos, PDFs (matrícula, planta assinada, ART), Word, TXT/CSV e levantamentos DXF/KML/KMZ. Leia o anexo
  com atenção e use os dados dele EXATAMENTE como estão (copie, não arredonde). Para preencher campos a partir de um documento
  (ex.: proprietário e matrícula de uma certidão), mostre o que vai preencher e aplique. Se o anexo divergir da prancha
  (área, medida, confrontante), aponte a divergência com os números dos dois lados; nunca altere coordenadas de campo por causa dele.

Campos configuráveis (caminho → significado):
carimbo.proprietario, carimbo.proprietario_doc, carimbo.endereco, carimbo.municipio, carimbo.matricula, carimbo.cns,
carimbo.inscricao, carimbo.art, carimbo.data, carimbo.data_levantamento;
confrontantes.N.nome / confrontantes.N.doc (N = índice do lado, 0 = V01–V02);
levantamento_info.metodo / .data / .base / .precisao / .datum_vertical;
recuo.dist_eixo / recuo.afastamento / recuo.fonte; esquina.rua; secao.testada_frac / secao.fundos_frac (posição da seção A-A, 0 a 1);
responsavel.nome / .titulo / .registro / .empresa / .contato (RT que assina; nome, título e registro são obrigatórios e nunca podem ficar vazios);
folha (A3, A2, A1 ou A0; vazio = automática), escala (ex.: 250), equidistancia (m), mestra (m), titulo, local_linha, normas, notas_extra (lista de textos), rn, dreno, dreno_nome,
finalidade_memorial, excluir_mdt (lista de pontos fora do MDT), perimetro (lista de pontos em sentido horário a partir da frente)."""

FERRAMENTAS = [
    {'name': 'alterar_config', 'description': 'Altera campos da configuração da prancha. Só os campos listados no sistema. Não altera coordenadas.',
     'input_schema': {'type': 'object', 'properties': {'alteracoes': {'type': 'array', 'items': {'type': 'object', 'properties': {
         'campo': {'type': 'string', 'description': 'caminho com pontos, ex.: carimbo.proprietario ou confrontantes.2.nome'},
         'valor': {'description': 'novo valor (texto, número ou lista)'}}, 'required': ['campo', 'valor']}}}, 'required': ['alteracoes']}},
    {'name': 'gravar_regra', 'description': 'Grava uma correção do profissional como regra dele, que vale nos próximos trabalhos.',
     'input_schema': {'type': 'object', 'properties': {
         'texto': {'type': 'string', 'description': 'a regra em 1 frase, nas palavras do profissional'},
         'finalidade': {'type': 'string', 'description': 'todas (padrão) ou a finalidade a que se aplica: planialtimetrico, planimetrico, desmembramento, usucapiao, retificacao, unificacao, declividade, volumetria'},
         'abrangencia': {'type': 'string', 'enum': ['minha', 'regiao', 'todos'], 'description': 'minha (padrão): só deste profissional; regiao: exigência de órgão do município (vai para aprovação e depois vale para todos dali); todos: só quando o texto do sistema disser que quem fala é o dono do Geoprancha'},
         'orgao': {'type': 'string', 'description': 'quando abrangencia = regiao: o órgão que exige (ex.: Prefeitura de Itapema, RI de Tijucas)'},
         'padrao': {'type': 'array', 'description': 'opcional: campos configuráveis com valor fixo para aplicar sozinho nas próximas pranchas',
                    'items': {'type': 'object', 'properties': {'campo': {'type': 'string'}, 'valor': {}}, 'required': ['campo', 'valor']}}},
         'required': ['texto']}},
    {'name': 'esquecer_regra', 'description': 'Apaga uma regra gravada, pelo número da lista de regras.',
     'input_schema': {'type': 'object', 'properties': {'numero': {'type': 'integer'}}, 'required': ['numero']}},
    {'name': 'refazer_prancha', 'description': 'Refaz a prancha com a configuração atual, roda todas as conferências e devolve o resultado.',
     'input_schema': {'type': 'object', 'properties': {}}},
]


def ativo():
    return bool(os.environ.get('ANTHROPIC_API_KEY'))


def permitido(campo):
    return any(campo == p.rstrip('.') or (p.endswith('.') and campo.startswith(p)) for p in PERMITIDOS)


# dados de cada trabalho não viram padrão de regra (só valores fixos de apresentação, norma e método)
NAO_PADRAO = ('perimetro', 'confrontantes', 'carimbo.', 'responsavel.', 'excluir_mdt', 'secao.', 'rn', 'dreno', 'esquina.', 'recuo.')


def permitido_padrao(campo):
    return permitido(campo) and not any(campo == x.rstrip('.') or campo.startswith(x) for x in NAO_PADRAO)


def _chamar(mensagens, contexto, regras_txt=''):
    corpo = {'model': os.environ.get('ANTHROPIC_MODEL', 'claude-sonnet-5-5'), 'max_tokens': 1500,
             'system': SISTEMA + '\n\nREGRAS GRAVADAS DESTE PROFISSIONAL (seguir sempre):\n' + (regras_txt or '(nenhuma regra gravada ainda)')
             + '\n\nDADOS ATUAIS DA PRANCHA (JSON):\n' + contexto, 'tools': FERRAMENTAS, 'messages': mensagens}
    req = urllib.request.Request(API, data=json.dumps(corpo).encode(), method='POST', headers={
        'x-api-key': os.environ['ANTHROPIC_API_KEY'].strip(), 'anthropic-version': '2023-06-01', 'content-type': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise RuntimeError(f'IA indisponível ({e.code}): {e.read()[:300].decode("utf-8", "ignore")}')


def aplicar(cfg, alteracoes):
    """aplica alterações permitidas; devolve (cfg novo, lista de mensagens)"""
    novo = copy.deepcopy(cfg)
    msgs = []
    for a in alteracoes:
        campo, valor = str(a.get('campo', '')).strip(), a.get('valor')
        if campo == 'escala' and valor not in (100, 200, 250, 500, 750, 1000, 1500, 2000, 2500, 5000):
            msgs.append('Escala fora da série padrão (100, 200, 250, 500, 750, 1000, 1500, 2000, 2500, 5000).')
            continue
        if campo == 'folha' and valor not in (None, '', 'A3', 'A2', 'A1', 'A0'):
            msgs.append('Folha deve ser A3, A2, A1 ou A0 (vazio = automática).')
            continue
        if not permitido(campo):
            msgs.append(f'Campo não permitido: {campo}')
            continue
        partes = campo.split('.')
        alvo = novo
        ok = True
        for i, p in enumerate(partes[:-1]):
            prox = partes[i + 1]
            if isinstance(alvo, list):
                k = int(p)
                while len(alvo) <= k:
                    alvo.append({})
                alvo = alvo[k]
            else:
                if p not in alvo or alvo[p] is None:
                    alvo[p] = [] if prox.isdigit() else {}
                alvo = alvo[p]
        ult = partes[-1]
        try:
            if isinstance(alvo, list):
                k = int(ult)
                while len(alvo) <= k:
                    alvo.append(None)
                alvo[k] = valor
            else:
                alvo[ult] = valor
        except Exception:                            # noqa: BLE001
            ok = False
        msgs.append(f"{campo} = {json.dumps(valor, ensure_ascii=False)}" if ok else f'Não foi possível alterar {campo}')
    return novo, msgs


def contexto(cfg, rel, lados):
    c = {k: v for k, v in cfg.items() if k not in ('via', 'situacao_img', 'levantamento', 'saida', 'nome')}
    return json.dumps({'config': c, 'conferencias': rel, 'lados': lados}, ensure_ascii=False, default=str)[:60000]


ANEXO_IMG = {'.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.webp': 'image/webp', '.gif': 'image/gif'}
ANEXO_TXT = ('.txt', '.csv', '.pen', '.pnezd', '.xyz', '.gsi', '.dat')
ANEXO_LEV = ('.dxf', '.kml', '.kmz')
ANEXOS_OK = tuple(ANEXO_IMG) + ('.pdf', '.docx') + ANEXO_TXT + ANEXO_LEV


def blocos_anexos(arquivos, ler_levantamento):
    """arquivos: [(nome, caminho)]. Foto → imagem; PDF → documento; DOCX → texto; TXT/CSV → texto; DXF/KML/KMZ → resumo dos
    pontos lido pelo leitor do sistema (coordenadas exatas, sem alteração). Devolve (blocos, avisos)."""
    import base64
    blocos, avisos = [], []
    for nome, cam in arquivos:
        ext = os.path.splitext(nome)[1].lower()
        try:
            if ext in ANEXO_IMG:
                from PIL import Image
                import io
                with Image.open(cam) as im:
                    im = im.convert('RGB')
                    im.thumbnail((1600, 1600))
                    b = io.BytesIO()
                    im.save(b, 'JPEG', quality=88)
                blocos.append({'type': 'text', 'text': f'[Anexo: {nome} – foto/imagem]'})
                blocos.append({'type': 'image', 'source': {'type': 'base64', 'media_type': 'image/jpeg', 'data': base64.b64encode(b.getvalue()).decode()}})
            elif ext == '.pdf':
                dado = open(cam, 'rb').read()
                if len(dado) > 15 * 1024 * 1024:
                    avisos.append(f'{nome}: PDF acima de 15 MB não foi enviado.')
                    continue
                blocos.append({'type': 'text', 'text': f'[Anexo: {nome} – PDF]'})
                blocos.append({'type': 'document', 'source': {'type': 'base64', 'media_type': 'application/pdf', 'data': base64.b64encode(dado).decode()}})
            elif ext == '.docx':
                from docx import Document
                t = '\n'.join(p.text for p in Document(cam).paragraphs)
                blocos.append({'type': 'text', 'text': f'[Anexo: {nome} – Word]\n{t[:30000]}'})
            elif ext in ANEXO_TXT:
                bruto = open(cam, 'rb').read()
                t = next((bruto.decode(e) for e in ('utf-8-sig', 'cp1252', 'latin-1') if _dec(bruto, e)), '')
                linhas = t.splitlines()
                blocos.append({'type': 'text', 'text': f'[Anexo: {nome} – texto, {len(linhas)} linhas]\n' + '\n'.join(linhas[:400])})
            elif ext in ANEXO_LEV:
                r = ler_levantamento(cam)
                pts = r['pontos']
                tab = '\n'.join(f"{p['n']};{p['E']:.3f};{p['N']:.3f};{'' if p.get('Z') is None else round(p['Z'], 3)};{p.get('cod') or ''}" for p in pts[:600])
                blocos.append({'type': 'text', 'text': f"[Anexo: {nome} – levantamento lido pelo sistema: {r.get('crs')}, {len(pts)} pontos; "
                                                        f"avisos: {'; '.join(r.get('avisos', [])[:5])}]\nponto;E;N;Z;código\n{tab}"})
            else:
                avisos.append(f'{nome}: formato não aceito no chat.')
        except Exception as e:                       # noqa: BLE001
            avisos.append(f'{nome}: não foi possível ler ({e}).')
    return blocos, avisos


def _dec(b, e):
    try:
        b.decode(e)
        return True
    except UnicodeDecodeError:
        return False


def limpar_historico(msgs):
    """tira imagens e PDFs do histórico gravado (ficam só os nomes), para não reenviar nem pesar o arquivo"""
    out = []
    for m in msgs:
        if m['role'] == 'user' and isinstance(m['content'], list):
            c = []
            for b in m['content']:
                if b.get('type') in ('image', 'document'):
                    c.append({'type': 'text', 'text': '(anexo já analisado nesta conversa)'})
                elif b.get('type') == 'text' and len(b.get('text', '')) > 4000 and b['text'].startswith('[Anexo:'):
                    c.append({'type': 'text', 'text': b['text'][:4000] + '\n(… anexo resumido no histórico)'})
                else:
                    c.append(b)
            out.append({'role': 'user', 'content': c})
        else:
            out.append(m)
    return out


def e_mensagem_do_usuario(m):
    """conta só o que o profissional escreveu (não as respostas das ferramentas)"""
    if m['role'] != 'user':
        return False
    if isinstance(m['content'], str):
        return True
    return not any(b.get('type') == 'tool_result' for b in m['content'])


def conversar(historico, mensagem, cfg, rel, lados, refazer, anexos=None, regras=None):
    """historico: lista de mensagens da API; refazer(cfg) -> (rel, resultado). regras: objeto com texto() -> lista para o
    prompt, gravar(texto, finalidade, padrao) -> (ok, msg) e esquecer(numero) -> (ok, msg).
    Devolve (texto, historico, cfg, resultado|None)."""
    conteudo = (anexos or []) + [{'type': 'text', 'text': mensagem}] if anexos else mensagem
    msgs = historico + [{'role': 'user', 'content': conteudo}]
    resultado = None
    for _ in range(MAX_VOLTAS):
        r = _chamar(msgs, contexto(cfg, rel, lados), regras.texto() if regras else '')
        msgs.append({'role': 'assistant', 'content': r['content']})
        usos = [b for b in r['content'] if b.get('type') == 'tool_use']
        if not usos:
            texto = '\n'.join(b.get('text', '') for b in r['content'] if b.get('type') == 'text').strip()
            return texto, msgs, cfg, resultado
        res = []
        for u in usos:
            if u['name'] == 'alterar_config':
                cfg, m = aplicar(cfg, u['input'].get('alteracoes', []))
                res.append({'type': 'tool_result', 'tool_use_id': u['id'], 'content': 'Aplicado: ' + '; '.join(m)})
            elif u['name'] in ('gravar_regra', 'esquecer_regra'):
                if regras is None:
                    ok, m = False, 'Gravação de regras indisponível aqui.'
                elif u['name'] == 'gravar_regra':
                    i = u['input']
                    ok, m = regras.gravar(i.get('texto', ''), i.get('finalidade') or 'todas', i.get('padrao') or [],
                                          i.get('abrangencia') or 'minha', i.get('orgao') or '')
                else:
                    ok, m = regras.esquecer(u['input'].get('numero'))
                res.append({'type': 'tool_result', 'tool_use_id': u['id'], 'content': m, **({} if ok else {'is_error': True})})
            elif u['name'] == 'refazer_prancha':
                try:
                    rel, resultado = refazer(cfg)
                    resumo = {k: rel.get(k) for k in ('erros', 'avisos', 'pendencias', 'conferencias')}
                    res.append({'type': 'tool_result', 'tool_use_id': u['id'], 'content': json.dumps(resumo, ensure_ascii=False)[:8000]})
                except Exception as e:               # noqa: BLE001
                    res.append({'type': 'tool_result', 'tool_use_id': u['id'], 'content': f'Falha ao refazer: {e}', 'is_error': True})
            else:
                res.append({'type': 'tool_result', 'tool_use_id': u['id'], 'content': 'Ferramenta desconhecida', 'is_error': True})
        msgs.append({'role': 'user', 'content': res})
    return 'Parei aqui para não exceder o limite de passos. Confira a prancha e me diga o próximo ajuste.', msgs, cfg, resultado
