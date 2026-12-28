# GeoAgro

Gera a **Ficha do Imóvel Rural** (PDF de 2 páginas + dados em JSON) a partir do código do CAR,
usando só bases públicas:

- CAR (SICAR): polígono, área, módulos fiscais, situação e vizinhos sobrepostos
- PRODES (INPE): desmatamento por ano, com destaque para depois de jul/2008
- Ibama: embargos Ibama/ICMBio, unidades de conservação, terras indígenas, assentamentos INCRA,
  florestas públicas, rios
- Sentinel-2: imagem recente e índice de vegetação (NDVI)
- Landsat: imagens de 2008 e de hoje, mesma época da seca
- MapBiomas (opcional): hectares por uso do solo em 2008 e no ano mais recente. Os mapas são baixados
  na plataforma do MapBiomas e colocados em `/mnt/project-files/geoagro/mapbiomas/`
  (ou na pasta da variável `GEOAGRO_MAPBIOMAS`), com nomes começando pelo ano (`2008_coverage_...tif`).

```bash
pip install -r requirements.txt
python -m geoagro SP-3541406-A8C1EAD4E3314CE4BEA1C5D60BE78F49 -o saida
python -m pytest -q tests   # testes sem internet
```

Também dá para gerar fichas pelo GitHub: aba *Actions* → *testes* → *Run workflow*, informando os códigos.

A ficha é documento de apoio. Não é laudo e não substitui profissional habilitado com ART.

## Página no navegador

```
python -m geoagro.web --porta 8000
```

Abra http://localhost:8000. O mapa ocupa a tela e as ferramentas ficam em cinco áreas: Imóvel (achar no mapa, ficha, PRADA, carteira, vários imóveis), Mapas (o que aparece ao fundo e o detalhe de cada base), Marcar (pontos do estudo da mata), Notas (acerto do MapBiomas) e Perguntas (em breve). As fichas ficam em `fichas_web/`. Use `--host 0.0.0.0` para abrir na rede.


## Página, carteira e cópias locais

- `python -m geoagro.web --porta 8000` abre a página (ficha, rascunho do PRADA em Word e a Carteira).
- `python -m geoagro.monitor` checa a carteira (desmate PRODES/DETER e embargos novos); `--incluir CAR --nome X` inclui.
- `python -m geoagro.copias` baixa/atualiza as cópias do CAR e do PRODES da região (usadas quando os servidores caem).
- `instalador/`: arquivos .bat do PC Windows (instalar, abrir, checar carteira).
