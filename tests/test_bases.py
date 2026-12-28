import io
import threading
import urllib.error
import urllib.request

import numpy as np
import pytest
import rasterio
from PIL import Image
from rasterio.transform import from_origin

from geoagro import bases, estudo, perguntas, web
from test_estudo import _banco


def _copia_falsa(tmp_path, monkeypatch, chave="worldcover_2021"):
    """Cópia de 0,01° x 0,01° em graus: metade oeste mata, metade leste não, uma faixa sem dado ao norte."""
    monkeypatch.setenv("GEOAGRO_CAMADAS", str(tmp_path / "camadas"))
    (tmp_path / "camadas").mkdir(exist_ok=True)
    a = np.zeros((100, 100), "uint8")
    a[:, :50] = 1
    a[:10] = bases.SEM_DADO
    with rasterio.open(bases.copia(chave), "w", driver="GTiff", width=100, height=100, count=1, dtype="uint8",
                       crs="EPSG:4326", transform=from_origin(-51.01, -21.99, 0.0001, 0.0001), nodata=255) as d:
        d.write(a, 1)


def _quadro(lon, lat, z):
    import math
    n = 2 ** z
    la = math.radians(lat)
    return int((lon + 180) / 360 * n), int((1 - math.asinh(math.tan(la)) / math.pi) / 2 * n)


def test_quadro_fica_no_lugar_certo(tmp_path, monkeypatch):
    _copia_falsa(tmp_path, monkeypatch)
    x, y = _quadro(-51.0075, -21.995, 17)          # quadro de ~300 m dentro da metade oeste
    assert (bases.mascara("worldcover_2021", 17, x, y) == 1).mean() > 0.95
    x, y = _quadro(-51.0025, -21.995, 17)          # metade leste
    assert (bases.mascara("worldcover_2021", 17, x, y) == 0).mean() > 0.95
    x, y = _quadro(-51.0075, -21.9905, 19)         # faixa sem dado (~110 m)
    assert (bases.mascara("worldcover_2021", 19, x, y) == bases.SEM_DADO).mean() > 0.95
    x, y = _quadro(-40, -10, 12)                   # longe da cópia: tudo sem dado
    assert (bases.mascara("worldcover_2021", 12, x, y) == bases.SEM_DADO).all()


def test_comparar_pinta_tres_cores(tmp_path, monkeypatch):
    _copia_falsa(tmp_path, monkeypatch, "worldcover_2021")
    _copia_falsa(tmp_path, monkeypatch, "hansen_2024")
    with rasterio.open(bases.copia("hansen_2024"), "r+") as d:   # Hansen: mata só no quarto sudoeste
        a = d.read(1)
        a[:50] = 0
        d.write(a, 1)
    x, y = _quadro(-51.005, -21.995, 15)
    img = np.array(Image.open(io.BytesIO(bases.ladrilho("worldcover_2021", 15, x, y, contra="hansen_2024"))))
    cores = {tuple(c[:3]) for c in img.reshape(-1, 4) if c[3]}
    assert bases._rgb(bases.VERDE_JUNTOS) in cores and bases._rgb(bases.POR_CHAVE["worldcover_2021"].cor) in cores


def test_toda_base_tem_detalhes_e_regra():
    assert len({b.chave for b in bases.BASES}) == len(bases.BASES)
    for b in bases.BASES:
        assert all([b.nome, b.fonte, b.ano, b.detalhe, b.serve, b.limite, b.regra, b.licenca, b.link])
        assert b.disponivel or b.motivo
        assert not b.disponivel or b.chave in estudo.LEITORES or b.extra.get("proprio")


def test_perguntas_so_leem(tmp_path, monkeypatch):
    _banco(tmp_path).close()
    monkeypatch.setenv("GEOAGRO_ESTUDO", str(tmp_path / "e.sqlite"))
    monkeypatch.setenv("GEOAGRO_CACHE_CAR", str(tmp_path / "sem_car" / "x"))
    r = perguntas.executar("SELECT estrato, COUNT(*) AS n FROM pontos GROUP BY estrato ORDER BY estrato -- comentário")
    assert r["colunas"] == ["estrato", "n"] and r["linhas"] == [("nativa", 10), ("pastagem", 10)]
    for ruim in ["DELETE FROM pontos", "select 1; drop table pontos", "PRAGMA writable_schema = 1",
                 "WITH x AS (SELECT 1) DELETE FROM pontos", "ATTACH DATABASE 'y' AS y"]:
        with pytest.raises(ValueError):
            perguntas.executar(ruim)
    with pytest.raises(ValueError, match="segundos"):
        monkeypatch.setattr(perguntas, "LIMITE_SEGUNDOS", 0.2)
        perguntas.executar("WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM c) SELECT COUNT(*) FROM c")
    con = estudo.conectar(str(tmp_path / "e.sqlite"))
    assert con.execute("SELECT COUNT(*) FROM pontos").fetchone()[0] == 20
    for k, _, _, sql in perguntas.PRONTAS:          # as prontas que não dependem do CAR e do PRODES rodam
        if "car." not in sql and "prodes." not in sql and "regiao." not in sql:
            perguntas.executar(sql)


def test_paginas_mapas_e_perguntas(tmp_path, monkeypatch):
    _banco(tmp_path).close()
    _copia_falsa(tmp_path, monkeypatch)
    monkeypatch.setenv("GEOAGRO_ESTUDO", str(tmp_path / "e.sqlite"))
    srv = web.criar_servidor(0, str(tmp_path))
    url = f"http://127.0.0.1:{srv.server_address[1]}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        m = urllib.request.urlopen(url + "/mapas").read().decode()
        for b in bases.BASES:
            assert b.nome in m
        assert 'data-base="worldcover_2021">' in m and 'data-base="hansen_2024" disabled' in m
        x, y = _quadro(-51.0075, -21.995, 17)
        r = urllib.request.urlopen(f"{url}/camada/worldcover_2021/17/{x}/{y}.png")
        assert r.headers["Content-Type"] == "image/png"
        for ruim in ["/camada/dynamic_world/17/1/1.png", "/camada/worldcover_2021/3/9/9.png",
                     "/camada/worldcover_2021/17/1/1.png?contra=nada"]:
            with pytest.raises(urllib.error.HTTPError) as e:
                urllib.request.urlopen(url + ruim)
            assert e.value.code == 404
        p = urllib.request.urlopen(url + "/perguntas?p=repetidos").read().decode()
        assert "v_consistencia" in p and "Respondi igual" in p
        p = urllib.request.urlopen(url + "/perguntas?sql=DELETE%20FROM%20pontos").read().decode()
        assert "Só consultas que começam com SELECT" in p
        c = urllib.request.urlopen(url + "/perguntas.csv?sql=SELECT%20id,%20lat%20FROM%20pontos%20LIMIT%202").read()
        assert c.decode("utf-8-sig").splitlines()[0] == "id;lat"
    finally:
        srv.shutdown()


def test_mata_por_imovel_e_municipio_sem_contar_sobreposicao(tmp_path, monkeypatch):
    pytest.importorskip("exactextract")          # só quem monta o banco regional precisa dele
    import geopandas as gpd
    from shapely.geometry import box
    from geoagro import regiao
    _copia_falsa(tmp_path, monkeypatch)              # oeste (-51.01 a -51.005) mata; faixa norte sem dado
    oeste = box(-51.0095, -21.9995, -51.0055, -21.9915)
    leste = box(-51.0045, -21.9995, -51.0005, -21.9915)
    g = gpd.GeoDataFrame({"cod_imovel": ["A", "B", "C"]}, geometry=[oeste, leste, oeste], crs=4326)
    f, c = regiao._fracao(bases.copia("worldcover_2021"), g)
    assert f[0] > 0.97 and f[1] < 0.03 and c[0] > 0.97
    norte = gpd.GeoDataFrame({"cod_imovel": ["N"]}, geometry=[box(-51.0095, -21.9998, -51.0055, -21.9902)], crs=4326)
    f, c = regiao._fracao(bases.copia("worldcover_2021"), norte)
    assert 0.8 < c[0] < 0.95 and f[0] > 0.97       # a parte sem dado sai da conta e fica marcada como não coberta
    g["municipio"] = "X"
    g["area_calc"] = g.to_crs(regiao.ALBERS).area / 1e4
    linhas = regiao._municipios(g, {"worldcover_2021": bases.copia("worldcover_2021")}, log=lambda *_: None)
    (_, _, n, soma, uniao, mata, pct), = linhas
    assert n == 3 and abs(soma - g.area_calc.sum()) < 0.2 and abs(uniao - g.area_calc[:2].sum()) < 0.2
    assert abs(mata - g.area_calc[0]) < 0.1 * g.area_calc[0]   # o imóvel C repete o A e não soma mata de novo


def test_toda_pergunta_pronta_esta_em_um_grupo():
    nos_grupos = [k for _, ks in perguntas.GRUPOS for k in ks]
    assert sorted(nos_grupos) == sorted(perguntas.POR_CHAVE) and len(nos_grupos) == len(set(nos_grupos))


def test_perguntas_sem_banco_avisam_em_vez_de_quebrar(tmp_path, monkeypatch):
    monkeypatch.setenv("GEOAGRO_ESTUDO", str(tmp_path / "nao_existe" / "e.sqlite"))
    assert "Não deu para abrir o banco" in perguntas.pagina("concordancia")


def test_perguntas_explica_banco_que_falta():
    from geoagro import perguntas
    assert "banco da região" in perguntas._explicar("no such table: regiao.municipios")
    assert "só leitura" in perguntas._explicar("not authorized")


def test_perguntas_da_regiao_contam_todos_os_mapas():
    """Com um mapa a mais no banco (o mapa próprio), as perguntas que exigem 'todos os mapas' não podem ficar vazias."""
    import sqlite3
    from geoagro import perguntas, regiao
    con = sqlite3.connect(":memory:")
    con.execute("ATTACH ':memory:' AS regiao")
    con.executescript(regiao.ESQUEMA.replace("CREATE TABLE IF NOT EXISTS ", "CREATE TABLE IF NOT EXISTS regiao."))
    con.execute("INSERT INTO regiao.imoveis (cod_imovel, municipio, area_calculada_ha) VALUES ('A', 'X', 100)")
    for i, m in enumerate(["mapbiomas_2025", "worldcover_2021", "io_lulc_2024", "hansen_2024", "altura_meta",
                           "inventario_sp_2020", "geoagro_s2_2025", "mapbiomas_2008"]):
        con.execute("INSERT INTO regiao.mata_imovel VALUES ('A', ?, ?, ?, 100)", (m, i, i * 2.0))
    sql = {k: s for k, _, _, s in perguntas.PRONTAS}
    assert con.execute(sql["pouca_mata"]).fetchall() == [("X", 1, 1, 100.0)]
    assert len(con.execute(sql["discordancia_imoveis"]).fetchall()) == 1
