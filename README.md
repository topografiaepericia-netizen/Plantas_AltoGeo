# Gerador de Plantas ALTO GEO

- `motor/` – motor da prancha (cálculos, MDT, folha PDF+DXF, planialtimétrico).
- `leitor.py` – leitura de DXF, TXT/CSV, KML e KMZ. `situacao.py` – planta de situação pela imagem do Google Earth.
- `servidor/` – API (FastAPI) que roda no Render (`render.yaml`, `Dockerfile`).
- `web/` – tela publicada no Netlify.
- `teste/` – caso de teste (Florianópolis).

Teste local: `pip install -r requirements.txt && uvicorn servidor.app:app --reload`
