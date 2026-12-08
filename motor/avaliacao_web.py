"""Sugestão de dados de mercado pela internet (Claude + ferramenta de busca na web).

O sistema só SUGERE: cada anúncio vem com link, preço e área como estão na página. O profissional abre, confere e aprova
um a um; só os aprovados entram na amostra (natureza "oferta", com fator de oferta a definir).
"""
import json
import os
import re
import urllib.error
import urllib.request

PROMPT = """Você é assistente de pesquisa de mercado imobiliário no Brasil. Procure na internet ANÚNCIOS ATUAIS de venda
de imóveis semelhantes ao descrito e responda SOMENTE um JSON, sem texto fora dele:
{"anuncios": [{"url": "...", "titulo": "...", "endereco": "bairro/rua como no anúncio", "area_m2": número,
  "valor": número, "anunciante": "...", "data": "data do anúncio se aparecer, senão null", "caracteristicas": "texto curto"}],
 "observacoes": "..."}
Regras: só anúncios com preço e área escritos na página (não estime nem calcule nada); copie os números como estão;
use ponto decimal no JSON; não repita o mesmo imóvel anunciado por imobiliárias diferentes; no máximo 15 anúncios;
prefira o mesmo bairro e, se faltar, bairros vizinhos do mesmo município (diga isso em observacoes)."""


def sugerir(descricao):
    if not os.environ.get('ANTHROPIC_API_KEY'):
        raise RuntimeError('Sugestão da internet indisponível: a chave da IA ainda não foi configurada no servidor.')
    corpo = {'model': os.environ.get('ANTHROPIC_MODEL', 'claude-sonnet-5-5'), 'max_tokens': 4000, 'system': PROMPT,
             'tools': [{'type': 'web_search_20250305', 'name': 'web_search', 'max_uses': 6}],
             'messages': [{'role': 'user', 'content': 'Imóvel a avaliar: ' + descricao}]}
    req = urllib.request.Request('https://api.anthropic.com/v1/messages', data=json.dumps(corpo).encode(), method='POST', headers={
        'x-api-key': os.environ['ANTHROPIC_API_KEY'].strip(), 'anthropic-version': '2023-06-01', 'content-type': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=240) as r:
            resp = json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise RuntimeError(f'IA indisponível ({e.code}): {e.read()[:300].decode("utf-8", "ignore")}')
    txt = ''.join(b.get('text', '') for b in resp.get('content', []) if b.get('type') == 'text')
    m = re.search(r'\{.*\}', txt, re.S)
    if not m:
        raise RuntimeError('A busca não devolveu anúncios.')
    d = json.loads(m.group(0))
    # links que a busca realmente visitou: anúncio com URL fora dessa lista é descartado (evita link inventado)
    vistos = set()
    for b in resp.get('content', []):
        if b.get('type') == 'web_search_tool_result' and isinstance(b.get('content'), list):
            vistos |= {c.get('url') for c in b['content'] if isinstance(c, dict)}
    out, descartados = [], 0
    for a in d.get('anuncios', [])[:15]:
        try:
            v, ar = float(a.get('valor')), float(a.get('area_m2'))
        except (TypeError, ValueError):
            descartados += 1
            continue
        if not a.get('url') or (vistos and a['url'] not in vistos) or v <= 0 or ar <= 0:
            descartados += 1
            continue
        out.append({'url': a['url'], 'titulo': str(a.get('titulo') or '')[:160], 'endereco': str(a.get('endereco') or '')[:160],
                    'area': ar, 'valor': v, 'anunciante': str(a.get('anunciante') or '')[:120], 'data': a.get('data'),
                    'caracteristicas': str(a.get('caracteristicas') or '')[:300]})
    return {'anuncios': out, 'observacoes': d.get('observacoes'), 'descartados': descartados}
