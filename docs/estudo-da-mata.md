# Estudo de acerto dos mapas de mata no Oeste Paulista

Dezembro de 2026. Código em `geoagro/estudo.py`, `geoagro/mapa_s2.py` e `geoagro/margem.py`. Dados em `estudo.sqlite`.

## Pergunta

Quanto de vegetação nativa existe dentro dos imóveis do CAR no Oeste Paulista, e qual mapa público chega mais perto disso?

A pergunta surgiu ao comparar a ficha com o que os proprietários declararam no CAR. Num imóvel de 966 ha, o CAR declara 264 ha de vegetação nativa e o MapBiomas 2025 mostra 117 ha. Num de 2.776 ha, são 615 ha declarados e 294 ha no MapBiomas.

## Área e amostra

A área de estudo são os pixels de 30 m do MapBiomas 2025 dentro de algum imóvel do CAR na caixa de longitude -53,2 a -50,3 e latitude -23 a -21. São 3,63 milhões de ha.

Cada pixel entra em um grupo (estrato) conforme a classe do MapBiomas. O grupo "perto da mata" separa os pixels de não nativa a até 2 pixels (cerca de 60 m) de nativa, onde ficam a mata estreita de beira de rio e a mata em recuperação. O sorteio é aleatório dentro de cada grupo, com semente fixa (20261227).

| Grupo | Área (ha) | Pontos | Mata ou recuperação | Plantação | Não é mata | Não sei |
|---|---|---|---|---|---|---|
| MapBiomas diz nativa | 304.047 | 80 | 54 | 11 | 14 | 1 |
| Não nativa, até 60 m de nativa | 300.570 | 60 | 13 | 6 | 39 | 2 |
| Mosaico de usos | 329.789 | 50 | 6 | 10 | 34 | 0 |
| Pastagem | 1.203.487 | 40 | 2 | 1 | 37 | 0 |
| Lavoura | 1.432.349 | 40 | 0 | 1 | 38 | 1 |
| Silvicultura | 17.925 | 15 | 0 | 10 | 5 | 0 |
| Outros (água, cidade, solo exposto) | 45.915 | 15 | 0 | 1 | 14 | 0 |
| Total | 3.634.083 | 300 | 75 | 40 | 181 | 4 |

Os grupos pequenos e os de mata receberam mais pontos do que a área deles pediria. O peso por área, na conta, corrige isso.

## Marcação

Marquei os pontos no site do projeto, um a um, sobre imagem de satélite de alta resolução (Esri World Imagery), sem ver a classe de nenhum mapa. Cada ponto tem uma de cinco respostas:

- mata: vegetação nativa formada;
- mata em recuperação: nativa jovem ou rala, ainda sem dossel fechado;
- plantação: eucalipto, pinus ou seringueira;
- não é mata: pasto, lavoura, cidade, água, solo;
- não sei: imagem ruim ou caso duvidoso.

Nas contas, mata e recuperação somam como mata. Plantação não conta como mata. A regra escrita, com exemplos, fica na tela de marcação. Vinte pontos aparecem duas vezes, com pelo menos 30 pontos entre uma vez e outra. Dos 19 com resposta nas duas vezes, 17 tiveram a mesma resposta (mata ou não).

![Tela de marcação](imagens/site-marcar.jpg)

## Conta

Os grupos vêm do MapBiomas, e os outros mapas cortam os grupos de outro jeito. Por isso a conta usa o estimador de razão para amostra estratificada de Stehman (2014). Para o MapBiomas, ele dá o mesmo resultado de Olofsson et al. (2014).

- Acerto geral: fração da área em que o mapa e a marcação concordam (mata ou não).
- Quando diz mata, é mata (acerto do usuário): da área que o mapa chama de mata, quanto é mata.
- Da mata que existe, mostra (acerto do produtor): da mata real, quanto o mapa pinta.
- Diferença para o MapBiomas: calculada ponto a ponto nos mesmos pontos. A margem dela é menor que a soma das duas margens separadas.
- Margens de 95% (1,96 erro padrão).

O "acerto simples", sem peso, aparece no site como comparação. Ele subestima o acerto porque a amostra tem mais pontos difíceis do que a região.

## Resultado

| Mapa | Acerto geral | Contra o MapBiomas | Quando diz mata, é mata | Da mata que existe, mostra | Plantação chamada de mata |
|---|---|---|---|---|---|
| Altura das árvores (Meta/WRI, 5 m) | 94,3 ± 2,6 | +1,5 ± 1,3 | 81 ± 9 | 58 ± 15 | 13 de 40 |
| Mapa próprio (Sentinel-2 2025) | 93,4 ± 2,7 | +0,6 ± 1,4 | 76 ± 10 | 52 ± 15 | 15 de 40 |
| Esri Land Cover 2024 | 93,2 ± 2,7 | +0,4 ± 1,7 | 66 ± 10 | 69 ± 17 | 20 de 40 |
| Hansen (UMD) 2024 | 93,1 ± 2,7 | +0,4 ± 1,4 | 74 ± 11 | 52 ± 14 | 8 de 40 |
| MapBiomas 2025 | 92,8 ± 2,7 | referência | 68 ± 10 | 55 ± 14 | 11 de 40 |
| ESA WorldCover 2021 | 92,2 ± 2,8 | -0,5 ± 1,7 | 62 ± 10 | 65 ± 16 | 28 de 40 |
| Inventário Florestal SP 2020 | 91,9 ± 3,1 | -0,9 ± 2,3 | 60 ± 13 | 66 ± 17 | 12 de 40 |
| Método simples (NDVI da seca) | 88,6 ± 4,2 | -4,2 ± 3,7 | 45 ± 15 | 48 ± 14 | 20 de 40 |

Valores em %. 296 pontos.

Mata estimada nos imóveis: 375 mil ha (± 99 mil). O MapBiomas mostra 304 mil ha. Contando só a mata formada, sem a recuperação, são 185 mil ha (± 44 mil).

Leitura:

- Todos os mapas ficam entre 92% e 94% no acerto geral porque pasto e lavoura ocupam 73% da área e quase não têm mata. O acerto geral sozinho não serve para escolher o mapa.
- O MapBiomas acerta 68% quando diz mata e mostra 55% da mata que existe. A mata que ele perde está, sobretudo, perto da mata que ele já mostra (22% dos pontos desse grupo eram mata) e no mosaico de usos (12%).
- Só a altura das árvores da Meta ficou acima do MapBiomas com margem, na diferença ponto a ponto. Os outros empatam dentro da margem.
- Os mapas globais confundem plantação com mata. O WorldCover chama de mata 28 dos 40 pontos de plantação.
- As margens do acerto do produtor ficam perto de ± 15 pontos. Com 75 pontos de mata, não dá para separar bem os mapas nesse quesito.

## Mapa próprio com Sentinel-2

- Imagens: coleção `sentinel-2-c1-l2a` (Element 84 Earth Search), 15 quadrados (tiles). Seca de junho a setembro de 2025 (3 a 6 cenas por quadrado) e chuva de dezembro de 2024 a março de 2025 (5 a 10 cenas). As cenas são escolhidas para cobrir o quadrado inteiro.
- Composição: mediana de cada pixel, só com pixels de vegetação, solo ou água pela máscara SCL (classes 4, 5 e 6), a 20 m. As cenas usadas ficam gravadas na tabela `sobre_s2`.
- Medidas (32 por pixel): as 10 bandas em cada estação, NDVI, NDMI, NBR e NDRE em cada estação, a diferença de NDVI e NDMI entre seca e chuva, e média e desvio do NDVI da seca em 100 m.
- Modelo: Random Forest (scikit-learn, 200 árvores) com três classes: mata (com recuperação), plantação e não é mata.
- Avaliação: validação cruzada em 5 dobras, com os pontos agrupados em blocos de 0,25° (cerca de 27 km). Cada ponto é avaliado por um modelo que não viu nenhum ponto do mesmo bloco. As notas da tabela acima usam essas previsões.
- Método simples: um limite único de NDVI na seca, escolhido do mesmo jeito, nas mesmas dobras.

Resultado: 93,4% ± 2,7, empate com o MapBiomas. A tentativa de juntar o modelo com os outros mapas como medidas chegou a 93,7% e não foi usada, porque o ganho ficou dentro da margem.

O mapa final é treinado com todos os pontos e pintado só dentro dos imóveis do CAR. Uma segunda camada mostra onde a chance de mata fica entre 25% e 75%, para indicar onde conferir.

## Margem na ficha do imóvel

Para um imóvel, a ficha mede a área de cada grupo do MapBiomas dentro dele e aplica a proporção de mata medida nos pontos daquele grupo:

    mata = Σ área_g × p_g
    variância = Σ área_g² × p_g (1 − p_g) / (n_g − 1)

A faixa é a mata ± 1,96 × raiz da variância. Exemplos: imóvel de 966 ha, de 100 a 141 ha (MapBiomas 117 ha). Imóvel de 2.776 ha, de 286 a 427 ha (MapBiomas 294 ha).

![Página da ficha com a margem](imagens/ficha-margem.png)

## Limites

- Uma pessoa só marcou os pontos, sem campo. A imagem de alta resolução não tem a mesma data em todos os pontos.
- A distinção entre mata em recuperação e pasto sujo, e entre mata e plantação antiga, depende de julgamento.
- 296 pontos dão margens largas para o acerto do produtor. Mais pontos nos grupos "perto da mata" e "mosaico" reduziriam a margem da área total.
- A faixa da ficha usa a proporção média da região. Não captura erro que se concentra num imóvel.
- O Inventário Florestal SP é de 2020 e o WorldCover de 2021. Parte da diferença pode ser mudança real entre os anos.

## Para refazer

```bash
pip install -r requirements.txt -r requirements-estudo.txt
python -m geoagro.bases preparar        # cópias regionais dos mapas
python -m geoagro.mapa_s2 tudo          # imagens, medidas, avaliação e mapa (horas, cerca de 8 GB de cache)
```

O sorteio sai igual com a mesma semente e a mesma versão do MapBiomas. As respostas ficam na tabela `rotulos`.

## Referências

- Olofsson, P. et al. (2014). Good practices for estimating area and assessing accuracy of land change. Remote Sensing of Environment, 148, 42-57. https://doi.org/10.1016/j.rse.2014.02.015
- Stehman, S. V. (2014). Estimating area and map accuracy for stratified random sampling when the strata are different from the map classes. International Journal of Remote Sensing, 35(13), 4923-4939. https://doi.org/10.1080/01431161.2014.930207
