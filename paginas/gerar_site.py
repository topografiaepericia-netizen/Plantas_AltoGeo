"""Gera as páginas públicas do Geoprancha (apresentação e SEO).

Rodar:  python paginas/gerar_site.py
Saída:  paginas/publico/*.html, robots.txt, sitemap.xml
A página inicial vem pronta de paginas/fonte/inicio.html (landing de conversão);
o script só acrescenta nela os dados estruturados (JSON-LD) antes do </head>.
As páginas são HTML estático (rápidas, sem JavaScript) servidas pelo servidor/app.py.
"""
import html
import json
import os

DOMINIO = 'https://geoprancha.com.br'
AQUI = os.path.dirname(os.path.abspath(__file__))
SAIDA = os.path.join(AQUI, 'publico')
DATA = '2026-12-14'
APP = '/app'                                       # entra pela tela 'Quem é você?'
INICIO = os.path.join(AQUI, 'fonte', 'inicio.html')

# ------------------------------------------------------------------ páginas
# slug '' = página inicial. Cada página tem uma busca principal (titulo/h1) e buscas próximas no texto.
PAGINAS = [
    {
        'slug': '',
        'menu': 'Início',
        'titulo': 'Software de topografia online: planta e memorial | Geoprancha',
        'descricao': 'Envie o levantamento (DXF, TXT, CSV, KML) e receba a planta topográfica e o memorial descritivo prontos. Prévia grátis, sem mensalidade.',
        'h1': 'Software de topografia online para fazer planta topográfica e memorial descritivo',
        'chamada': 'Você envia o arquivo do levantamento. O Geoprancha desenha a prancha, escreve o memorial descritivo '
                   'e confere tudo antes de liberar. Roda no navegador, sem instalar nada.',
        'secoes': [
            ('Como funciona', [
                'lista_num',
                ['<b>Envie o levantamento.</b> Arquivo de campo em DXF, TXT, CSV, KML ou KMZ, direto da estação total ou do GNSS.',
                 '<b>Escolha a finalidade.</b> Planialtimétrico, planimétrico cadastral, desmembramento, unificação, retificação, '
                 'usucapião, imóvel rural (INCRA), locação de obra, declividade, volumetria ou laudo de avaliação.',
                 '<b>Veja a prévia e baixe.</b> A prévia sai grátis, com marca d\'água. Se gostar, paga por Pix e baixa a '
                 'planta em PDF e DXF e o memorial em PDF e Word.'],
            ]),
            ('O que você não paga', [
                'lista',
                ['Sem licença de software.', 'Sem mensalidade nem anuidade.', 'Sem instalar programa: abre em qualquer computador com navegador.',
                 'Sem pagar pela prévia: você só paga na hora de baixar, se gostou.'],
            ]),
            ('Preço', [
                'p',
                '<b>R$ 67,00 por peça técnica</b>: uma planta topográfica e o memorial descritivo dela. '
                'A planta vem em PDF e DXF (para abrir no AutoCAD, Civil 3D, QGIS ou outro CAD) e o memorial em PDF e Word, para editar se precisar.',
            ]),
            ('Conferência em três etapas', [
                'p',
                'Antes de liberar a entrega, o Geoprancha confere a geometria, os números da planta contra o memorial e o layout da prancha. '
                'Se encontrar erro, a entrega fica bloqueada e o app mostra o que precisa ser corrigido.',
            ]),
            ('Para quem é', [
                'p',
                'Para agrimensores, técnicos em agrimensura, engenheiros e topógrafos que assinam o trabalho. '
                'O Geoprancha faz o desenho e o texto; a responsabilidade técnica (ART ou TRT) continua sendo do profissional. '
                'Corretores de imóveis também usam a área do corretor para ver o perímetro da matrícula no Google Earth.',
            ]),
            ('Quem criou', [
                'p',
                'O Geoprancha foi criado por 19 profissionais: 12 topógrafos e engenheiros agrimensores, 2 arquitetos, '
                '2 engenheiros civis e 3 engenheiros de software.',
            ]),
        ],
        'faq': [
            ('O Geoprancha substitui o CAD?', 'Ele faz a prancha e o memorial a partir do levantamento. O DXF que você baixa abre no seu CAD, se quiser ajustar algo.'),
            ('Preciso instalar alguma coisa?', 'Não. O Geoprancha roda no navegador, no computador ou no notebook.'),
            ('Quando eu pago?', 'Só na hora de baixar os arquivos finais. A prévia com marca d\'água é grátis.'),
            ('Quais tamanhos de folha?', 'A3, A2, A1 e A0, ou automático pelo tamanho do imóvel. A4 ainda não está disponível.'),
        ],
    },
    {
        'slug': 'planta-topografica',
        'menu': 'Planta topográfica',
        'titulo': 'Programa para fazer planta topográfica online | Geoprancha',
        'descricao': 'Planta planialtimétrica ou planimétrica a partir do arquivo de campo, com curvas de nível, tabela de coordenadas e carimbo. PDF e DXF, A3 a A0.',
        'h1': 'Programa para fazer planta topográfica online',
        'chamada': 'Do arquivo de campo à prancha pronta: curvas de nível, cotas, tabela de coordenadas, planta de situação e carimbo, '
                   'em PDF e DXF.',
        'secoes': [
            ('Plantas que o Geoprancha faz', [
                'lista',
                ['<b>Levantamento planialtimétrico:</b> curvas de nível, cotas e via, com perfil do terreno e vistas 3D na segunda folha quando cabe.',
                 '<b>Planimétrico cadastral:</b> perímetro, via, confrontantes e tabela de coordenadas.',
                 '<b>Mapa de declividade:</b> classes legais ou da EMBRAPA.',
                 '<b>Volumetria:</b> cálculo de corte e aterro.'],
            ]),
            ('Arquivos que entram', [
                'p',
                'DXF, TXT, CSV, KML e KMZ. Serve o arquivo exportado da estação total, do receptor GNSS/RTK ou do seu programa de cálculo.',
            ]),
            ('Arquivos que saem', [
                'p',
                'Prancha em PDF e DXF, também em KML e KMZ para abrir no Google Earth, e o memorial descritivo em PDF e Word. '
                'Folha A3, A2, A1 ou A0, ou automática pelo tamanho do imóvel.',
            ]),
            ('Seu carimbo, sua marca', [
                'p',
                'Você cadastra seus dados de responsável técnico e a sua logomarca, e eles saem no carimbo da prancha.',
            ]),
        ],
        'faq': [
            ('Dá para fazer mapa topográfico com curvas de nível?', 'Sim. No planialtimétrico o Geoprancha gera o modelo do terreno e desenha as curvas de nível e as cotas.'),
            ('Posso editar a planta depois?', 'Sim. O DXF abre em qualquer CAD.'),
            ('Quanto custa?', 'R$ 67,00 por planta com o memorial descritivo. A prévia é grátis.'),
        ],
    },
    {
        'slug': 'memorial-descritivo',
        'menu': 'Memorial descritivo',
        'titulo': 'Gerador de memorial descritivo online | Geoprancha',
        'descricao': 'Crie o memorial descritivo do imóvel junto com a planta: vértices, azimutes, distâncias, confrontantes e área. Em PDF e Word, conferido com a planta.',
        'h1': 'Gerador de memorial descritivo de imóvel',
        'chamada': 'O memorial descritivo sai junto com a planta, com os mesmos números: vértices, azimutes, distâncias, '
                   'confrontantes, área e perímetro.',
        'secoes': [
            ('Por que fazer memorial e planta juntos', [
                'p',
                'Quando o memorial é digitado à parte, é fácil uma distância ou um confrontante ficar diferente da planta, e o cartório devolve. '
                'No Geoprancha o memorial é escrito a partir do mesmo cálculo da planta, e a conferência compara os dois antes de liberar.',
            ]),
            ('O que o memorial traz', [
                'lista',
                ['Descrição do perímetro vértice a vértice, com azimutes e distâncias.',
                 'Confrontantes de cada trecho.', 'Área e perímetro.', 'Finalidade: levantamento, desmembramento, unificação, retificação ou usucapião.',
                 'Arquivo em PDF para assinar e em Word para ajustar o texto se o cartório pedir.'],
            ]),
            ('Memorial para cada finalidade', [
                'p',
                'Veja também o memorial de <a href="/desmembramento-e-unificacao">desmembramento e unificação</a>, '
                'de <a href="/usucapiao-e-retificacao">usucapião e retificação de área</a> e o de '
                '<a href="/georreferenciamento-rural">georreferenciamento de imóvel rural</a>.',
            ]),
        ],
        'faq': [
            ('O memorial sai em Word?', 'Sim, em Word (.docx) e em PDF.'),
            ('Posso gerar só o memorial, sem a planta?', 'O Geoprancha faz os dois juntos, porque um confere o outro. O preço de R$ 67,00 já inclui planta e memorial.'),
            ('Quem assina o memorial?', 'O profissional habilitado responsável pelo levantamento.'),
        ],
    },
    {
        'slug': 'desmembramento-e-unificacao',
        'menu': 'Desmembramento',
        'titulo': 'Planta e memorial de desmembramento e unificação | Geoprancha',
        'descricao': 'Planta geral e memorial de cada lote no desmembramento, ou do imóvel único na unificação de matrículas. Em PDF, DXF e Word.',
        'h1': 'Planta e memorial descritivo de desmembramento e unificação',
        'chamada': 'Informe os lotes propostos ou as matrículas a unificar, e o Geoprancha monta a planta geral, as partes e os memoriais.',
        'secoes': [
            ('Desmembramento', [
                'p',
                'Você diz quais vértices formam cada lote. O Geoprancha desenha a planta geral com os lotes e calcula área e perímetro de cada um, '
                'com o memorial descritivo de cada lote.',
            ]),
            ('Unificação de matrículas', [
                'p',
                'Você informa as matrículas e a área de registro de cada uma. O Geoprancha mostra o imóvel único resultante e compara com as áreas de registro.',
            ]),
            ('Entrega', [
                'p',
                'Planta em PDF e DXF e memorial em PDF e Word. R$ 67,00 por peça técnica (planta + memorial), pago só na hora de baixar.',
            ]),
        ],
        'faq': [
            ('Cada lote sai com memorial próprio?', 'Sim, no desmembramento cada lote proposto recebe a descrição do seu perímetro.'),
        ],
    },
    {
        'slug': 'usucapiao-e-retificacao',
        'menu': 'Usucapião e retificação',
        'titulo': 'Planta e memorial para usucapião e retificação | Geoprancha',
        'descricao': 'Planta e memorial para usucapião e para retificação de área (título x levantado), com campos de assinatura dos confrontantes.',
        'h1': 'Planta e memorial para usucapião e retificação de área',
        'chamada': 'As duas finalidades que mais exigem cuidado com os confrontantes, com o quadro de anuências pronto na prancha.',
        'secoes': [
            ('Usucapião', [
                'p',
                'A planta identifica o requerente e os confinantes, e o memorial descreve o perímetro ocupado.',
            ]),
            ('Retificação de área', [
                'p',
                'A prancha mostra a área do título e a área levantada, e traz os campos de assinatura para a anuência dos confrontantes.',
            ]),
            ('Entrega', [
                'p',
                'Planta em PDF e DXF e memorial em PDF e Word, por R$ 67,00 a peça técnica.',
            ]),
        ],
        'faq': [
            ('A planta já sai com espaço para assinatura dos confrontantes?', 'Sim, nessas duas finalidades o quadro de assinaturas já vem marcado.'),
        ],
    },
    {
        'slug': 'georreferenciamento-rural',
        'menu': 'Imóvel rural (INCRA)',
        'titulo': 'Georreferenciamento rural: planta, memorial e SIGEF | Geoprancha',
        'descricao': 'Planta, memorial descritivo e planilha ODS no modelo do SIGEF para o georreferenciamento de imóvel rural, pelo manual técnico do INCRA.',
        'h1': 'Georreferenciamento de imóvel rural: planta, memorial e planilha do SIGEF',
        'chamada': 'Planta, memorial descritivo e a planilha ODS no modelo do SIGEF, seguindo o Manual Técnico de Georreferenciamento do INCRA (2ª edição).',
        'secoes': [
            ('O que sai', [
                'lista',
                ['Planta do imóvel rural.', 'Memorial descritivo.', 'Planilha ODS no modelo do SIGEF, para revisar e enviar.'],
            ]),
            ('Importante', [
                'p',
                'O Geoprancha prepara as peças técnicas. A certificação no SIGEF é feita pelo profissional credenciado no INCRA, '
                'que confere e envia os dados.',
            ]),
        ],
        'faq': [
            ('O Geoprancha envia ao SIGEF?', 'Não. Ele gera a planilha ODS no modelo do SIGEF; o envio é feito pelo profissional credenciado.'),
        ],
    },
    {
        'slug': 'locacao-de-obra',
        'menu': 'Locação de obra',
        'titulo': 'Locação de obra com encaixe do projeto no terreno | Geoprancha',
        'descricao': 'Encaixe o projeto no levantamento e gere os pontos de locação de obra (estacas, pilares, eixos) com coordenadas para a estação total.',
        'h1': 'Locação de obra: encaixe do projeto no terreno',
        'chamada': 'Encaixe o projeto do arquiteto ou do calculista no levantamento e gere os pontos de locação com coordenadas.',
        'secoes': [
            ('Como funciona', [
                'p',
                'Você envia o projeto e os pontos de referência do terreno. O Geoprancha faz o encaixe, mostra o resíduo de cada ponto em milímetros '
                'e gera o arquivo de pontos no formato da sua estação total ou do seu RTK.',
            ]),
        ],
        'faq': [
            ('Mostra o erro do encaixe?', 'Sim, o resíduo de cada ponto de referência aparece em milímetros antes de você gerar os arquivos.'),
        ],
    },
    {
        'slug': 'laudo-de-avaliacao',
        'menu': 'Laudo de avaliação',
        'titulo': 'Laudo de avaliação de imóvel NBR 14653 e PTAM | Geoprancha',
        'descricao': 'Preencha o checklist de vistoria no campo e gere o laudo de avaliação (NBR 14653), laudo pericial ou PTAM de imóvel urbano ou rural, em PDF e Word.',
        'h1': 'Laudo de avaliação de imóvel (NBR 14653) e PTAM',
        'chamada': 'Preencha o checklist de vistoria no campo, pelo celular, e o Geoprancha monta o laudo em PDF e Word.',
        'secoes': [
            ('Em três passos', [
                'lista_num',
                ['<b>Abra no campo.</b> O checklist vai passo a passo e guarda o rascunho no próprio aparelho, com as fotos.',
                 '<b>Preencha o checklist.</b> Acesso, ocupação, estado de conservação, fotos e, no rural, culturas e benfeitorias.',
                 '<b>Gere o laudo.</b> O documento sai em PDF e Word, com a tabela da vistoria.'],
            ]),
            ('Tipos de documento', [
                'p',
                'Laudo de avaliação pela NBR 14653, laudo pericial e PTAM (Parecer Técnico de Avaliação Mercadológica), para imóvel urbano ou rural.',
            ]),
        ],
        'faq': [
            ('Funciona sem internet?', 'O rascunho e as fotos ficam guardados no aparelho. Para gerar o laudo é preciso internet.'),
        ],
    },
]


# ------------------------------------------------------------------ HTML
CSS = """@font-face{font-family:Manrope;font-weight:400;font-display:swap;src:url(/assets/fonts/manrope-400.woff2) format('woff2')}
@font-face{font-family:Manrope;font-weight:800;font-display:swap;src:url(/assets/fonts/manrope-800.woff2) format('woff2')}
:root{--verde:#0B4D3B;--vv:#13845f;--fogo:#E8720C;--tinta:#12201b;--mut:#53635d;--zona:#eef5f1;--lin:#d6e2dc}
*{box-sizing:border-box}
body{margin:0;font:17px/1.6 Manrope,system-ui,Arial,sans-serif;color:var(--tinta);background:#fff}
a{color:var(--vv)}
.in{max-width:980px;margin:0 auto;padding:0 18px}
nav{background:var(--verde);color:#fff}
nav .in{display:flex;align-items:center;gap:16px;flex-wrap:wrap;min-height:60px}
.logo{display:flex;align-items:center;gap:8px;color:#fff;text-decoration:none;font-size:22px}
.logo img{width:30px;height:30px}.logo b{font-weight:800}
nav .lk{display:flex;flex-wrap:wrap;gap:14px;margin-left:auto;font-size:14px}
nav .lk a{color:#d3e9df;text-decoration:none}nav .lk a[aria-current]{color:#fff;font-weight:800}
.btn{display:inline-block;background:var(--fogo);color:#1b0d00;font-weight:800;text-decoration:none;border-radius:10px;padding:12px 22px}
header.topo{background:var(--verde);color:#fff;padding:34px 0 46px}
h1{font-size:clamp(30px,4.6vw,46px);line-height:1.1;margin:0 0 14px}
header.topo p{font-size:19px;color:#d3e9df;max-width:62ch}
h2{font-size:26px;line-height:1.2;margin:34px 0 10px;color:var(--verde)}
main{padding:10px 0 40px}
main p,main li{max-width:70ch}
.faq details{border-bottom:1px solid var(--lin);padding:12px 0}.faq summary{font-weight:800;cursor:pointer}
.cta{background:var(--zona);border-radius:16px;padding:22px;margin-top:34px}
.migalha{font-size:14px;color:var(--mut);margin-top:16px}.migalha a{color:var(--mut)}
footer{background:#06150f;color:#9fb8ad;font-size:14px;padding:26px 0}
footer a{color:#cfe3da}footer ul{list-style:none;padding:0;display:flex;flex-wrap:wrap;gap:8px 18px}"""


def e(t):
    return html.escape(t, quote=True)


def url(p):
    return DOMINIO + ('/' + p['slug'] if p['slug'] else '/')


def corpo_secao(tipo, conteudo):
    if tipo == 'p':
        return f'<p>{conteudo}</p>'
    tag = 'ol' if tipo == 'lista_num' else 'ul'
    return f'<{tag}>' + ''.join(f'<li>{i}</li>' for i in conteudo) + f'</{tag}>'


def jsonld(p):
    blocos = []
    if not p['slug']:
        blocos.append({
            '@context': 'https://schema.org', '@type': 'SoftwareApplication', 'name': 'Geoprancha',
            'url': DOMINIO + '/', 'applicationCategory': 'BusinessApplication', 'applicationSubCategory': 'Topografia e agrimensura',
            'operatingSystem': 'Web (navegador)', 'inLanguage': 'pt-BR',
            'description': p['descricao'],
            'offers': {'@type': 'Offer', 'price': '67.00', 'priceCurrency': 'BRL',
                       'description': 'Por peça técnica: planta topográfica + memorial descritivo. Prévia grátis.'},
        })
        blocos.append({'@context': 'https://schema.org', '@type': 'WebSite', 'name': 'Geoprancha', 'url': DOMINIO + '/', 'inLanguage': 'pt-BR'})
    else:
        blocos.append({'@context': 'https://schema.org', '@type': 'BreadcrumbList', 'itemListElement': [
            {'@type': 'ListItem', 'position': 1, 'name': 'Geoprancha', 'item': DOMINIO + '/'},
            {'@type': 'ListItem', 'position': 2, 'name': p['menu'], 'item': url(p)}]})
    if p.get('faq') and p['slug']:  # na inicial a landing tem perguntas próprias; FAQPage precisa bater com o texto visível
        blocos.append({'@context': 'https://schema.org', '@type': 'FAQPage', 'mainEntity': [
            {'@type': 'Question', 'name': q, 'acceptedAnswer': {'@type': 'Answer', 'text': r}} for q, r in p['faq']]})
    return ''.join('<script type="application/ld+json">' + json.dumps(b, ensure_ascii=False).replace('</', '<\\/') + '</script>' for b in blocos)


def pagina(p):
    menu = ''.join(f'<a href="/{q["slug"]}"' + (' aria-current="page"' if q is p else '') + f'>{e(q["menu"])}</a>' for q in PAGINAS[1:])
    rodape = ''.join(f'<li><a href="/{q["slug"]}">{e(q["menu"])}</a></li>' for q in PAGINAS)
    secoes = ''.join(f'<h2>{e(t)}</h2>{corpo_secao(*c)}' for t, c in p['secoes'])
    faq = ''
    if p.get('faq'):
        faq = '<h2>Perguntas frequentes</h2><div class="faq">' + ''.join(
            f'<details><summary>{e(q)}</summary><p>{e(r)}</p></details>' for q, r in p['faq']) + '</div>'
    migalha = '' if not p['slug'] else f'<div class="migalha"><a href="/">Geoprancha</a> › {e(p["menu"])}</div>'
    return f"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(p['titulo'])}</title>
<meta name="description" content="{e(p['descricao'])}">
<link rel="canonical" href="{url(p)}">
<meta name="robots" content="index, follow">
<meta property="og:type" content="website">
<meta property="og:locale" content="pt_BR">
<meta property="og:site_name" content="Geoprancha">
<meta property="og:title" content="{e(p['titulo'])}">
<meta property="og:description" content="{e(p['descricao'])}">
<meta property="og:url" content="{url(p)}">
<link rel="icon" href="/assets/geoprancha_icone.svg" type="image/svg+xml">
<meta name="theme-color" content="#0B4D3B">
<link rel="preload" href="/assets/fonts/manrope-800.woff2" as="font" type="font/woff2" crossorigin>
<style>{CSS}</style>
{jsonld(p)}
</head>
<body>
<nav><div class="in">
<a class="logo" href="/"><img src="/assets/geoprancha_simbolo.svg" alt="" width="30" height="30"><span>geo<b>prancha</b></span></a>
<div class="lk">{menu}</div>
<a class="btn" href="{APP}">Abrir o Geoprancha</a>
</div></nav>
<header class="topo"><div class="in">
<h1>{e(p['h1'])}</h1>
<p>{e(p['chamada'])}</p>
<a class="btn" href="{APP}">Gerar prévia grátis</a>
</div></header>
<main><div class="in">
{migalha}
{secoes}
{faq}
<div class="cta"><b>Teste com o seu levantamento.</b> A prévia é grátis e você só paga se gostar. <a href="{APP}">Abrir o Geoprancha</a></div>
</div></main>
<footer><div class="in">
<ul>{rodape}<li><a href="/app?perfil=corretor">Área do corretor</a></li></ul>
<p>Geoprancha · plantas topográficas e memoriais descritivos no navegador. A responsabilidade técnica é do profissional que assina.</p>
<p>Suporte: <a href="mailto:suporte@geoprancha.com.br">suporte@geoprancha.com.br</a> · <a href="/app?suporte=1">Fale com o suporte</a></p>
</div></footer>
</body>
</html>
"""


def pagina_inicial(p):
    """Landing de conversão (paginas/fonte/inicio.html) com o JSON-LD da inicial."""
    with open(INICIO, encoding='utf-8') as f:
        doc = f.read()
    if 'application/ld+json' not in doc:
        assert doc.count('</head>') == 1, 'inicio.html precisa ter um único </head>'
        doc = doc.replace('</head>', jsonld(p) + '\n</head>')
    return doc


def main():
    os.makedirs(SAIDA, exist_ok=True)
    for p in PAGINAS:
        nome = (p['slug'] or 'index') + '.html'
        with open(os.path.join(SAIDA, nome), 'w', encoding='utf-8') as f:
            f.write(pagina_inicial(p) if not p['slug'] else pagina(p))
    with open(os.path.join(SAIDA, 'robots.txt'), 'w', encoding='utf-8') as f:
        f.write(f'User-agent: *\nDisallow: /api/\n\nSitemap: {DOMINIO}/sitemap.xml\n')
    itens = ''.join(f'<url><loc>{url(p)}</loc><lastmod>{DATA}</lastmod></url>' for p in PAGINAS)
    with open(os.path.join(SAIDA, 'sitemap.xml'), 'w', encoding='utf-8') as f:
        f.write('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
                + itens + '</urlset>\n')
    print(f'{len(PAGINAS)} páginas em {SAIDA}')


if __name__ == '__main__':
    main()
