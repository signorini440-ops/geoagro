# GeoAgro

Gera a **Ficha do Imóvel Rural** (PDF de 2 páginas + dados em JSON) a partir do código do CAR,
usando só bases públicas:

- CAR (SICAR): polígono, área, módulos fiscais, situação e vizinhos sobrepostos
- PRODES (INPE): desmatamento por ano, com destaque para depois de jul/2008
- Ibama: embargos Ibama/ICMBio, unidades de conservação, terras indígenas, assentamentos INCRA,
  florestas públicas, rios
- Sentinel-2: imagem recente e índice de vegetação (NDVI)

```bash
pip install -r requirements.txt
python -m geoagro SP-3541406-A8C1EAD4E3314CE4BEA1C5D60BE78F49 -o saida
python -m pytest -q tests   # testes sem internet
```

Também dá para gerar fichas pelo GitHub: aba *Actions* → *testes* → *Run workflow*, informando os códigos.

A ficha é documento de apoio. Não é laudo e não substitui profissional habilitado com ART.
