# Dados e licenças

O código do projeto está sob licença MIT. Os dados abaixo não fazem parte do repositório. São baixados das fontes, ou copiados para uma pasta local, e seguem a licença de cada fonte.

| Dado | Fonte | Uso no projeto | Licença ou condição |
|---|---|---|---|
| CAR | SICAR, Serviço Florestal Brasileiro | Limite, área e situação dos imóveis | Dado público |
| PRODES | INPE, TerraBrasilis | Desmatamento por ano | Conforme TerraBrasilis |
| DETER Cerrado | INPE, TerraBrasilis | Alertas recentes | Conforme TerraBrasilis |
| Embargos, UCs, terras indígenas, assentamentos, florestas públicas, rios | Ibama, ICMBio, Funai, Incra, SFB (serviços do Ibama) | Checagens da ficha | Dados abertos do governo federal |
| MapBiomas, uso e cobertura (2008 e 2025) | MapBiomas | Uso do solo e grupos do sorteio | CC BY 4.0 |
| ESA WorldCover 2021 | ESA | Mapa de mata comparado | CC BY 4.0 |
| Esri Land Cover 2024 | Impact Observatory, Esri | Mapa de mata comparado | CC BY 4.0 |
| Global Forest Change 2024 | Hansen, UMD | Mapa de mata comparado | CC BY 4.0 |
| Altura das árvores | Meta e World Resources Institute | Mapa de mata comparado | CC BY 4.0 |
| Inventário Florestal SP 2020 | SEMIL e Instituto de Pesquisas Ambientais, DataGEO | Mapa de mata comparado | Licença não informada na fonte |
| Sentinel-2 L2A | Copernicus, via Element 84 Earth Search | Imagem da ficha e mapa próprio | Contém dados Copernicus Sentinel-2 modificados (2025) |
| Landsat | USGS, via Microsoft Planetary Computer | Imagens de 2008 e de hoje | Domínio público |
| Copernicus DEM GLO-30 | ESA e União Europeia | Córregos e nascentes pelo relevo | Uso livre com atribuição |
| Esri World Imagery | Esri e provedores | Fundo do mapa e marcação dos pontos | Só visualização, com atribuição |
| OpenStreetMap | Colaboradores do OpenStreetMap | Fundo do mapa | ODbL |

Arquivos de terceiros dentro do repositório:

- Leaflet (`geoagro/estatico/leaflet.*`): licença BSD-2, em `LEAFLET-LICENSE.txt`.
- Fonte Barlow (`geoagro/estatico/barlow-*.woff2`): SIL Open Font License, em `BARLOW-LICENSE.txt`.

Os bancos `estudo.sqlite` e `regiao.sqlite` não estão no repositório. A tabela de embargos guarda número, data, órgão e local, sem nome nem CPF/CNPJ do autuado.
