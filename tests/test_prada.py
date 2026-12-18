import geopandas as gpd
import numpy as np
from rasterio.transform import from_origin
from shapely.geometry import LineString, box

from geoagro import prada


def test_faixas_por_modulo():
    assert [prada.faixa_app_consolidada(m) for m in (0.5, 1.5, 3, 8, 20)] == [5, 8, 15, 20, 30]


def _cenario(modulos, nativa_2008=True):
    # imóvel ~ 600 m x 600 m (36 ha) com um rio no meio, grade de 30 m em graus
    passo = 30 / 111_000
    x0, y0 = -51.0, -22.0
    imovel = gpd.GeoDataFrame(geometry=[box(x0, y0 - 20 * passo, x0 + 20 * passo, y0)], crs=4326)
    meio = x0 + 10 * passo
    rios = gpd.GeoDataFrame(geometry=[LineString([(meio, y0 + passo), (meio, y0 - 21 * passo)])], crs=4326)
    t = from_origin(x0, y0, passo, passo)
    dentro = np.ones((20, 20), bool)
    depois = np.full((20, 20), 15)          # tudo pasto hoje
    depois[:, :1] = 3                       # faixa de mata na borda (1 coluna)
    antes = depois.copy()
    if nativa_2008:
        antes[:, 9:11] = 3                  # mata no rio em 2008, tirada depois
    px_ha = (30 * 30) / 10_000
    return prada.analisar(imovel, rios, modulos, antes, depois, dentro, px_ha, t, "EPSG:4326")


def test_app_e_rl_imovel_medio():
    r = _cenario(modulos=8, nativa_2008=False)
    assert r["faixa_app_m"] == 20
    assert 1.5 < r["app_ha"] < 4.5                 # 60 m x ~600 m = 3,6 ha
    assert r["app_recompor_pos2008_ha"] == 0
    assert 1.5 < r["app_recompor_consolidada_ha"] < 3.0   # 40 m x 600 m = 2,4 ha
    assert r["rl_meta_ha"] > 6                     # 20% de ~44 ha (graus distorcem um pouco)
    assert r["rl_deficit_ha"] > 0 and r["rl_sugerida_ha"] > 0


def test_mata_tirada_depois_de_2008_usa_faixa_cheia():
    r = _cenario(modulos=8, nativa_2008=True)
    assert r["app_recompor_pos2008_ha"] > 0


def test_pequeno_imovel_rl_limitada_a_nativa_de_2008():
    r = _cenario(modulos=2, nativa_2008=False)
    assert abs(r["rl_meta_ha"] - r["nativa_2008_ha"]) < 1e-6
    assert r["rl_deficit_ha"] == 0


def test_sugestao_cresce_a_partir_da_mata():
    cand = np.ones((5, 5), bool)
    nat = np.zeros((5, 5), bool)
    nat[0, 0] = True
    cand[0, 0] = False
    s = prada.sugerir_rl(cand, nat, 2)
    assert s.sum() == 2 and s[0, 1] and s[1, 0]


def test_nascente_na_ponta_do_rio():
    from shapely.geometry import box as bx
    imovel = bx(0, 0, 1000, 1000)
    rios = gpd.GeoDataFrame(geometry=[LineString([(500, 500), (500, 2000)]),
                                      LineString([(500, 2000), (900, 3000)])], crs=prada.ALBERS_BR)
    n = prada.nascentes(rios, imovel)
    assert len(n) == 1 and (n[0].x, n[0].y) == (500, 500)


def test_cronograma_comeca_pela_app():
    from geoagro.prada_docx import cronograma
    c = cronograma(30, 70)
    assert len(c) == 10 and c[-1]["ate_ano"] == 20
    assert c[0]["app_ha"] == 10 and c[0]["rl_ha"] == 0
    assert c[2]["app_ha"] == 10 and c[3]["rl_ha"] == 10
    assert abs(c[-1]["acumulado_ha"] - 100) < 1e-9


def test_lagoa_isolada_vira_app_e_represa_nao():
    passo = 30 / 111_000
    x0, y0 = -51.0, -22.0
    imovel = gpd.GeoDataFrame(geometry=[box(x0, y0 - 30 * passo, x0 + 30 * passo, y0)], crs=4326)
    t = from_origin(x0, y0, passo, passo)
    dentro = np.ones((30, 30), bool)
    depois = np.full((30, 30), 15)
    depois[5:10, 5:10] = 33            # lagoa isolada: 25 px = 2,25 ha
    depois[20:25, 20:25] = 33          # água no caminho do rio = represa
    meio = x0 + 22.5 * passo
    rios = gpd.GeoDataFrame(geometry=[LineString([(meio, y0 + passo), (meio, y0 - 31 * passo)])], crs=4326)
    r = prada.analisar(imovel, rios, 8, depois, depois, dentro, 0.09, t, "EPSG:4326")
    assert r["lagoas"] == 1 and r["represas"] == 1
    assert 2.0 < r["lagoas_ha"] < 2.6
    assert r["app_lagoa_ha"] > 1.5          # anel de 50 m em volta de ~150 m x 150 m
    assert r["faixa_lagoa_m"] == 30


def test_areas_do_prada_viram_poligonos_e_kml(tmp_path):
    from geoagro import prada_areas
    passo = 30 / 111_000
    t = from_origin(-51.0, -22.0, passo, passo)
    app = np.zeros((20, 20), bool)
    app[:, 9:11] = True                 # faixa de rio
    sug = np.zeros((20, 20), bool)
    sug[0:5, 0:5] = True                # bloco de RL
    sug[15:20, 15:20] = True            # outro bloco
    g = prada_areas.poligonos(app, sug, t, "EPSG:4326")
    assert list(g["id"]) == ["APP-01", "RL-01", "RL-02"]
    assert 3.2 < g.loc[0, "area_ha"] < 4.0              # 40 px de ~0,09 ha
    assert 2.0 < g.loc[1, "area_ha"] < 2.5              # 25 px
    arq = prada_areas.gravar_kml(g, str(tmp_path / "areas.kml"))
    lido = gpd.read_file(arq)
    assert len(lido) == 3 and "APP-01" in set(lido["Name"])
