"""Parte 4 do estudo: o nosso próprio mapa de mata, feito com imagens Sentinel-2 de 2025 e os pontos marcados.

Passos (`python -m geoagro.nosso_mapa <passo>`):

1. `compor`: para cada quadrado do Sentinel-2 (grade MGRS) que toca a região, junta as imagens mais limpas da seca
   (jun-set/2025) e da chuva (dez/2024-mar/2025) numa imagem só por estação: a mediana de cada pixel, sem nuvem e sem
   sombra (camada SCL). Resolução de 20 m. Guarda em GEOAGRO_S2 (padrão ~/.cache/geoagro_s2), fora do repositório.
2. `pontos`: lê as medidas de cada ponto do estudo nas imagens compostas (tabela `medidas_s2` do estudo.sqlite).
3. `avaliar`: treina e testa com validação cruzada por blocos de terreno (o ponto testado nunca está perto de um
   ponto de treino) e grava as respostas "às cegas" na tabela `mapas` como `nosso_s2_2025` e `ndvi_simples`
   (o método simples: só um limite de verde na seca). Assim a nota sai com as mesmas contas dos outros mapas.
4. `mapa`: treina com todos os pontos e pinta a região: chance de ser mata (0-100) e a cópia 1/0/255 que o site usa.

Pacotes a mais: requirements-estudo.txt. Registro para reproduzir: a lista de imagens usadas fica em <GEOAGRO_S2>/cenas.json e na tabela `sobre_s2`.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import time
import warnings
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from . import bases

STAC = "https://earth-search.aws.element84.com/v1"
COLECAO = "sentinel-2-c1-l2a"           # Coleção 1: tudo reprocessado com a mesma versão
ESTACOES = {
    "seca": ("2025-06-01/2025-09-30", 10, 3),     # período, nuvem máxima da cena (%), quantas cenas
    "chuva": ("2024-12-01/2025-03-31", 60, 5),
}
BANDAS = ["blue", "green", "red", "rededge1", "rededge2", "rededge3", "nir", "nir08", "swir16", "swir22"]
SCL_BOM = (4, 5, 6)                      # vegetação, solo, água; fora: nuvem, sombra, cirro, sem dado
RES = 20.0
ESCALA = 10000                           # refletância guardada como inteiro x 10000
VAZIO = -32768
JANELA_TEXTURA = 5                       # 5 x 5 pixels de 20 m = 100 m
CHAVE = "nosso_s2_2025"


def pasta() -> str:
    p = os.environ.get("GEOAGRO_S2") or os.path.join(os.path.expanduser("~"), ".cache", "geoagro_s2")
    os.makedirs(p, exist_ok=True)
    return p


def _env():
    import rasterio
    os.environ.setdefault("AWS_NO_SIGN_REQUEST", "YES")
    return rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", GDAL_HTTP_MULTIRANGE="YES",
                        GDAL_HTTP_MERGE_CONSECUTIVE_RANGES="YES", GDAL_HTTP_MAX_RETRY="4", GDAL_HTTP_RETRY_DELAY="2")


# ------------------------------------------------------------------ 1. imagens compostas

def buscar_cenas(log=print) -> dict:
    """{quadrado MGRS: {estação: [cenas]}}, as mais limpas de cada estação. Guarda em cenas.json."""
    import pystac_client
    cat = pystac_client.Client.open(STAC)
    saida: dict[str, dict[str, list]] = {}
    for est, (periodo, nuvem, quantas) in ESTACOES.items():
        itens = cat.search(collections=[COLECAO], bbox=list(bases.REGIAO), datetime=periodo,
                           query={"eo:cloud_cover": {"lt": nuvem}}, max_items=5000).item_collection()
        por: dict[str, list] = {}
        for i in itens:
            por.setdefault(i.properties["grid:code"].replace("MGRS-", ""), []).append(i)
        for q, lista in por.items():
            lista.sort(key=lambda i: (i.properties["eo:cloud_cover"], i.datetime))
            saida.setdefault(q, {})[est] = [{
                "id": i.id, "data": i.datetime.strftime("%Y-%m-%d"), "nuvem": round(i.properties["eo:cloud_cover"], 2),
                "versao": i.properties.get("s2:processing_baseline"),
                "sem_dado_pct": round(i.properties.get("s2:nodata_pixel_percentage") or 0, 1),
                "bandas": {b: {"href": i.assets[b].href, **(i.assets[b].extra_fields.get("raster:bands") or [{}])[0]}
                           for b in BANDAS + ["scl"]},
            } for i in escolher(lista, quantas)]
        log(f"{est}: {len(itens)} cenas achadas em {len(por)} quadrados")
    # só quadrados com as duas estações
    saida = {q: v for q, v in sorted(saida.items()) if len(v) == len(ESTACOES)}
    with open(os.path.join(pasta(), "cenas.json"), "w") as f:
        json.dump(saida, f, indent=1)
    return saida


def escolher(itens: list, quantas: int, grade: int = 60) -> list:
    """Das cenas (já em ordem de menos nuvem), escolhe as que cobrem cada pedaço do quadrado dentro da região
    `quantas` vezes. Muitas cenas cobrem só metade do quadrado (borda da passagem do satélite): sem isso, uma parte
    do quadrado ficaria sem imagem. No máximo 2 x `quantas` cenas."""
    import shapely
    from shapely.geometry import box, shape
    if not itens:
        return []
    fora = shapely.union_all([shape(i.geometry) for i in itens]).intersection(box(*bases.REGIAO))
    if fora.is_empty:
        return []
    x0, y0, x1, y1 = fora.bounds
    xs, ys = np.meshgrid(np.linspace(x0, x1, grade), np.linspace(y0, y1, grade))
    pts = shapely.points(xs.ravel(), ys.ravel())
    pts = pts[shapely.contains(fora, pts)]
    conta = np.zeros(len(pts), int)
    escolhidas = []
    for i in itens:
        dentro = shapely.contains(shape(i.geometry), pts)
        if (dentro & (conta < quantas)).any():
            escolhidas.append(i)
            conta += dentro
        if (conta >= quantas).all() or len(escolhidas) >= 2 * quantas:
            break
    return escolhidas


def _janela_regiao(href):
    """Janela (em pixels de 20 m) do quadrado que cai dentro da região, e a transformação dela."""
    import rasterio
    from rasterio.warp import transform_bounds
    from rasterio.windows import from_bounds, Window
    from rasterio.transform import Affine
    with rasterio.open(href) as s:
        crs, b = s.crs, s.bounds
    xa, ya, xb, yb = transform_bounds("EPSG:4326", crs, *bases.REGIAO, densify_pts=21)
    x0, y0, x1, y1 = max(b.left, xa), max(b.bottom, ya), min(b.right, xb), min(b.top, yb)
    if x0 >= x1 or y0 >= y1:
        return None
    t20 = Affine(RES, 0, b.left, 0, -RES, b.top)
    w = from_bounds(x0, y0, x1, y1, t20).round_offsets().round_lengths()
    w = Window(max(0, w.col_off), max(0, w.row_off), min(w.width, 5490 - max(0, w.col_off)),
               min(w.height, 5490 - max(0, w.row_off)))
    return crs, w, rasterio.windows.transform(w, t20)


def _ler20(href, w):
    """Lê a janela na grade de 20 m (bandas de 10 m vêm da visão reduzida do próprio arquivo)."""
    import rasterio
    from rasterio.windows import Window
    with rasterio.open(href) as s:
        f = s.width // 5490
        jw = Window(w.col_off * f, w.row_off * f, w.width * f, w.height * f)
        return s.read(1, window=jw, out_shape=(int(w.height), int(w.width)))


def _refl(dn, info):
    """Número guardado -> refletância, com a escala e o deslocamento que vêm com cada arquivo."""
    r = dn.astype(np.float32) * float(info.get("scale", 1e-4)) + float(info.get("offset", 0.0))
    r[dn == int(info.get("nodata", 0))] = np.nan
    return r


def compor_quadrado(q: str, cenas: dict, log=print, refazer=False) -> str | None:
    """Imagem composta (mediana sem nuvem) de cada estação, num GeoTIFF de 20 bandas (10 bandas x 2 estações)."""
    import rasterio
    saida = os.path.join(pasta(), f"{q}.tif")
    if os.path.exists(saida) and not refazer:
        return saida
    jan = _janela_regiao(cenas["seca"][0]["bandas"]["scl"]["href"])
    if jan is None:
        return None
    crs, w, transf = jan
    h, l = int(w.height), int(w.width)
    camadas, descr = [], []
    with _env(), ThreadPoolExecutor(8) as ex:
        for est in ESTACOES:
            lista = cenas[est]
            scl = list(ex.map(lambda c: _ler20(c["bandas"]["scl"]["href"], w), lista))
            bom = [np.isin(s, SCL_BOM) for s in scl]
            validos = np.sum(bom, axis=0)
            log(f"  {q} {est}: {len(lista)} cenas, pixels com pelo menos 1 olhar limpo: {100 * np.mean(validos > 0):.1f}%")
            for b in BANDAS:
                dns = list(ex.map(lambda c: _ler20(c["bandas"][b]["href"], w), lista))
                saida_b = np.empty((h, l), np.int16)
                for l0 in range(0, h, 256):        # em faixas, para caber na memória com 10 cenas
                    fx = slice(l0, l0 + 256)
                    pilha = np.stack([np.where(ok[fx], _refl(d[fx], c["bandas"][b]), np.nan)
                                      for d, ok, c in zip(dns, bom, lista)])
                    with np.errstate(all="ignore"), warnings.catch_warnings():
                        warnings.simplefilter("ignore", RuntimeWarning)   # pixel sem nenhum olhar limpo
                        med = np.nanmedian(pilha, axis=0)
                    saida_b[fx] = np.where(np.isnan(med), VAZIO, np.clip(np.round(med * ESCALA), -32767, 32767))
                del dns
                camadas.append(saida_b)
                descr.append(f"{est}_{b}")
    perfil = dict(driver="GTiff", width=l, height=h, count=len(camadas), dtype="int16", crs=crs, transform=transf,
                  nodata=VAZIO, compress="deflate", predictor=2, tiled=True, blockxsize=512, blockysize=512,
                  BIGTIFF="IF_SAFER")
    tmp = saida + ".novo.tif"
    with rasterio.open(tmp, "w", **perfil) as dst:
        for i, (a, d) in enumerate(zip(camadas, descr), 1):
            dst.write(a, i)
            dst.set_band_description(i, d)
    os.replace(tmp, saida)
    return saida


def compor(log=print, refazer=False):
    caminho = os.path.join(pasta(), "cenas.json")
    cenas = json.load(open(caminho)) if os.path.exists(caminho) and not refazer else buscar_cenas(log)
    for q, c in cenas.items():
        t = time.time()
        if compor_quadrado(q, c, log, refazer):
            log(f"{q} pronto em {time.time() - t:.0f} s")


# ------------------------------------------------------------------ medidas (iguais para pontos e para o mapa)

NOMES: list[str] = []


def _nd(a, b):
    with np.errstate(all="ignore"):
        s = a + b
        return np.where(np.abs(s) < 1e-6, np.nan, (a - b) / s)


def _foco(a, k):
    """Média e desvio numa janela k x k (soma acumulada, sem scipy). Bordas e vazios: o que houver na janela."""
    r = k // 2
    ok = ~np.isnan(a)
    v = np.where(ok, a, 0.0).astype(np.float64)

    def soma(x):
        p = np.pad(x, ((r + 1, r), (r + 1, r)))
        c = p.cumsum(0).cumsum(1)
        return c[k:, k:] - c[:-k, k:] - c[k:, :-k] + c[:-k, :-k]
    n = soma(ok.astype(np.float64))
    with np.errstate(all="ignore"):
        m = soma(v) / n
        dp = np.sqrt(np.maximum(soma(v * v) / n - m * m, 0))
    m[n == 0] = np.nan
    dp[n < 3] = np.nan
    return m.astype(np.float32), dp.astype(np.float32)


def medidas(img: np.ndarray) -> np.ndarray:
    """img: (20, h, w) int16 da imagem composta -> (n_medidas, h, w) float32.
    Bandas das duas estações, índices de verde (NDVI), umidade (NDMI), queimada/estrutura (NBR), borda do
    vermelho (NDRE), a diferença chuva - seca (mata nativa do interior perde folha na seca; eucalipto quase não)
    e a textura do verde em 100 m (mata nativa é mais irregular que plantação)."""
    a = img.astype(np.float32)
    a[img == VAZIO] = np.nan
    a /= ESCALA
    nb = len(BANDAS)
    saida, nomes = [], []
    idx = {}
    for e, est in enumerate(ESTACOES):
        B = {b: a[e * nb + i] for i, b in enumerate(BANDAS)}
        for b in BANDAS:
            saida.append(B[b]); nomes.append(f"{est}_{b}")
        for nome, v in (("ndvi", _nd(B["nir"], B["red"])), ("ndmi", _nd(B["nir"], B["swir16"])),
                        ("nbr", _nd(B["nir"], B["swir22"])), ("ndre", _nd(B["nir08"], B["rededge1"]))):
            idx[(est, nome)] = v
            saida.append(v); nomes.append(f"{est}_{nome}")
    for nome in ("ndvi", "ndmi"):
        saida.append(idx[("chuva", nome)] - idx[("seca", nome)]); nomes.append(f"dif_{nome}")
    m, dp = _foco(idx[("seca", "ndvi")], JANELA_TEXTURA)
    saida += [m, dp]; nomes += ["seca_ndvi_media100m", "seca_ndvi_desvio100m"]
    if not NOMES:
        NOMES.extend(nomes)
    m = np.stack(saida).astype(np.float32)
    m[~np.isfinite(m)] = np.nan
    return m


medidas(np.zeros((len(BANDAS) * len(ESTACOES), JANELA_TEXTURA, JANELA_TEXTURA), np.int16))   # preenche NOMES


# ------------------------------------------------------------------ 2. medidas nos pontos

def _quadrados():
    import rasterio
    out = []
    for f in sorted(os.listdir(pasta())):
        if f.endswith(".tif") and not f.endswith(".novo.tif") and len(f) == 9:
            with rasterio.open(os.path.join(pasta(), f)) as s:
                out.append((f[:-4], os.path.join(pasta(), f), s.crs, s.transform, s.width, s.height))
    return out


def medir_pontos(con, log=print) -> int:
    """Grava `medidas_s2` (ponto_id, quadrado, medida, valor). Cada ponto usa o primeiro quadrado (em ordem) em que
    tem imagem limpa: a mesma regra do mosaico do mapa."""
    import rasterio
    from rasterio.warp import transform
    from rasterio.windows import Window
    pts = [tuple(r) for r in con.execute("SELECT id, lon, lat FROM pontos ORDER BY id")]
    feitos: dict[int, tuple[str, np.ndarray]] = {}
    r = JANELA_TEXTURA // 2 + 1
    for q, cam, crs, tr, wd, ht in _quadrados():
        faltam = [p for p in pts if p[0] not in feitos]
        if not faltam:
            break
        xs, ys = transform("EPSG:4326", crs, [p[1] for p in faltam], [p[2] for p in faltam])
        with rasterio.open(cam) as s:
            for (pid, _, _), x, y in zip(faltam, xs, ys):
                c, li = ~tr * (x, y)
                c, li = int(math.floor(c)), int(math.floor(li))
                if not (r <= c < wd - r and r <= li < ht - r):
                    continue
                bloco = s.read(window=Window(c - r, li - r, 2 * r + 1, 2 * r + 1))
                m = medidas(bloco)[:, r, r]
                if np.isnan(m[:len(BANDAS) * len(ESTACOES)]).any():
                    continue
                feitos[pid] = (q, m)
        log(f"{q}: {sum(1 for v in feitos.values() if v[0] == q)} pontos")
    con.execute("CREATE TABLE IF NOT EXISTS medidas_s2 (ponto_id INTEGER, quadrado TEXT, medida TEXT, valor REAL,"
                " PRIMARY KEY (ponto_id, medida))")
    con.execute("DELETE FROM medidas_s2")
    con.executemany("INSERT INTO medidas_s2 VALUES (?,?,?,?)",
                    [(pid, q, n, None if np.isnan(v) else float(v))
                     for pid, (q, m) in feitos.items() for n, v in zip(NOMES, m)])
    con.commit()
    return len(feitos)


# ------------------------------------------------------------------ 3. treino e avaliação às cegas

CLASSES = {"mata": 1, "recuperacao": 1, "plantacao": 2, "nao_mata": 0}
BLOCO_GRAUS = 0.25                       # ~27 km: pontos do mesmo bloco ficam juntos no treino ou no teste


def _dados(con):
    linhas = con.execute("""
        SELECT p.id, p.lon, p.lat, p.estrato, r.rotulo, m.medida, m.valor
        FROM pontos p JOIN fila f ON f.ponto_id = p.id AND f.repeticao = 0
        JOIN rotulos r ON r.posicao = f.posicao JOIN medidas_s2 m ON m.ponto_id = p.id
        WHERE r.rotulo IN ('mata','recuperacao','plantacao','nao_mata') ORDER BY p.id""").fetchall()
    if not linhas:
        return None
    col = {n: i for i, n in enumerate(NOMES)}
    por: dict[int, dict] = {}
    for pid, lon, lat, est, rot, med, val in linhas:
        d = por.setdefault(pid, {"lon": lon, "lat": lat, "estrato": est, "rotulo": rot,
                                 "x": np.full(len(NOMES), np.nan, np.float32)})
        if med in col:
            d["x"][col[med]] = np.nan if val is None else val
    ids = sorted(por)
    X = np.stack([por[i]["x"] for i in ids])
    y = np.array([CLASSES[por[i]["rotulo"]] for i in ids])
    bloco = np.array([f"{math.floor(por[i]['lon'] / BLOCO_GRAUS)}_{math.floor(por[i]['lat'] / BLOCO_GRAUS)}" for i in ids])
    return ids, X, y, bloco, [por[i]["estrato"] for i in ids]


def _modelo(seed=0):
    from sklearn.ensemble import RandomForestClassifier
    return RandomForestClassifier(n_estimators=200, min_samples_leaf=2, max_features="sqrt",
                                  class_weight="balanced_subsample", random_state=seed, n_jobs=-1)


def _preencher(X, med=None):
    med = np.nanmedian(X, axis=0) if med is None else med
    return np.where(np.isnan(X), med, X), med


def _chance_mata(modelo, X):
    p = modelo.predict_proba(X)
    return p[:, list(modelo.classes_).index(1)]


def _limite_ndvi(ndvi, y_mata):
    """Método simples: o limite de NDVI na seca que mais acerta mata x não mata nos pontos de treino."""
    cand = np.unique(np.round(ndvi, 3))
    acertos = [np.mean((ndvi >= c) == y_mata) for c in cand]
    return float(cand[int(np.argmax(acertos))])


def avaliar(con, log=print, dobras=5) -> dict:
    """Validação cruzada por blocos: cada ponto recebe a resposta de um modelo que não o viu nem viu os vizinhos.
    Grava em `mapas` (nosso_s2_2025 e ndvi_simples) para a nota sair com as mesmas contas dos outros mapas."""
    from sklearn.model_selection import GroupKFold
    d = _dados(con)
    if d is None:
        raise ValueError("Faltam as medidas dos pontos: rode antes `python -m geoagro.nosso_mapa pontos`.")
    ids, X, y, bloco, _ = d
    i_ndvi = NOMES.index("seca_ndvi")
    chance = np.full(len(ids), np.nan)
    simples = np.zeros(len(ids), dtype=int)
    for treino, teste in GroupKFold(n_splits=dobras).split(X, y, bloco):
        Xt, med = _preencher(X[treino])
        m = _modelo().fit(Xt, y[treino])
        chance[teste] = _chance_mata(m, _preencher(X[teste], med)[0])
        lim = _limite_ndvi(np.nan_to_num(X[treino, i_ndvi]), y[treino] == 1)
        simples[teste] = (np.nan_to_num(X[teste, i_ndvi]) >= lim).astype(int)
    con.execute("DELETE FROM mapas WHERE mapa IN (?, 'ndvi_simples')", (CHAVE,))
    con.executemany("INSERT INTO mapas (ponto_id, mapa, valor, mata) VALUES (?,?,?,?)",
                    [(i, CHAVE, float(c), int(c >= 0.5)) for i, c in zip(ids, chance)]
                    + [(i, "ndvi_simples", float(X[k, i_ndvi]), int(s)) for k, (i, s) in enumerate(zip(ids, simples))])
    # pontos sem imagem limpa (ou "não sei") ficam de fora do nosso mapa: as notas pedem todos os pontos
    sem = [r[0] for r in con.execute("SELECT id FROM pontos WHERE id NOT IN (SELECT ponto_id FROM mapas WHERE mapa=?)",
                                     (CHAVE,))]     # "não sei" e pontos sem imagem limpa
    sem_imagem = con.execute("SELECT COUNT(*) FROM pontos WHERE id NOT IN (SELECT ponto_id FROM medidas_s2)").fetchone()[0]
    con.executemany("INSERT INTO mapas (ponto_id, mapa, valor, mata) VALUES (?,?,NULL,0)",
                    [(i, m) for i in sem for m in (CHAVE, "ndvi_simples")])
    _sobre(con, {"pontos_avaliados": len(ids), "pontos_sem_imagem": sem_imagem, "dobras": dobras,
                 "bloco_graus": BLOCO_GRAUS, "medidas": NOMES})
    con.commit()
    ok = np.mean((chance >= 0.5) == (y == 1))
    log(f"{len(ids)} pontos, acerto simples (sem pesar a área) às cegas: {100 * ok:.1f}%; sem imagem: {sem_imagem}")
    return {"pontos": len(ids), "sem_imagem": sem_imagem, "acerto_simples": float(ok)}


def _sobre(con, extra: dict):
    con.execute("CREATE TABLE IF NOT EXISTS sobre_s2 (chave TEXT PRIMARY KEY, valor TEXT)")
    cam = os.path.join(pasta(), "cenas.json")
    if os.path.exists(cam):
        c = json.load(open(cam))
        extra = extra | {"cenas": {q: {e: [x["id"] for x in v] for e, v in es.items()} for q, es in c.items()}}
    extra |= {"colecao": COLECAO, "estacoes": ESTACOES, "resolucao_m": RES, "scl_aceito": SCL_BOM}
    con.executemany("INSERT OR REPLACE INTO sobre_s2 VALUES (?,?)",
                    [(k, json.dumps(v, ensure_ascii=False)) for k, v in extra.items()])


# ------------------------------------------------------------------ 4. o mapa da região

def treinar_tudo(con):
    ids, X, y, _, _ = _dados(con)
    Xt, med = _preencher(X)
    return _modelo().fit(Xt, y), med


def arquivo_chance() -> str:
    return os.path.join(bases.pasta(), f"{CHAVE}_chance.tif")


def _fora_dos_imoveis(forma, tr, log=print):
    """Pixels fora dos imóveis do CAR da região. Os pontos foram sorteados só dentro deles: fora (Mato Grosso do Sul,
    cidades, rios grandes) o modelo nunca foi testado, então o mapa fica sem dado lá. None se não há cópia do CAR."""
    import pyogrio
    from rasterio.features import rasterize
    from . import fontes
    cam = fontes._copia_car()
    if not os.path.exists(cam):
        log("sem a cópia do CAR: o mapa cobre a região toda")
        return None
    g = pyogrio.read_dataframe(cam, columns=[])
    dentro = rasterize(((geo, 1) for geo in g.geometry if geo is not None and not geo.is_empty), out_shape=forma,
                       transform=tr, fill=0, dtype="uint8")
    return dentro == 0


def pintar_regiao(con, log=print, linhas=512):
    """Chance de mata (0-100, 255 = sem imagem) e a cópia 1/0/255, na grade de 20 m de cada quadrado, depois juntadas
    na grade da região (graus, ~20 m)."""
    import rasterio
    from rasterio.warp import reproject, Resampling
    from rasterio.windows import Window
    modelo, med = treinar_tudo(con)
    res = 1 / 5400
    w = int(round((bases.REGIAO[2] - bases.REGIAO[0]) / res))
    h = int(round((bases.REGIAO[3] - bases.REGIAO[1]) / res))
    from rasterio.transform import from_origin
    tr = from_origin(bases.REGIAO[0], bases.REGIAO[3], res, res)
    regiao = np.full((h, w), 255, np.uint8)
    for q, cam, crs, qtr, wd, ht in _quadrados():
        t = time.time()
        ch = np.full((ht, wd), 255, np.uint8)
        with rasterio.open(cam) as s:
            r = JANELA_TEXTURA // 2
            for l0 in range(0, ht, linhas):
                a0, a1 = max(0, l0 - r), min(ht, l0 + linhas + r)
                m = medidas(s.read(window=Window(0, a0, wd, a1 - a0)))[:, l0 - a0:l0 - a0 + min(linhas, ht - l0)]
                X = m.reshape(m.shape[0], -1).T
                ok = ~np.isnan(X[:, :len(BANDAS) * len(ESTACOES)]).any(1)
                p = np.full(len(X), 255, np.uint8)
                if ok.any():
                    p[ok] = np.round(100 * _chance_mata(modelo, _preencher(X[ok], med)[0])).astype(np.uint8)
                ch[l0:l0 + m.shape[1]] = p.reshape(m.shape[1], wd)
        dst = np.full((h, w), 255, np.uint8)
        reproject(ch, dst, src_transform=qtr, src_crs=crs, dst_transform=tr, dst_crs="EPSG:4326",
                  resampling=Resampling.nearest, src_nodata=255, dst_nodata=255)
        livre = regiao == 255
        regiao[livre] = dst[livre]
        log(f"{q}: pintado em {time.time() - t:.0f} s")
    fora = _fora_dos_imoveis((h, w), tr, log)
    if fora is not None:
        regiao[fora] = 255
    perfil = dict(driver="GTiff", width=w, height=h, count=1, dtype="uint8", crs="EPSG:4326", transform=tr,
                  nodata=255, compress="deflate", tiled=True, blockxsize=512, blockysize=512)
    for caminho, dados in ((arquivo_chance(), regiao),
                           (bases.copia(CHAVE), np.where(regiao == 255, 255, (regiao >= 50).astype(np.uint8)))):
        tmp = caminho + ".novo.tif"
        with rasterio.open(tmp, "w", **perfil) as dst:
            dst.write(dados, 1)
            dst.build_overviews([2, 4, 8, 16, 32], Resampling.mode)
        os.replace(tmp, caminho)
    log(f"mapa pronto: {bases.copia(CHAVE)}")


def main(argv=None):
    from . import estudo
    ap = argparse.ArgumentParser(prog="geoagro.nosso_mapa", description=__doc__.split("\n")[0])
    ap.add_argument("passo", choices=["compor", "pontos", "avaliar", "mapa", "tudo"])
    ap.add_argument("--refazer", action="store_true")
    a = ap.parse_args(argv)
    if a.passo in ("compor", "tudo"):
        compor(refazer=a.refazer)
    con = estudo.conectar()
    if a.passo in ("pontos", "tudo"):
        print(medir_pontos(con), "pontos medidos")
    if a.passo in ("avaliar", "tudo"):
        avaliar(con)
    if a.passo in ("mapa", "tudo"):
        pintar_regiao(con)


if __name__ == "__main__":
    main()
