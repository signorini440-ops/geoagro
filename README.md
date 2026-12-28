# Ficha Rural

Ferramenta de geoprocessamento para imóveis rurais do Oeste Paulista. A partir do código do CAR, cruza bases públicas (CAR, PRODES, MapBiomas, Ibama, Sentinel-2) e gera uma ficha do imóvel em PDF. O projeto inclui um estudo de acerto dos mapas de vegetação nativa, feito com 320 pontos conferidos na imagem de satélite.

[English version](README.en.md)

![Site da Ficha Rural com um imóvel do CAR selecionado](docs/imagens/site-imovel.jpg)

## O que faz

- Ficha do imóvel (PDF de 6 páginas e JSON). Traz desmatamento PRODES depois de 2008, embargos, sobreposição com unidades de conservação, terras indígenas e outros cadastros, uso do solo em 2008 e 2025, imagens de 2008 e de hoje e a mata do imóvel com margem de erro.
- Rascunho de PRADA (Word e KML). Calcula a APP de rios, nascentes e lagoas e a Reserva Legal pelas regras de SP (Lei 15.684/2015). Os córregos pequenos que faltam na base oficial são tirados do relevo (Copernicus DEM 30 m).
- Site local com mapa. Encontra o imóvel clicando no mapa, liga e desliga sete mapas de mata, marca pontos para o estudo e roda consultas SQL.
- Banco regional em SQLite com 59.001 imóveis do CAR em 104 municípios, mata de cada mapa por imóvel, PRODES e embargos.

## Estudo: quanto os mapas de mata acertam

Ao testar a ficha em imóveis reais, o MapBiomas mostrava cerca de metade da vegetação nativa declarada no CAR. Para saber qual mapa usar, pontos foram sorteados dentro dos imóveis e eu conferi cada um na imagem, sem ver a resposta dos mapas.

- Área: 3,63 milhões de ha dentro de imóveis do CAR no Oeste Paulista.
- Amostra: 300 pontos em 7 grupos, sorteados a partir das classes do MapBiomas. Outros 20 foram mostrados duas vezes para medir a consistência.
- Respostas: mata, mata em recuperação, plantação (eucalipto, seringueira), não é mata ou não sei.
- Conta: estimativa por estratos com peso pela área de cada grupo ([Olofsson et al., 2014](https://doi.org/10.1016/j.rse.2014.02.015); [Stehman, 2014](https://doi.org/10.1080/01431161.2014.930207)). Margens de 95%.

Resultado em 296 pontos (4 ficaram como "não sei"):

| Mapa | Acerto geral | Quando diz mata, é mata | Da mata que existe, mostra |
|---|---|---|---|
| Altura das árvores (Meta/WRI) | 94% ± 3 | 81% ± 9 | 58% ± 15 |
| Mapa próprio (Sentinel-2 2025) | 93% ± 3 | 76% ± 10 | 52% ± 15 |
| Esri Land Cover 2024 | 93% ± 3 | 66% ± 10 | 69% ± 17 |
| Hansen (UMD) 2024 | 93% ± 3 | 74% ± 11 | 52% ± 14 |
| MapBiomas 2025 | 93% ± 3 | 68% ± 10 | 55% ± 14 |
| ESA WorldCover 2021 | 92% ± 3 | 62% ± 10 | 65% ± 16 |
| Inventário Florestal SP 2020 | 92% ± 3 | 60% ± 13 | 66% ± 17 |
| Método simples (NDVI da seca) | 89% ± 4 | 45% ± 15 | 48% ± 14 |

O que os números mostram:

- O acerto geral é parecido porque a maior parte da área é pasto e lavoura, que todos acertam. A diferença está na mata. O MapBiomas mostra 55% (± 14) da mata que existe.
- A mata estimada pelos pontos é de 375 mil ha (± 99 mil). O MapBiomas mostra 304 mil ha.
- Só a altura das árvores da Meta ficou acima do MapBiomas com margem: +1,5 ± 1,3 pontos, na comparação ponto a ponto.
- Plantação confunde os mapas globais. O WorldCover chama de mata 28 dos 40 pontos de eucalipto e seringueira. O Hansen, 8.
- Nos 19 pontos repetidos com resposta nas duas vezes, 17 tiveram a mesma resposta (mata ou não).

![Notas dos mapas no site](docs/imagens/notas-dos-mapas.jpg)

### Mapa próprio com Sentinel-2

O projeto tem um mapa próprio, feito com um classificador (Random Forest) treinado com os pontos marcados e imagens Sentinel-2 de 2025 da seca e da chuva, com 32 medidas por pixel. A avaliação usou validação cruzada por blocos de 0,25°, para que pontos vizinhos não caíssem no treino e no teste ao mesmo tempo. Ficou em 93% ± 3, empatado com o MapBiomas (+0,6 ± 1,4). Um limite só de NDVI na seca, usado como comparação, ficou em 89% ± 4. O mapa sai com uma camada de dúvida, que mostra onde conferir primeiro.

![Mapa próprio e camada de dúvida](docs/imagens/mapa-sentinel2.jpg)

### Na ficha do imóvel

As proporções medidas nos pontos são aplicadas às áreas de cada grupo dentro do imóvel. A ficha mostra a mata como uma faixa (por exemplo, 100 a 141 ha num imóvel de 966 ha em que o MapBiomas mostra 117 ha) ao lado do valor de cada mapa.

Método completo, tabelas por grupo e limites: [docs/estudo-da-mata.md](docs/estudo-da-mata.md).

## Dados em SQL

Dois bancos SQLite:

- `estudo.sqlite`: pontos sorteados, respostas, valor de cada mapa em cada ponto e as medidas do Sentinel-2.
- `regiao.sqlite`: imóveis, mata de cada mapa por imóvel, PRODES, embargos (sem nome ou CPF/CNPJ) e totais por município, sem contar duas vezes a área em que cadastros se sobrepõem.

O site tem uma área de consultas com 16 perguntas prontas e SQL editável, em modo só leitura. Exemplo: concordância entre cada par de mapas.

```sql
SELECT a.mapa AS mapa_1, b.mapa AS mapa_2,
       ROUND(100.0 * SUM(a.mata = b.mata) / COUNT(*), 1) AS pct_iguais
FROM mapas a
JOIN mapas b ON b.ponto_id = a.ponto_id AND a.mapa < b.mapa
GROUP BY a.mapa, b.mapa
ORDER BY pct_iguais;
```

Mais consultas, com o resultado de cada uma: [docs/consultas-sql.md](docs/consultas-sql.md).

## Como rodar

Precisa do Python 3.12 ou mais novo. Primeiro baixe o projeto: no GitHub, botão **Code**, depois **Download ZIP**, e extraia o arquivo.

No Windows, sem usar o terminal: na pasta `instalador`, dê dois cliques em `instalar.bat` (só na primeira vez) e depois em `abrir Ficha Rural.bat`. O site abre em http://localhost:8000.

Pelo terminal, os comandos só funcionam dentro da pasta do projeto, a que tem o `requirements.txt`:

```bash
cd ficha-rural-main
python -m pip install -r requirements.txt

# site em http://localhost:8000
python -m geoagro.web --porta 8000

# ficha de um imóvel
python -m geoagro SP-3541406-A8C1EAD4E3314CE4BEA1C5D60BE78F49 -o saida

# 78 testes, sem internet (2 são pulados sem o requirements-estudo.txt)
python -m pytest -q tests
```

O MapBiomas não é baixado sozinho. Os mapas de 2008 e 2025 do Estado de SP vêm da [plataforma do MapBiomas](https://brasil.mapbiomas.org) e ficam em `dados/mapbiomas/` (ou na pasta da variável `GEOAGRO_MAPBIOMAS`).

**O que não está no repositório:** os bancos `estudo.sqlite` (com as respostas que marquei nos pontos) e `regiao.sqlite`. Sem o `estudo.sqlite`, a ficha sai sem a margem de erro da mata, e não dá para recalcular as notas dos mapas nem treinar de novo o mapa próprio. O código do estudo está em `geoagro/estudo.py` e `geoagro/mapa_s2.py`, e os resultados em [docs/estudo-da-mata.md](docs/estudo-da-mata.md).

## Organização do código

| Pasta ou arquivo | Função |
|---|---|
| `geoagro/fontes.py` | Leitura do CAR, PRODES, Ibama e imagens |
| `geoagro/ficha.py` | Montagem da ficha em PDF |
| `geoagro/prada.py`, `drenagem.py` | APP, Reserva Legal, córregos pelo relevo |
| `geoagro/estudo.py`, `margem.py` | Sorteio, notas dos mapas e margem de erro |
| `geoagro/mapa_s2.py` | Mapa Sentinel-2 |
| `geoagro/regiao.py`, `perguntas.py` | Banco regional e consultas SQL |
| `geoagro/web.py`, `estatico/` | Site local (só biblioteca padrão e Leaflet) |
| `tests/` | Testes, rodados no GitHub Actions |

## Limites

- A ficha é material de apoio. Não substitui laudo de profissional habilitado nem a análise do órgão ambiental.
- Os pontos foram marcados por uma pessoa só, olhando imagem de satélite, sem visita a campo.
- A faixa de mata na ficha supõe que o erro do MapBiomas no imóvel é o erro médio da região. Num imóvel específico o erro pode ser maior.
- O mapa Sentinel-2 foi treinado com os mesmos 296 pontos usados para avaliá-lo. A validação por blocos reduz, mas não elimina, esse efeito.
- A região coberta é o Oeste Paulista (caixa de -53,2 a -50,3 de longitude e -23 a -21 de latitude).

## Como foi feito

Eu defini o problema e o objetivo de cada etapa, aprovei as bases e escolhi o visual do site, marquei os 320 pontos e aprovei cada parte antes de seguir para a próxima. O código foi escrito com o Claude (Anthropic), um assistente de IA, a partir dessas instruções. Os resultados foram conferidos com testes automáticos e com imóveis reais.

## Dados e licenças

Código sob licença MIT ([LICENSE](LICENSE)). Os dados são de terceiros e seguem as licenças de cada fonte: [docs/dados-e-licencas.md](docs/dados-e-licencas.md). Os dados do CAR são públicos no SICAR. Os códigos de imóvel usados nos exemplos não trazem nome nem documento do proprietário.
