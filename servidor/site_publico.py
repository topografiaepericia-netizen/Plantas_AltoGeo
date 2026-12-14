"""Páginas públicas do Geoprancha (apresentação e Google).

O endereço "/" mostra a página de apresentação; o app passa para "/app".
As páginas são geradas por paginas/gerar_site.py em paginas/publico/.
Usa só Starlette, para valer com qualquer versão do FastAPI.
"""
import os

from starlette.responses import FileResponse, PlainTextResponse, RedirectResponse
from starlette.routing import Route

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PUBLICO = os.path.join(RAIZ, 'paginas', 'publico')
APP_HTML = os.path.join(RAIZ, 'web', 'index.html')

SLUGS = ('planta-topografica', 'memorial-descritivo', 'desmembramento-e-unificacao',
         'usucapiao-e-retificacao', 'georreferenciamento-rural', 'locacao-de-obra',
         'laudo-de-avaliacao')

CACHE_PAGINA = {'Cache-Control': 'public, max-age=3600'}


def _html(nome):
    caminho = os.path.join(PUBLICO, nome)

    async def ver(request):
        return FileResponse(caminho, media_type='text/html; charset=utf-8', headers=CACHE_PAGINA)
    return ver


async def inicio(request):
    # links antigos do app ("/?perfil=corretor") continuam abrindo o app
    if request.query_params:
        return RedirectResponse('/app?' + str(request.query_params), status_code=302)
    return FileResponse(os.path.join(PUBLICO, 'index.html'), media_type='text/html; charset=utf-8',
                        headers=CACHE_PAGINA)


async def app_tela(request):
    return FileResponse(APP_HTML, media_type='text/html; charset=utf-8', headers={'Cache-Control': 'no-cache'})


async def app_barra(request):
    q = str(request.query_params)
    return RedirectResponse('/app' + ('?' + q if q else ''), status_code=301)


async def index_html(request):
    return RedirectResponse('/', status_code=301)


def _texto(nome, tipo):
    caminho = os.path.join(PUBLICO, nome)

    async def ver(request):
        return FileResponse(caminho, media_type=tipo, headers=CACHE_PAGINA)
    return ver


def instalar(app):
    """Acrescenta as rotas. Chamar ANTES do app.mount('/', StaticFiles(...))."""
    if not os.path.isfile(os.path.join(PUBLICO, 'index.html')):
        return False
    m = ['GET', 'HEAD']
    rotas = [
        Route('/', inicio, methods=m),
        Route('/index.html', index_html, methods=m),
        Route('/app', app_tela, methods=m),
        Route('/app/', app_barra, methods=m),
        Route('/robots.txt', _texto('robots.txt', 'text/plain; charset=utf-8'), methods=m),
        Route('/sitemap.xml', _texto('sitemap.xml', 'application/xml'), methods=m),
    ] + [Route('/' + s, _html(s + '.html'), methods=m) for s in SLUGS]
    app.router.routes.extend(rotas)
    return True
