import json
import threading

import numpy as np

from geoagro import estudo, web


def test_estratos_separam_mata_borda_e_usos():
    c = np.full((7, 7), 15, dtype=np.uint8)   # pastagem
    c[3, 3] = 3                                # um pixel de floresta no meio
    c[0, 0] = 21                               # mosaico longe
    c[6, 6] = 20                               # cana longe
    e = estudo.estratos(c, np.ones_like(c, dtype=bool))
    nomes = ["fora"] + list(estudo.AMOSTRA)
    assert nomes[e[3, 3]] == "nativa"
    assert nomes[e[1, 1]] == "perto_da_mata" and nomes[e[5, 5]] == "perto_da_mata"
    assert nomes[e[0, 0]] == "mosaico" and nomes[e[6, 6]] == "lavoura" and nomes[e[0, 6]] == "pastagem"
    assert (e > 0).all()


def _banco(tmp_path):
    con = estudo.conectar(str(tmp_path / "e.sqlite"))
    con.executemany("INSERT INTO estratos VALUES (?,?,?,?)",
                    [("nativa", "n", 100, 100.0), ("pastagem", "p", 900, 900.0)])
    pts = [(i, -51.0, -22.0, "nativa" if i < 10 else "pastagem", 3 if i < 10 else 15, None, None, None)
           for i in range(20)]
    con.executemany("INSERT INTO pontos VALUES (?,?,?,?,?,?,?,?)", pts)
    con.executemany("INSERT INTO fila VALUES (?,?,0)", [(i, i) for i in range(20)])
    con.execute("INSERT INTO fila VALUES (20, 19, 1)")   # ponto 19 repetido
    con.commit()
    return con


def test_resultado_pesa_pela_area(tmp_path):
    con = _banco(tmp_path)
    for i in range(10):                       # 8 de 10 "nativa" são mata (2 delas em recuperação)
        estudo.rotular(con, i, ("recuperacao" if i < 2 else "mata") if i < 8 else "nao_mata")
    for i in range(10, 20):       # 1 de 9 "pastagem" é mata; 1 incerto (fora); plantação conta como não mata
        estudo.rotular(con, i, "mata" if i == 10 else ("incerto" if i == 11 else ("plantacao" if i == 12 else "nao_mata")))
    estudo.rotular(con, 20, "mata")           # repetição do 19, resposta diferente
    r = estudo.resultado(con)
    assert abs(r["acerto_usuario"] - 0.8) < 1e-9
    esperado = 100 * 0.8 + 900 * (1 / 9)      # área de mata estimada
    assert abs(r["mata_estimada_ha"] - esperado) < 1e-6
    assert abs(r["acerto_produtor"] - 80 / esperado) < 1e-9
    assert r["erro_padrao_ha"] > 0
    assert r["repetidos"] == 1 and r["repetidos_iguais"] == 0
    assert estudo.desfazer(con) == 20 and estudo.progresso(con)["feitos"] == 20


def test_pagina_do_estudo(tmp_path, monkeypatch):
    import urllib.request
    _banco(tmp_path).close()
    monkeypatch.setenv("GEOAGRO_ESTUDO", str(tmp_path / "e.sqlite"))
    srv = web.criar_servidor(0, str(tmp_path))
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        assert b"quadrado amarelo" in urllib.request.urlopen(base + "/estudo").read()
        d = json.loads(urllib.request.urlopen(base + "/estudo/proximo").read())
        assert d["total"] == 21 and d["feitos"] == 0 and d["ponto"]["posicao"] == 0
        assert "classe" not in json.dumps(d)  # a página não recebe a resposta do MapBiomas
        req = urllib.request.Request(base + "/estudo/rotular", data=b"posicao=0&rotulo=plantacao&nota=fileiras", method="POST")
        urllib.request.urlopen(req)
        assert json.loads(urllib.request.urlopen(base + "/estudo/proximo").read())["ponto"]["posicao"] == 1
        req = urllib.request.Request(base + "/estudo/rotular", data=b"posicao=999&rotulo=mata", method="POST")
        try:
            urllib.request.urlopen(req)
            assert False
        except urllib.error.HTTPError as e:
            assert e.code == 400
        assert "Notas dos mapas" in urllib.request.urlopen(base + "/estudo/resultado").read().decode()
    finally:
        srv.shutdown()


def test_sorteio_coordenada_bate_com_a_classe(tmp_path, monkeypatch):
    """A caixa da região começa antes do arquivo do MapBiomas: as coordenadas não podem deslocar."""
    import geopandas as gpd
    import rasterio
    from rasterio.transform import from_origin
    from shapely.geometry import box
    px = 0.01
    a = np.full((40, 40), 15, dtype=np.uint8)
    a[:, 20:] = 3                                   # metade leste é floresta
    pasta = tmp_path / "mb"
    pasta.mkdir()
    for ano in (2008, 2025):
        with rasterio.open(pasta / f"{ano}_coverage_x.tif", "w", driver="GTiff", height=40, width=40, count=1,
                           dtype="uint8", crs="EPSG:4326", transform=from_origin(-51.0, -21.0, px, px)) as d:
            d.write(a, 1)
    (tmp_path / "cache_car").mkdir()
    gpd.GeoDataFrame({"cod_imovel": ["SP-3541406-TESTE001"], "municipio": ["X"], "area": [1.0]},
                     geometry=[box(-51.0, -21.4, -50.6, -21.0)], crs=4326).to_file(
        tmp_path / "cache_car" / "car_oeste_sp.gpkg", driver="GPKG")
    monkeypatch.setenv("GEOAGRO_MAPBIOMAS", str(pasta))
    monkeypatch.setenv("GEOAGRO_CACHE_CAR", str(tmp_path / "cache_car"))
    n = estudo.sortear(str(tmp_path / "e.sqlite"), amostra={"nativa": 10, "pastagem": 10, "perto_da_mata": 5},
                       bbox=(-51.2, -21.4, -50.6, -21.0), log=lambda *_: None)
    assert n == 25
    con = estudo.conectar(str(tmp_path / "e.sqlite"))
    for p in con.execute("SELECT lon, classe_mb FROM pontos"):
        assert (p["lon"] > -50.8) == (p["classe_mb"] == 3)
    assert con.execute("SELECT COUNT(cod_imovel) FROM pontos").fetchone()[0] == 25
    assert con.execute("SELECT COUNT(*) FROM fila").fetchone()[0] == 25   # poucos pontos: sem repetição


def test_fila_repete_pontos_longe_do_original(tmp_path):
    con = estudo.conectar(str(tmp_path / "f.sqlite"))
    con.executemany("INSERT INTO pontos (id, lon, lat, estrato, classe_mb) VALUES (?,0,0,'x',0)", [(i,) for i in range(100)])
    estudo._montar_fila(con, list(range(100)), np.random.default_rng(1), repetidos=10, distancia=30)
    f = con.execute("SELECT posicao, ponto_id, repeticao FROM fila").fetchall()
    assert len(f) == 110 and sum(r[2] for r in f) == 10
    pos = {(r[1], r[2]): r[0] for r in f}
    assert all(pos[(p, 1)] - pos[(p, 0)] >= 30 for (p, rep) in pos if rep == 1)


def test_banco_antigo_ganha_opcao_recuperacao_sem_perder_respostas(tmp_path):
    import sqlite3
    arq = str(tmp_path / "velho.sqlite")
    velho = sqlite3.connect(arq)
    velho.executescript("""
        CREATE TABLE pontos (id INTEGER PRIMARY KEY, lon REAL, lat REAL, estrato TEXT, classe_mb INTEGER,
                             classe_mb_2008 INTEGER, cod_imovel TEXT, municipio TEXT);
        CREATE TABLE fila (posicao INTEGER PRIMARY KEY, ponto_id INTEGER, repeticao INTEGER DEFAULT 0);
        CREATE TABLE rotulos (posicao INTEGER PRIMARY KEY, rotulo TEXT NOT NULL
                              CHECK (rotulo IN ('mata', 'plantacao', 'nao_mata', 'incerto')), quando TEXT, nota TEXT);
        CREATE VIEW v_comparacao AS SELECT * FROM rotulos;
        INSERT INTO pontos VALUES (0, 0, 0, 'nativa', 3, 3, NULL, NULL), (1, 0, 0, 'nativa', 3, 3, NULL, NULL);
        INSERT INTO fila VALUES (0, 0, 0), (1, 1, 0);
        INSERT INTO rotulos VALUES (0, 'plantacao', '2026-12-27T10:00:00', 'antiga');""")
    velho.commit()
    velho.close()
    con = estudo.conectar(arq)
    assert con.execute("SELECT rotulo, nota FROM rotulos").fetchone()[:] == ("plantacao", "antiga")
    estudo.rotular(con, 1, "recuperacao")
    assert estudo.progresso(con)["feitos"] == 2


def test_notas_de_cada_mapa(tmp_path):
    """MapBiomas (fez os grupos) e outro mapa: as contas por razão (Stehman) batem com a conta direta."""
    con = _banco(tmp_path)
    ref = ["mata"] * 8 + ["nao_mata"] * 2 + ["mata"] + ["nao_mata"] * 9   # 8/10 e 1/10
    for i, r in enumerate(ref):
        estudo.rotular(con, i, r)
    estudo.rotular(con, 20, "nao_mata")
    mb = [(i, "mapbiomas_2025", int(i < 10)) for i in range(20)]
    # outro mapa: nativa diz mata em 0-6 (6 certos + 1 errado... ponto 8 é não mata); pastagem diz mata em 10 e 12
    ou = [(i, "outro", int(i in (0, 1, 2, 3, 4, 5, 8, 10, 12))) for i in range(20)]
    con.executemany("INSERT INTO mapas (ponto_id, mapa, mata) VALUES (?,?,?)", mb + ou)
    con.commit()
    n = {d["mapa"]: d for d in estudo.notas(con)}
    m = n["mapbiomas_2025"]
    assert abs(m["acerto_usuario"] - 0.8) < 1e-9
    assert abs(m["mata_estimada_ha"] - (100 * 0.8 + 900 * 0.1)) < 1e-6
    assert abs(m["acerto_produtor"] - 80 / 170) < 1e-9
    assert abs(m["acerto_geral"] - (100 * 0.8 + 900 * 0.9) / 1000) < 1e-9
    assert m["margem_mapa_ha"] == 0          # o mapa que fez os grupos sabe a própria área
    o = n["outro"]
    # mapa diz mata: nativa 7 pontos (6 mata), pastagem 2 pontos (1 mata) -> pesos 100/10 e 900/10
    ua = (100 * 6 / 10 + 900 * 1 / 10) / (100 * 7 / 10 + 900 * 2 / 10)
    assert abs(o["acerto_usuario"] - ua) < 1e-9
    assert abs(o["acerto_produtor"] - (100 * 6 / 10 + 900 * 1 / 10) / 170) < 1e-9
    certo_n = sum(int(i in (0, 1, 2, 3, 4, 5, 8)) == int(ref[i] == "mata") for i in range(10))
    certo_p = sum(int(i in (10, 12)) == int(ref[i] == "mata") for i in range(10, 20))
    assert abs(o["acerto_geral"] - (100 * certo_n / 10 + 900 * certo_p / 10) / 1000) < 1e-9
    assert abs(o["dif_mapbiomas"] - (o["acerto_geral"] - m["acerto_geral"])) < 1e-9
    assert o["plantacao_como_mata"] == (0, 0)
    assert estudo.consistencia(con) == {"pares": 1, "iguais": 1, "iguais_mata_ou_nao": 1, "pares_sem_incerto": 1}


def test_conectar_ao_mesmo_tempo_nao_falha(tmp_path):
    """Várias páginas abrindo o banco juntas: antes uma delas caía com "view already exists"."""
    from concurrent.futures import ThreadPoolExecutor
    caminho = str(tmp_path / "e.sqlite")
    estudo.conectar(caminho).close()
    with ThreadPoolExecutor(8) as ex:
        list(ex.map(lambda _: estudo.conectar(caminho).close(), range(200)))
    import os
    antes = os.path.getmtime(caminho)
    estudo.conectar(caminho).close()
    assert os.path.getmtime(caminho) == antes      # abrir não regrava o arquivo
