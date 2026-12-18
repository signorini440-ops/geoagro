import geopandas as gpd
import numpy as np
from rasterio.transform import from_origin
from shapely.geometry import box

from geoagro import drenagem, prada


def _vale(n=40):
    """Vale em V descendo para o sul: o córrego corre pela coluna do meio."""
    i, j = np.mgrid[0:n, 0:n].astype(float)
    return 500 - 2.0 * i + 1.5 * np.abs(j - n // 2)


def test_corrego_no_fundo_do_vale():
    z = _vale()
    rio, nasc, acc, d = drenagem.corregos(z, 30.0, 30.0, limite_ha=5)
    meio = z.shape[1] // 2
    assert rio[10:-2, meio].all()                   # fundo do vale é córrego
    assert not rio[:, :5].any()                     # encosta não é
    assert len(nasc) >= 1 and all(j == meio for _, j in nasc)
    assert acc.max() > 100                          # quase todo o vale escoa pela saída


def test_buraco_falso_nao_corta_o_corrego():
    z = _vale()
    z[20, 20] -= 30                                 # pixel ruim no meio do vale
    rio, nasc, _, _ = drenagem.corregos(z, 30.0, 30.0, limite_ha=5)
    assert rio[25:-2, 20].all()
    assert len(nasc) == 1


def _imovel_e_dem():
    passo = 30 / 111_000
    x0, y0 = -51.0, -22.0
    t = from_origin(x0, y0, passo, passo)
    imovel = gpd.GeoDataFrame(geometry=[box(x0 + 5 * passo, y0 - 35 * passo, x0 + 35 * passo, y0 - 5 * passo)],
                              crs=4326)
    return imovel, (_vale(), t), t


def test_corregos_imovel_e_prada_usa_relevo():
    imovel, dem, t = _imovel_e_dem()
    cg = drenagem.corregos_imovel(imovel, limite_ha=5, dem=dem)
    assert not cg["linhas"].empty and len(cg["nascentes"]) == 1
    n = 40
    depois = np.full((n, n), 15)
    dentro = np.zeros((n, n), bool)
    dentro[5:35, 5:35] = True
    px_ha = 0.09
    sem = prada.analisar(imovel, None, 8, depois, depois, dentro, px_ha, t, "EPSG:4326")
    com = prada.analisar(imovel, None, 8, depois, depois, dentro, px_ha, t, "EPSG:4326", corregos=cg)
    assert not sem["tem_rios"] and sem["app_ha"] == 0
    assert com["tem_rios"] and com["usa_relevo"] and com["nascentes"] == 1
    assert com["app_ha"] > 3 and abs(com["app_relevo_ha"] - com["app_ha"]) < 1e-6
    assert com["app_recompor_ha"] > 0


def test_nome_do_tile():
    assert "S23_00_W052" in drenagem._nome_tile(-23, -52)
