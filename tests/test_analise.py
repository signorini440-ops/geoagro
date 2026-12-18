"""Testes sem internet: dados inventados com respostas conhecidas."""
import json

import geopandas as gpd
import numpy as np
import pytest
from shapely.geometry import Point, box

from geoagro import analise, ficha

# ~1 km x 1 km perto de Presidente Prudente (≈ 100 ha)
X0, Y0 = -51.40, -22.10
DX = 1000 / (111_320 * np.cos(np.radians(Y0)))
DY = 1000 / 110_574
IMOVEL_GEOM = box(X0, Y0, X0 + DX, Y0 + DY)


def gdf(geoms, **cols):
    return gpd.GeoDataFrame(cols | {"geometry": geoms}, crs=4326)


@pytest.fixture
def imovel():
    return gdf([IMOVEL_GEOM], cod_imovel=["SP-3541406-TESTE"], area=[100.0], municipio=["Presidente Prudente"],
               uf=["SP"], m_fiscal=[4.5], status_imovel=["AT"], condicao=["Aguardando análise"])


def test_area_do_quadrado_de_1km_e_100ha(imovel):
    assert analise.area_ha(imovel).sum() == pytest.approx(100, rel=0.01)


def test_prodes_separa_antes_e_depois_do_marco(imovel):
    meio = box(X0, Y0, X0 + DX / 2, Y0 + DY / 2)          # 25 ha dentro
    fora = box(X0 + 2 * DX, Y0, X0 + 3 * DX, Y0 + DY)     # fora
    metade_dentro = box(X0 + DX / 2, Y0 + DY / 2, X0 + DX * 1.5, Y0 + DY)  # 25 ha dentro
    p = gdf([meio, fora, metade_dentro], year=[2006, 2015, 2012])
    t = analise.prodes_por_ano(imovel, p)
    assert t["ano"].tolist() == [2006, 2012]
    assert t["area_ha"].tolist() == pytest.approx([25, 25], rel=0.02)
    assert t["apos_marco_2008"].tolist() == [False, True]


def test_ano_2009_ja_conta_como_depois_do_marco():
    assert analise.ANO_MARCO_2008 == 2009


def test_embargo_em_ponto_e_detectado_com_limite_zero(imovel):
    ponto = Point(X0 + DX / 2, Y0 + DY / 2).buffer(1e-6)  # círculo minúsculo, como vem do Ibama
    emb = gdf([ponto], num_tad=["123"])
    assert analise.checar_sobreposicao("Embargo", imovel, emb, min_ha=0.0).encontrados == 1
    # com o limite padrão ele sumiria: por isso a ficha usa 0 para embargos
    assert analise.checar_sobreposicao("Embargo", imovel, emb, min_ha=0.01).encontrados == 0


def test_camada_nao_consultada_nao_vira_nada_encontrado(imovel):
    c = analise.checar_sobreposicao("UC", imovel, None)
    assert c.situacao == "NÃO CONSULTADO"


def test_vizinho_sobreposto(imovel):
    viz = gdf([box(X0 + DX * 0.9, Y0, X0 + DX * 2, Y0 + DY), box(X0 + DX * 3, Y0, X0 + DX * 4, Y0 + DY)],
              cod_imovel=["SP-VIZ-1", "SP-VIZ-2"])
    v = analise.vizinhos_sobrepostos(imovel, viz)
    assert v["cod_imovel"].tolist() == ["SP-VIZ-1"]
    assert v["pct"].iloc[0] == pytest.approx(10, rel=0.03)


def test_classes_ndvi_somam_o_total():
    a = np.array([[0.1, 0.3], [0.5, 0.8], [np.nan, 0.9]])
    t = analise.classes_ndvi(a, pixel_ha=0.01)
    assert t["area_ha"].sum() == pytest.approx(0.05)
    assert t["area_ha"].tolist() == pytest.approx([0.01, 0.01, 0.01, 0.02])
    assert t["pct"].sum() == pytest.approx(100)


def test_ficha_pdf_sem_internet(imovel, tmp_path):
    d = dict(
        imovel=imovel, bbox=(X0 - 0.01, Y0 - 0.01, X0 + DX + 0.01, Y0 + DY + 0.01),
        camadas={"Embargo Ibama": gdf([Point(X0 + DX / 2, Y0 + DY / 2).buffer(1e-4)], num_tad=["999"],
                                      dat_embargo=[1.6e12]),
                 "Terra indígena": None},
        prodes=gdf([box(X0, Y0, X0 + DX / 2, Y0 + DY / 2)], year=[2015]),
        vizinhos=gdf([box(X0 + DX * 0.9, Y0, X0 + DX * 2, Y0 + DY)], cod_imovel=["SP-VIZ-1"]),
        rios=None, cena=None, avisos=["Rios: fonte fora do ar"],
    )
    r, extras = ficha.analisar(d)
    nomes = {c["nome"]: c for c in r.checagens}
    assert nomes["Embargo Ibama"]["encontrados"] == 1
    assert nomes["Terra indígena"]["situacao"] == "NÃO CONSULTADO"
    assert nomes["Desmatamento PRODES após jul/2008"]["area_ha"] == pytest.approx(25, rel=0.02)
    assert nomes["Sobreposição com outro CAR (> 0,1 ha)"]["encontrados"] == 1
    pdf = tmp_path / "f.pdf"
    ficha.desenhar(r, d, extras, pdf)
    assert pdf.read_bytes()[:4] == b"%PDF"
    assert pdf.stat().st_size > 10_000


def test_codigo_car_invalido():
    from geoagro import fontes
    with pytest.raises(ValueError):
        fontes.car_por_codigo("SP-123' OR '1'='1")


def test_comparacao_2008_conta_perda_e_ganho():
    antes = np.array([[0.8, 0.8, 0.2, np.nan], [0.7, 0.3, 0.3, 0.9]])
    depois = np.array([[0.8, 0.2, 0.7, 0.9], [np.nan, 0.3, 0.3, 0.9]])
    c = analise.comparar_vegetacao(antes, depois, pixel_ha=0.09)
    # pixels válidos nos dois: 6 de 8
    assert c["densa_antes_ha"] == pytest.approx(3 * 0.09)   # 0.8, 0.8, 0.9
    assert c["densa_depois_ha"] == pytest.approx(3 * 0.09)  # 0.8, 0.7, 0.9
    assert c["perda_ha"] == pytest.approx(0.09)
    assert c["ganho_ha"] == pytest.approx(0.09)
    assert c["sem_dado_pct"] == pytest.approx(25)


def test_comparacao_respeita_limite_do_imovel():
    antes = np.full((2, 2), 0.8)
    depois = np.full((2, 2), 0.1)
    dentro = np.array([[True, False], [False, False]])
    c = analise.comparar_vegetacao(antes, depois, 1.0, dentro=dentro)
    assert c["perda_ha"] == 1.0
    assert c["sem_dado_pct"] == 0


def test_pagina_2008_desenha(imovel, tmp_path):
    import rasterio
    t = rasterio.Affine(0.0003, 0, X0 - 0.001, 0, -0.0003, Y0 + DY + 0.001)
    shp = (int((DY + 0.002) / 0.0003), int((DX + 0.002) / 0.0003))
    ndvi_a = np.full(shp, 0.8)
    ndvi_b = ndvi_a.copy(); ndvi_b[: shp[0] // 2] = 0.2
    a = dict(rgb=np.zeros((*shp, 3), "uint8"), ndvi=ndvi_a, transform=t, crs="EPSG:4326", shape=shp)
    b = dict(a, ndvi=ndvi_b)
    d = dict(imovel=imovel, bbox=(X0 - 0.01, Y0 - 0.01, X0 + DX + 0.01, Y0 + DY + 0.01),
             camadas={}, prodes=None, vizinhos=None, rios=None, cena=None, avisos=[])
    r, extras = ficha.analisar(d)
    r.comparacao_2008 = analise.comparar_vegetacao(ndvi_a, ndvi_b, 1.0) | {
        "data_antes": "2008-08-23", "data_depois": "2026-08-10", "cena_antes": "A", "cena_depois": "B"}
    extras["comp"] = (a, b, None)
    pdf = tmp_path / "f.pdf"
    ficha.desenhar(r, d, extras, pdf)
    assert pdf.stat().st_size > 10_000


def test_linha_de_comando_continua_apos_avisos(monkeypatch, tmp_path, capsys):
    from geoagro import __main__ as cli
    chamadas = []

    def falso(cod, pdf, js, com_imagem=True):
        chamadas.append(cod)
        return ficha.Resultado(cod, "X", "SP", 1, 1, 1, "Ativo", "-", "agora", avisos=["um aviso"],
                               comparacao_2008={"data_antes": "2008-08-23", "data_depois": "2026-08-17",
                                                "cena_antes": "A", "cena_depois": "B"})
    monkeypatch.setattr(cli, "gerar", falso)
    assert cli.main(["A", "B", "-o", str(tmp_path)]) == 0
    assert chamadas == ["A", "B"]


def test_car_fora_do_ar_da_mensagem_clara(monkeypatch):
    from geoagro import fontes

    def falha(*a, **k):
        raise fontes.FonteIndisponivel("detalhe técnico")
    monkeypatch.setattr(fontes, "_get", falha)
    with pytest.raises(fontes.FonteIndisponivel, match="servidor público do CAR"):
        fontes.car_por_codigo("SP-3541406-ABC")


def _tif_mapbiomas(caminho, arr, x0, y0, passo):
    import rasterio
    t = rasterio.Affine(passo, 0, x0, 0, -passo, y0)
    with rasterio.open(caminho, "w", driver="GTiff", height=arr.shape[0], width=arr.shape[1], count=1,
                       dtype="uint8", crs="EPSG:4326", transform=t, nodata=0) as dst:
        dst.write(arr, 1)


def test_uso_do_solo_2008_x_hoje(tmp_path, imovel):
    from geoagro import usosolo
    passo = DX / 10  # 10 x 10 pixels cobrindo o imóvel (~1 ha cada)
    n = 14
    x0, y0 = X0 - 2 * passo, Y0 + DY + 2 * (DY / 10)
    passo_y = DY / 10
    antes = np.full((n, n), 15, "uint8")        # pasto
    antes[:, :7] = 3                            # mata na esquerda (inclui borda fora)
    depois = antes.copy()
    depois[:, 2:5] = 20                         # parte da mata virou cana
    import rasterio
    for ano, arr in [(2008, antes), (2025, depois)]:
        t = rasterio.Affine(passo, 0, x0, 0, -passo_y, y0)
        with rasterio.open(tmp_path / f"{ano}_coverage_x.tif", "w", driver="GTiff", height=n, width=n,
                           count=1, dtype="uint8", crs="EPSG:4326", transform=t, nodata=0) as dst:
            dst.write(arr, 1)
    r = usosolo.analisar(IMOVEL_GEOM, diretorio=str(tmp_path))
    assert (r["ano_antes"], r["ano_depois"]) == (2008, 2025)
    c = r["conversao"]
    # dentro do imóvel: colunas 2..11; mata 2008 = colunas 2..6 (5 de 10) = ~50 ha; virou cana 2..4 = ~30 ha
    assert c["nativa_antes_ha"] == pytest.approx(50, rel=0.05)
    assert c["perdida_ha"] == pytest.approx(30, rel=0.05)
    assert c["nativa_depois_ha"] == pytest.approx(20, rel=0.05)
    linhas = {x["classe"]: x for x in r["tabela"]}
    assert linhas["Cana"][2025] == pytest.approx(30, rel=0.05)
    assert linhas["Formação Florestal"]["nativa"] is True


def test_sem_mapa_que_cubra_o_imovel_volta_none(tmp_path):
    from geoagro import usosolo
    arr = np.full((4, 4), 24, "uint8")
    for ano in (2008, 2025):
        _tif_mapbiomas(tmp_path / f"{ano}_coverage_y.tif", arr, -46.66, -23.67, 0.0003)
    assert usosolo.analisar(IMOVEL_GEOM, diretorio=str(tmp_path)) is None
    assert usosolo.analisar(IMOVEL_GEOM, diretorio=str(tmp_path / "vazia")) is None


def test_pagina_uso_desenha(tmp_path, imovel, monkeypatch):
    from geoagro import usosolo
    n = 12
    passo = DX / 10
    import rasterio
    for ano, v in [(2008, 3), (2025, 15)]:
        t = rasterio.Affine(passo, 0, X0 - passo, 0, -DY / 10, Y0 + DY + DY / 10)
        with rasterio.open(tmp_path / f"{ano}_coverage_z.tif", "w", driver="GTiff", height=n, width=n, count=1,
                           dtype="uint8", crs="EPSG:4326", transform=t, nodata=0) as dst:
            dst.write(np.full((n, n), v, "uint8"), 1)
    monkeypatch.setenv("GEOAGRO_MAPBIOMAS", str(tmp_path))
    d = dict(imovel=imovel, bbox=(X0 - 0.01, Y0 - 0.01, X0 + DX + 0.01, Y0 + DY + 0.01),
             camadas={}, prodes=None, vizinhos=None, rios=None, cena=None, avisos=[])
    r, extras = ficha.analisar(d)
    assert r.uso_solo["conversao"]["perdida_ha"] == pytest.approx(100, rel=0.05)
    assert any("MapBiomas" in c["nome"] and c["encontrados"] == 1 for c in r.checagens)
    pdf = tmp_path / "f.pdf"
    ficha.desenhar(r, d, extras, pdf)
    assert pdf.stat().st_size > 10_000
    # rascunho do PRADA em Word: mata toda perdida depois de 2008 -> falta Reserva Legal
    assert r.prada and r.prada["rl_deficit_ha"] > 0
    from geoagro import prada_docx
    from docx import Document
    arq = tmp_path / "f-PRADA.docx"
    prada_docx.gerar(r, d, extras, str(arq))
    texto = "\n".join(p.text for p in Document(str(arq)).paragraphs)
    assert "Cronograma" in texto and "Responsável técnico" in texto


def test_car_usa_copia_guardada_quando_servidor_cai(monkeypatch, tmp_path, imovel):
    from geoagro import fontes
    monkeypatch.setenv("GEOAGRO_CACHE_CAR", str(tmp_path))

    class Resp:
        def json(self):
            return json.loads(imovel.to_json())
    monkeypatch.setattr(fontes, "_get", lambda *a, **k: Resp())
    g1 = fontes.car_por_codigo("SP-3541406-TESTE")
    assert not g1.attrs.get("do_cache")

    def falha(*a, **k):
        raise fontes.FonteIndisponivel("fora")
    monkeypatch.setattr(fontes, "_get", falha)
    g2 = fontes.car_por_codigo("SP-3541406-TESTE")
    assert g2.attrs.get("do_cache")
    assert g2["cod_imovel"].iloc[0] == "SP-3541406-TESTE"
