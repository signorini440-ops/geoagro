"""Ficha Rural: fichas de imóveis rurais a partir de dados públicos."""
import os

# Pasta dos dados locais (cópias do CAR e do PRODES, MapBiomas, bancos do estudo). Padrão: `dados/` ao lado do
# código. Cada parte também tem a sua variável (GEOAGRO_CACHE_CAR, GEOAGRO_MAPBIOMAS...).
DADOS = os.environ.get("GEOAGRO_DADOS", os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "dados"))
CACHE_CAR_PADRAO = os.path.join(DADOS, "cache_car")
MAPBIOMAS_PADRAO = os.path.join(DADOS, "mapbiomas")
