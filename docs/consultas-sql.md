# Consultas SQL

Os dados do projeto ficam em dois bancos SQLite. As consultas abaixo estão entre as 16 prontas no site (área Perguntas) e rodam em modo só leitura: o banco é aberto com `mode=ro`, só `SELECT` e `WITH` são aceitos, e cada consulta tem limite de 8 segundos e 500 linhas.

## Tabelas

`estudo.sqlite`

| Tabela | Conteúdo |
|---|---|
| `estratos` | Grupos do sorteio, com área em ha |
| `pontos` | 300 pontos sorteados (grupo, município, coordenadas) |
| `fila` | Ordem de marcação, com os 20 pontos repetidos |
| `rotulos` | Resposta de cada ponto marcado |
| `mapas` | Valor de cada mapa em cada ponto (1 mata, 0 não), formato longo |
| `medidas_s2`, `sobre_s2` | Medidas Sentinel-2 por ponto e registro das cenas usadas |
| `v_comparacao`, `v_consistencia` | Visões de resposta por ponto e dos pontos repetidos |

`regiao.sqlite` (59.001 imóveis do CAR em 104 municípios)

| Tabela | Conteúdo |
|---|---|
| `imoveis` | Código, município, área, módulos fiscais, situação |
| `mata_imovel` | Mata de cada mapa em cada imóvel (ha e %) |
| `prodes_imovel` | Desmatamento PRODES por ano dentro do imóvel |
| `embargos`, `embargo_imovel` | Embargos Ibama e ICMBio que tocam imóveis, sem nome nem CPF/CNPJ |
| `municipios` | Totais por município na união dos imóveis |
| `v_imovel` | Visão com uma linha por imóvel |

A soma das áreas dos imóveis dá 4,24 milhões de ha, mas a área que eles cobrem de fato é 3,78 milhões. A diferença, 12%, é sobreposição entre cadastros. Por isso os totais por município são calculados na união dos polígonos.

## Quanto cada mapa chama de mata em cada grupo

```sql
SELECT p.estrato AS grupo, COUNT(DISTINCT p.id) AS pontos,
       ROUND(100.0 * AVG(CASE WHEN m.mapa = 'mapbiomas_2025' THEN m.mata END), 0) AS mapbiomas,
       ROUND(100.0 * AVG(CASE WHEN m.mapa = 'worldcover_2021' THEN m.mata END), 0) AS worldcover,
       ROUND(100.0 * AVG(CASE WHEN m.mapa = 'io_lulc_2024' THEN m.mata END), 0) AS esri,
       ROUND(100.0 * AVG(CASE WHEN m.mapa = 'hansen_2024' THEN m.mata END), 0) AS hansen,
       ROUND(100.0 * AVG(CASE WHEN m.mapa = 'altura_meta' THEN m.mata END), 0) AS altura_meta,
       ROUND(100.0 * AVG(CASE WHEN m.mapa = 'inventario_sp_2020' THEN m.mata END), 0) AS inventario_sp
FROM pontos p JOIN mapas m ON m.ponto_id = p.id
GROUP BY p.estrato
ORDER BY pontos DESC;
```

| grupo | pontos | mapbiomas | worldcover | esri | hansen | altura_meta | inventario_sp |
|---|---|---|---|---|---|---|---|
| nativa | 80 | 100 | 81 | 81 | 68 | 69 | 85 |
| perto_da_mata | 60 | 0 | 32 | 30 | 17 | 13 | 30 |
| mosaico | 50 | 0 | 14 | 16 | 2 | 4 | 14 |
| pastagem | 40 | 0 | 0 | 0 | 0 | 0 | 3 |
| lavoura | 40 | 0 | 0 | 0 | 0 | 0 | 0 |
| silvicultura | 15 | 0 | 67 | 33 | 7 | 60 | 0 |
| outros | 15 | 0 | 7 | 0 | 0 | 0 | 0 |

O MapBiomas dá 100% e 0% porque os grupos foram feitos com ele. Na silvicultura, o WorldCover e a altura das árvores chamam de mata 67% e 60% dos pontos de eucalipto e pinus.

## Municípios em que a mata mais diminuiu desde 2008

```sql
SELECT a.municipio, a.imoveis,
       ROUND(a.mata_ha) AS mata_2008_ha, ROUND(b.mata_ha) AS mata_2025_ha,
       ROUND(b.mata_ha - a.mata_ha) AS mudanca_ha,
       (SELECT ROUND(SUM(p.desmate_ha), 1) FROM regiao.prodes_imovel p
          JOIN regiao.imoveis i ON i.cod_imovel = p.cod_imovel
         WHERE i.municipio = a.municipio) AS prodes_ha
FROM regiao.municipios a
JOIN regiao.municipios b ON b.municipio = a.municipio AND b.mapa = 'mapbiomas_2025'
WHERE a.mapa = 'mapbiomas_2008'
ORDER BY mudanca_ha;
```

| municipio | imoveis | mata_2008_ha | mata_2025_ha | mudanca_ha | prodes_ha |
|---|---|---|---|---|---|
| Paulicéia | 309 | 2.886 | 2.633 | -252 | 195,5 |
| Paraguaçu Paulista | 1.723 | 7.990 | 7.846 | -144 | 102,7 |
| Birigui | 1.168 | 2.214 | 2.112 | -102 | 14,0 |
| Andradina | 265 | 1.426 | 1.328 | -98 | |
| Coroados | 202 | 729 | 644 | -85 | 12,6 |

Primeiras 5 de 104 linhas. A mudança vem do MapBiomas, que erra (ver o estudo). O PRODES é um levantamento independente e ajuda a separar perda real de diferença de mapa.

## Sobreposição entre cadastros do CAR

```sql
SELECT municipio, imoveis, ROUND(area_soma_ha) AS soma_dos_imoveis_ha,
       ROUND(area_uniao_ha) AS area_coberta_ha,
       ROUND(100.0 * (area_soma_ha - area_uniao_ha) / area_uniao_ha, 1) AS sobreposicao_pct
FROM regiao.municipios
WHERE mapa = 'mapbiomas_2025'
ORDER BY sobreposicao_pct DESC;
```

| municipio | imoveis | soma_dos_imoveis_ha | area_coberta_ha | sobreposicao_pct |
|---|---|---|---|---|
| Valparaíso | 422 | 138.799 | 88.712 | 56,5 |
| Echaporã | 49 | 9.826 | 6.692 | 46,8 |
| Andradina | 265 | 16.771 | 12.116 | 38,4 |
| João Ramalho | 364 | 49.156 | 39.102 | 25,7 |
| Narandiba | 312 | 49.182 | 39.423 | 24,8 |

Primeiras 5 de 104 linhas. Em municípios na borda da região, parte dos imóveis fica fora da caixa estudada.

## Imóveis com menos de 20% de mata em todos os mapas

```sql
WITH maior AS (
  SELECT cod_imovel, MAX(pct) AS maior_pct, COUNT(*) AS mapas, MIN(coberto_pct) AS coberto
  FROM regiao.mata_imovel
  WHERE mapa <> 'mapbiomas_2008'
  GROUP BY cod_imovel)
SELECT i.municipio, COUNT(*) AS imoveis,
       SUM(maior.maior_pct < 20) AS abaixo_de_20_em_todos,
       ROUND(100.0 * SUM(maior.maior_pct < 20) / COUNT(*), 1) AS pct_dos_imoveis
FROM regiao.imoveis i
JOIN maior ON maior.cod_imovel = i.cod_imovel
          AND maior.mapas = (SELECT COUNT(DISTINCT mapa) FROM regiao.mata_imovel
                              WHERE mapa <> 'mapbiomas_2008')
          AND maior.coberto >= 95
GROUP BY i.municipio
ORDER BY abaixo_de_20_em_todos DESC;
```

| municipio | imoveis | abaixo_de_20_em_todos | pct_dos_imoveis |
|---|---|---|---|
| Cândido Mota | 1.628 | 1.282 | 78,7 |
| Mirante do Paranapanema | 1.349 | 1.217 | 90,2 |
| Presidente Bernardes | 1.528 | 1.203 | 78,7 |
| Paraguaçu Paulista | 1.671 | 1.093 | 65,4 |
| Junqueirópolis | 1.254 | 1.032 | 82,3 |

Primeiras 5 de 102 linhas. A Reserva Legal pede 20% da área, mas imóveis pequenos e desmatamento anterior a 2008 seguem regras próprias. O resultado indica onde conferir. Não aponta irregularidade.

![Área Perguntas no site](imagens/perguntas-sql.jpg)
