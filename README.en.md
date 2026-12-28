# Ficha Rural

Geoprocessing tool for rural properties in western São Paulo state, Brazil. Given a property's CAR code (Brazil's rural environmental registry), it combines public datasets (CAR, PRODES, MapBiomas, Ibama, Sentinel-2) and produces a property report in PDF. The project includes an accuracy assessment of native vegetation maps based on 320 points checked on satellite imagery.

[Versão em português](README.md)

![Ficha Rural web app with a CAR property selected](docs/imagens/site-imovel.jpg)

## What it does

- Property report (6-page PDF and JSON): PRODES deforestation after 2008, embargoes, overlap with protected areas, indigenous lands and other registrations, land use in 2008 and 2025, imagery from 2008 and today, and the property's native vegetation with a margin of error.
- Restoration plan draft (PRADA, Word and KML): riparian, spring and lake buffers (APP) and Legal Reserve under São Paulo rules (State Law 15,684/2015). Small streams missing from the official river layer are derived from terrain (Copernicus DEM 30 m).
- Local web app with a map: find a property by clicking on it, toggle seven forest maps, label points for the study and run SQL queries.
- Regional SQLite database: 59,001 CAR properties in 104 municipalities, forest area per map per property, PRODES and embargoes.

## Study: how accurate are the forest maps?

While testing the report on real properties, MapBiomas showed about half of the native vegetation declared in the CAR. To decide which map to use, points were drawn at random inside the properties and I checked each one on imagery without seeing the maps' answers.

- Area: 3.63 million ha inside CAR properties in western São Paulo.
- Sample: 300 points in 7 strata built from MapBiomas classes, plus 20 shown twice to measure labeling consistency.
- Labels: forest, regrowing forest, plantation (eucalyptus, rubber), not forest, or unsure.
- Estimation: stratified estimators weighted by stratum area ([Olofsson et al., 2014](https://doi.org/10.1016/j.rse.2014.02.015); [Stehman, 2014](https://doi.org/10.1080/01431161.2014.930207)), 95% margins.

Results on 296 points (4 labeled "unsure"):

| Map | Overall accuracy | User's accuracy (forest) | Producer's accuracy (forest) |
|---|---|---|---|
| Canopy height (Meta/WRI) | 94% ± 3 | 81% ± 9 | 58% ± 15 |
| Own map (Sentinel-2 2025) | 93% ± 3 | 76% ± 10 | 52% ± 15 |
| Esri Land Cover 2024 | 93% ± 3 | 66% ± 10 | 69% ± 17 |
| Hansen (UMD) 2024 | 93% ± 3 | 74% ± 11 | 52% ± 14 |
| MapBiomas 2025 | 93% ± 3 | 68% ± 10 | 55% ± 14 |
| ESA WorldCover 2021 | 92% ± 3 | 62% ± 10 | 65% ± 16 |
| São Paulo Forest Inventory 2020 | 92% ± 3 | 60% ± 13 | 66% ± 17 |
| Simple method (dry-season NDVI) | 89% ± 4 | 45% ± 15 | 48% ± 14 |

Findings:

- Overall accuracy is similar across maps because most of the area is pasture and cropland, which every map gets right. The difference is in forest: MapBiomas captures 55% (± 14) of the forest that exists.
- Estimated forest area: 375,000 ha (± 99,000). MapBiomas maps 304,000 ha.
- Only Meta's canopy height beat MapBiomas beyond the margin: +1.5 ± 1.3 points in a paired comparison.
- Plantations confuse global maps. WorldCover calls 28 of 40 eucalyptus and rubber points forest. Hansen, 8.
- Of 19 repeated points labeled both times, 17 got the same forest/not-forest answer.

### Own Sentinel-2 map

The project includes its own map: a Random Forest classifier trained on the labeled points with 2025 dry- and wet-season Sentinel-2 composites (32 features per pixel). It was evaluated with spatially blocked cross-validation (0.25° blocks), so neighboring points never fall in training and test at once. Result: 93% ± 3, a tie with MapBiomas (+0.6 ± 1.4). A single dry-season NDVI threshold, used as a baseline, reached 89% ± 4. The map comes with an uncertainty layer showing where to check first.

### In the property report

The proportions measured at the points are applied to each stratum's area inside the property. The report shows forest as a range (for example, 100 to 141 ha on a 966 ha property where MapBiomas shows 117 ha), next to each map's value.

Full method and limitations (in Portuguese): [docs/estudo-da-mata.md](docs/estudo-da-mata.md). SQL examples: [docs/consultas-sql.md](docs/consultas-sql.md).

## Running

You need Python 3.12 or newer. First download the project: on GitHub, click **Code**, then **Download ZIP**, and extract the file.

On Windows, without a terminal: in the `instalador` folder, double-click `instalar.bat` (first time only) and then `abrir Ficha Rural.bat`. The web app opens at http://localhost:8000.

In a terminal, the commands only work inside the project folder, the one with `requirements.txt`:

```bash
cd ficha-rural-main
python -m pip install -r requirements.txt

# web app at http://localhost:8000
python -m geoagro.web --porta 8000

# one property report
python -m geoagro SP-3541406-A8C1EAD4E3314CE4BEA1C5D60BE78F49 -o saida

# 78 tests, no internet needed (2 are skipped without requirements-estudo.txt)
python -m pytest -q tests
```

MapBiomas rasters are not downloaded automatically. The 2008 and 2025 maps for São Paulo state come from the [MapBiomas platform](https://brasil.mapbiomas.org) and go in `dados/mapbiomas/` (or the folder set by `GEOAGRO_MAPBIOMAS`).

**Not in the repository:** the databases `estudo.sqlite` (with my labels for the points) and `regiao.sqlite`. Without `estudo.sqlite`, the report comes out without the forest margin of error, and the map scores cannot be recalculated nor the Sentinel-2 map retrained. The study code is in `geoagro/estudo.py` and `geoagro/mapa_s2.py`, and the results in [docs/estudo-da-mata.md](docs/estudo-da-mata.md) (in Portuguese).

## Limitations

- The report is a support document. It does not replace a licensed professional's assessment or the environmental agency's review.
- One person labeled all points from imagery, without field visits.
- The property-level range assumes MapBiomas errs on the property as it does on average in the region.
- The Sentinel-2 map was trained on the same 296 points used to evaluate it. Blocked cross-validation reduces this effect but does not remove it.

## How it was built

I defined the problem and the goal of each stage, approved the datasets, chose the app's design, labeled the 320 points, and approved each stage before moving on. The code was written with Claude (Anthropic), an AI assistant, following those instructions. Results were checked with automated tests and real properties.

## Data and licenses

Code under the MIT license ([LICENSE](LICENSE)). Data comes from third parties under each source's license: [docs/dados-e-licencas.md](docs/dados-e-licencas.md).
