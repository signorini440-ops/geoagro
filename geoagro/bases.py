"""Mapas de mata que a Ficha Rural compara: o que cada um é, a regra de "mata" de cada um, a cópia regional guardada
neste computador e os ladrilhos (quadros de 256 x 256) que o site desenha por cima da imagem de satélite.

Cada base vira uma cópia regional em GeoTIFF (`python -m geoagro.bases preparar`), com 1 = mata, 0 = não é mata e
255 = sem dado, para o site e as contas não dependerem do servidor de fora. O MapBiomas já está no computador e é lido
direto do arquivo, pela classe.
"""
from __future__ import annotations

import argparse
import io
import math
import os
import threading
import time
from dataclasses import dataclass, field

import numpy as np
from . import CACHE_CAR_PADRAO

REGIAO = (-53.2, -23.0, -50.3, -21.0)       # a mesma caixa das cópias do CAR e do PRODES
SEM_DADO = 255
LADO = 256

WORLDCOVER = "https://esa-worldcover.s3.eu-central-1.amazonaws.com/v200/2021/map/ESA_WorldCover_10m_2021_v200_{t}_Map.tif"
HANSEN = "https://storage.googleapis.com/earthenginepartners-hansen/GFC-2024-v1.12/Hansen_GFC-2024-v1.12_{c}_20S_060W.tif"
META = "https://dataforgood-fb-data.s3.amazonaws.com/forests/v1/alsgedi_global_v6_float"
IO_LULC = "https://io-10m-annual-lulc.s3.us-west-2.amazonaws.com/22K_{ano}.tif"


@dataclass(frozen=True)
class Base:
    chave: str
    nome: str
    fonte: str
    ano: str
    detalhe: str
    serve: str
    limite: str
    regra: str               # o que conta como "mata" nesta base, em palavras simples
    cor: str
    licenca: str
    link: str
    disponivel: bool = True
    motivo: str = ""         # por que não está disponível
    zoom_min: int = 9        # abaixo disso o site pede para aproximar
    extra: dict = field(default_factory=dict, compare=False)


BASES = [
    Base("mapbiomas_2025", "MapBiomas 2025", "Rede MapBiomas (Coleção 10)", "2025", "30 m",
         "Ver o uso da terra ano a ano. É o mapa que já entra nas contas da ficha e do PRADA.",
         "Pode perder faixas estreitas de mata, como beira de rio, e chama parte da mata de \"mosaico de usos\".",
         "Formação florestal, savânica, campestre, área úmida e outras formações naturais.",
         "#FFC43D", "CC-BY 4.0", "https://brasil.mapbiomas.org"),
    Base("worldcover_2021", "ESA WorldCover 2021", "Agência Espacial Europeia (ESA)", "2021", "10 m",
         "Ver árvores com mais detalhe que o MapBiomas.",
         "Não separa mata nativa de eucalipto ou pomar. Feito com imagens de 2021.",
         "Classe \"cobertura de árvores\" (copa de 5 m ou mais cobrindo 10% ou mais do chão).",
         "#56B4FF", "CC-BY 4.0", "https://esa-worldcover.org"),
    Base("io_lulc_2024", "Esri Land Cover 2024", "Esri e Impact Observatory", "2024", "10 m",
         "Ver árvores em um mapa feito com imagens Sentinel-2 recentes.",
         "Não separa mata nativa de plantação. Áreas pequenas de mata podem sumir no meio do pasto.",
         "Classe \"árvores\" (vegetação lenhosa alta e densa).",
         "#7CE0A5", "CC-BY 4.0", "https://livingatlas.arcgis.com/landcover"),
    Base("hansen_2024", "Perda de árvores (Hansen)", "Universidade de Maryland (Global Forest Change v1.12)",
         "2000, com perdas até 2024", "30 m",
         "Ver o ano em que a árvore sumiu. Aqui: onde havia árvore em 2000 e ela não sumiu até 2024.",
         "Conta corte de eucalipto como perda e não vê a mata que cresceu depois de 2000.",
         "Copa cobrindo 30% ou mais do chão em 2000 e sem perda registrada até 2024.",
         "#B48CFF", "CC-BY 4.0", "https://glad.earthengine.app/view/global-forest-change"),
    Base("altura_meta", "Altura das árvores (Meta)", "Meta e World Resources Institute", "imagens de 2009 a 2020",
         "1 m (guardado em 10 m)",
         "Ver onde há árvore alta, mesmo isolada.",
         "Mostra altura, não diz se é mata nativa. A data da imagem varia por lugar.",
         "Metade ou mais do quadrado com árvore de 3 m de altura ou mais.",
         "#FF78C8", "CC-BY 4.0", "https://sustainability.atmeta.com/blog/2024/04/22/using-artificial-intelligence-to-map-the-earths-forests/"),
    Base("inventario_sp_2020", "Inventário Florestal de SP 2020", "Governo de SP (SEMIL e Instituto de Pesquisas Ambientais), pelo DataGEO",
         "2020", "polígonos desenhados sobre imagens de alta resolução (guardado em 10 m)",
         "Mapa oficial da vegetação nativa do Estado, usado em leis e licenças.",
         "Só cobre São Paulo: do outro lado dos rios Paraná e Paranapanema fica sem dado. Retrato de 2020; a área "
         "mínima desenhada não está informada na fonte.",
         "Toda vegetação nativa mapeada: floresta estacional, cerradão e cerrado (savana), campo cerrado e várzea.",
         "#F1F4F0", "dado público do Estado (licença não informada no DataGEO)",
         "https://datageo.ambiente.sp.gov.br"),
    Base("geoagro_s2_2025", "Mapa próprio (Sentinel-2 2025)", "Ficha Rural: feito aqui com os pontos marcados no estudo",
         "2025", "20 m",
         "Mapa da Ficha Rural, treinado com os pontos marcados no estudo. Usa imagens da seca e da chuva de 2025 para "
         "separar mata nativa de plantação.",
         "Aprendeu com só 296 pontos. A nota dele vem de um teste às cegas (cada ponto foi julgado por um modelo que "
         "não o viu), mas onde a região é diferente dos pontos ele pode errar mais. Veja o mapa de dúvida. Só cobre os imóveis do "
         "CAR em SP, onde os pontos foram sorteados: fora deles (Mato Grosso do Sul, cidades, parques) fica sem dado.",
         "Chance de ser mata (mata formada ou em recuperação) de 50% ou mais.",
         "#00E5FF", "CC-BY 4.0 (imagens Copernicus Sentinel-2, ESA)", "https://github.com/signorini440-ops/ficha-rural",
         extra={"proprio": True}),
    Base("duvida_s2_2025", "Dúvida do mapa próprio", "Ficha Rural: o mesmo modelo do mapa próprio", "2025", "20 m",
         "Mostra onde o mapa próprio está em dúvida, para conferir primeiro esses lugares.",
         "Não é um mapa de mata: pinta só onde a chance de mata ficou entre 25% e 75%.",
         "Chance de mata entre 25% e 75% (o modelo não tem certeza).",
         "#FF7A29", "CC-BY 4.0 (imagens Copernicus Sentinel-2, ESA)", "https://github.com/signorini440-ops/ficha-rural",
         extra={"so_ver": True, "proprio": True}),
    Base("dynamic_world", "Dynamic World", "Google e World Resources Institute", "desde 2015", "10 m",
         "Ver mudanças recentes, quase imagem a imagem.",
         "Só é entregue pelo Google Earth Engine, que pede conta e cadastro.",
         "Classe \"árvores\" mais provável.",
         "#9AA5A8", "CC-BY 4.0", "https://dynamicworld.app",
         disponivel=False, motivo="Fica de fora: só sai pelo Google Earth Engine, que pede conta do Google."),
]
POR_CHAVE = {b.chave: b for b in BASES}
DISPONIVEIS = [b for b in BASES if b.disponivel]
MAPAS_DE_MATA = [b for b in DISPONIVEIS if not b.extra.get("so_ver")]   # os que entram nas contas e comparações


def pasta() -> str:
    raiz = os.path.dirname(os.path.normpath(os.environ.get("GEOAGRO_CACHE_CAR", CACHE_CAR_PADRAO)))
    return os.environ.get("GEOAGRO_CAMADAS", os.path.join(raiz, "camadas"))


def copia(chave: str) -> str:
    return os.path.join(pasta(), f"{chave}.tif")


def _arquivo_mapbiomas() -> str | None:
    from . import usosolo
    try:
        return usosolo.arquivos_por_ano().get(2025, [None])[0]
    except Exception:  # noqa: BLE001 (sem a pasta do MapBiomas, a base só fica sem quadro)
        return None


def arquivo(chave: str) -> str | None:
    """Arquivo que o site lê para desenhar a base, ou None se ainda não existe."""
    if chave == "duvida_s2_2025":
        c = os.path.join(pasta(), "geoagro_s2_2025_chance.tif")
    else:
        c = _arquivo_mapbiomas() if chave == "mapbiomas_2025" else copia(chave)
    return c if c and os.path.exists(c) else None


def para_mata(chave: str, a: np.ndarray) -> np.ndarray:
    """Converte o que está no arquivo em 1 mata / 0 não / 255 sem dado."""
    if chave == "duvida_s2_2025":      # o arquivo guarda a chance de mata, 0-100
        return np.where(a == SEM_DADO, SEM_DADO, (a >= 25) & (a <= 75)).astype("uint8")
    if chave != "mapbiomas_2025":
        return a
    from . import usosolo
    return np.where(a == 0, SEM_DADO, np.isin(a, list(usosolo.NATIVA))).astype("uint8")


# ------------------------------------------------------------------ ladrilhos para o site

_ABERTOS = threading.local()


def _abrir(caminho):
    import rasterio
    d = getattr(_ABERTOS, "d", None)
    if d is None:
        d = _ABERTOS.d = {}
    src = d.get(caminho)
    if src is None or src.closed:
        src = d[caminho] = rasterio.open(caminho)
    return src


def limites_ladrilho(z: int, x: int, y: int) -> tuple[float, float, float, float]:
    """Limites do quadro em metros (Web Mercator, EPSG:3857)."""
    meio = 20037508.342789244
    t = 2 * meio / 2 ** z
    return (-meio + x * t, meio - (y + 1) * t, -meio + (x + 1) * t, meio - y * t)


def mascara(chave: str, z: int, x: int, y: int) -> np.ndarray | None:
    """Mata (1), não (0) e sem dado (255) da base no quadro z/x/y, já em 256 x 256 no Web Mercator."""
    from affine import Affine
    from rasterio.enums import Resampling
    from rasterio.transform import from_bounds as tr_limites
    from rasterio.warp import reproject, transform_bounds
    from rasterio.windows import from_bounds, Window
    caminho = arquivo(chave)
    if not caminho:
        return None
    src = _abrir(caminho)
    b = limites_ladrilho(z, x, y)
    bs = transform_bounds("EPSG:3857", src.crs, *b, densify_pts=5)
    w = from_bounds(*bs, transform=src.transform)
    w = Window(math.floor(w.col_off) - 1, math.floor(w.row_off) - 1, math.ceil(w.width) + 3, math.ceil(w.height) + 3)
    if w.col_off > src.width or w.row_off > src.height or w.col_off + w.width < 0 or w.row_off + w.height < 0:
        return np.full((LADO, LADO), SEM_DADO, "uint8")
    fator = max(1.0, min(w.width, w.height) / (2 * LADO))
    forma = (max(1, round(w.height / fator)), max(1, round(w.width / fator)))
    a = src.read(1, window=w, out_shape=forma, boundless=True, fill_value=0 if chave == "mapbiomas_2025" else SEM_DADO,
                 resampling=Resampling.nearest)
    a = para_mata(chave, a)
    tw = src.window_transform(w) * Affine.scale(w.width / forma[1], w.height / forma[0])
    saida = np.full((LADO, LADO), SEM_DADO, "uint8")
    reproject(a, saida, src_transform=tw, src_crs=src.crs, src_nodata=SEM_DADO, dst_transform=tr_limites(*b, LADO, LADO),
              dst_crs="EPSG:3857", dst_nodata=SEM_DADO, resampling=Resampling.nearest)
    return saida


def _rgb(cor: str) -> tuple[int, int, int]:
    return tuple(int(cor[i:i + 2], 16) for i in (1, 3, 5))


def _png(rgba: np.ndarray) -> bytes:
    from PIL import Image
    buf = io.BytesIO()
    Image.fromarray(rgba, "RGBA").save(buf, "PNG")
    return buf.getvalue()


VERDE_JUNTOS = "#3DDC84"


def pintar(m: np.ndarray, cor: str, opaco: int = 190) -> np.ndarray:
    rgba = np.zeros((*m.shape, 4), "uint8")
    rgba[m == 1] = (*_rgb(cor), opaco)
    return rgba


def ladrilho(chave: str, z: int, x: int, y: int, contra: str | None = None) -> bytes | None:
    """PNG do quadro. Com `contra`, compara duas bases: verde onde as duas dizem mata, a cor de cada uma onde só
    ela diz mata."""
    a = mascara(chave, z, x, y)
    if a is None:
        return None
    if not contra:
        return _png(pintar(a, POR_CHAVE[chave].cor))
    b = mascara(contra, z, x, y)
    if b is None:
        return None
    rgba = pintar((a == 1) & (b == 0), POR_CHAVE[chave].cor, 210)
    so_b = (b == 1) & (a == 0)
    rgba[so_b] = (*_rgb(POR_CHAVE[contra].cor), 210)
    rgba[(a == 1) & (b == 1)] = (*_rgb(VERDE_JUNTOS), 170)
    return _png(rgba)


def ladrilho_guardado(chave, z, x, y, contra=None) -> bytes | None:
    """Mesmo quadro, guardado em disco para o mapa abrir rápido da segunda vez."""
    versao = "-".join(f"{k}{int(os.path.getmtime(arquivo(k)))}" for k in (chave, contra) if k and arquivo(k))
    nome = os.path.join(pasta(), "quadros", versao, str(z), str(x), f"{y}.png")
    if os.path.exists(nome):
        with open(nome, "rb") as f:
            return f.read()
    png = ladrilho(chave, z, x, y, contra)
    if png is not None:
        os.makedirs(os.path.dirname(nome), exist_ok=True)
        tmp = f"{nome}.{threading.get_ident()}.tmp"
        with open(tmp, "wb") as f:
            f.write(png)
        os.replace(tmp, nome)
    return png


def situacao() -> list[dict]:
    """Para a página Mapas: cada base, se dá para ligar e por quê."""
    out = []
    for b in BASES:
        pronta = b.disponivel and arquivo(b.chave) is not None
        motivo = b.motivo if not b.disponivel else ("" if pronta else "A cópia desta base ainda não foi baixada para este computador.")
        out.append({"base": b, "pronta": pronta, "motivo": motivo})
    return out


# ------------------------------------------------------------------ preparar as cópias regionais

def _escrever(caminho, perfil, preencher, log):
    """Cria o GeoTIFF em um nome provisório, deixa `preencher(dst)` escrever e só então troca pelo definitivo."""
    import rasterio
    from rasterio.enums import Resampling
    os.makedirs(os.path.dirname(caminho), exist_ok=True)
    tmp = caminho + ".novo.tif"
    perfil = dict(perfil, driver="GTiff", count=1, dtype="uint8", nodata=SEM_DADO, compress="deflate", tiled=True,
                  blockxsize=512, blockysize=512, BIGTIFF="IF_SAFER")
    t = time.time()
    with rasterio.open(tmp, "w", **perfil) as dst:
        preencher(dst)
        dst.build_overviews([2, 4, 8, 16, 32, 64], Resampling.mode)
    os.replace(tmp, caminho)
    log(f"{os.path.basename(caminho)} pronto em {time.time() - t:.0f} s ({os.path.getsize(caminho) / 1e6:.1f} MB)")


def _grade_geo(res):
    from rasterio.transform import from_origin
    w, s, e, n = REGIAO
    return from_origin(w, n, res, res), round((e - w) / res), round((n - s) / res)


def _copiar_geo(grupos, res, regra, log, linhas=1024):
    """Para bases em graus (WorldCover, Hansen): lê a região em faixas e aplica a regra de mata. Cada grupo é uma
    tupla de endereços do mesmo pedaço (Hansen precisa de duas camadas juntas; WorldCover tem um arquivo por pedaço)."""
    import rasterio
    from rasterio.windows import Window, from_bounds
    tr, largura, altura = _grade_geo(res)
    abertos = [tuple(rasterio.open("/vsicurl/" + u) for u in g) for g in grupos]

    def preencher(dst):
        for lin in range(0, altura, linhas):
            h = min(linhas, altura - lin)
            saida = np.full((h, largura), SEM_DADO, "uint8")
            n = tr.f - lin * res
            for srcs in abertos:
                lim = srcs[0].bounds
                b = (max(REGIAO[0], lim.left), n - h * res, min(REGIAO[2], lim.right), n)
                if b[0] >= b[2] or b[1] >= lim.top or b[3] <= lim.bottom:
                    continue
                w = from_bounds(*b, transform=srcs[0].transform).round_offsets().round_lengths()
                m = regra(*(s.read(1, window=w, boundless=True, fill_value=0) for s in srcs))
                c0 = round((b[0] - REGIAO[0]) / res)
                m = m[:h, :largura - c0]
                ok = m != SEM_DADO
                saida[:m.shape[0], c0:c0 + m.shape[1]][ok] = m[ok]
            dst.write(saida, 1, window=Window(0, lin, largura, h))
            log(f"  linha {lin + h} de {altura}")
    return preencher, {"crs": "EPSG:4326", "transform": tr, "width": largura, "height": altura}


def preparar_worldcover(log=print):
    from .estudo import _tile_wc
    tiles = sorted({_tile_wc(lo, la) for lo in (REGIAO[0], REGIAO[2] - 1e-6) for la in (REGIAO[1], REGIAO[3] - 1e-6)})
    p, perfil = _copiar_geo([(WORLDCOVER.format(t=t),) for t in tiles], 1 / 12000,
                            lambda a: np.where(a == 0, SEM_DADO, a == 10).astype("uint8"), log)
    _escrever(copia("worldcover_2021"), perfil, p, log)


def preparar_hansen(log=print):
    p, perfil = _copiar_geo([(HANSEN.format(c="treecover2000"), HANSEN.format(c="lossyear"))], 0.00025,
                            lambda tc, ly: ((tc >= 30) & (ly == 0)).astype("uint8"), log, linhas=2000)
    _escrever(copia("hansen_2024"), perfil, p, log)


def preparar_io(log=print, ano=2024):
    """Esri / Impact Observatory: um arquivo por zona UTM (22K cobre a região), 10 m."""
    import rasterio
    from rasterio.warp import transform_bounds
    from rasterio.windows import Window, from_bounds
    src = rasterio.open("/vsicurl/" + IO_LULC.format(ano=ano))
    b = transform_bounds("EPSG:4326", src.crs, *REGIAO, densify_pts=21)
    w = from_bounds(*b, transform=src.transform).round_offsets().round_lengths()
    w = w.intersection(Window(0, 0, src.width, src.height))
    perfil = {"crs": src.crs, "transform": src.window_transform(w), "width": w.width, "height": w.height}

    def preencher(dst):
        for lin in range(0, w.height, 2048):
            h = min(2048, w.height - lin)
            a = src.read(1, window=Window(w.col_off, w.row_off + lin, w.width, h))
            dst.write(np.where(a == 0, SEM_DADO, a == 2).astype("uint8"), 1, window=Window(0, lin, w.width, h))
            log(f"  linha {lin + h} de {w.height}")
    _escrever(copia("io_lulc_2024"), perfil, preencher, log)


def preparar_meta(log=print):
    """Altura Meta: arquivos de 1,19 m no Web Mercator. Junta blocos de 8 x 8 pixels (9,55 m, o pixel do zoom 14):
    é mata quando metade ou mais do bloco tem 3 m ou mais, o mesmo que a mediana do bloco ser 3 m ou mais."""
    import geopandas as gpd
    import rasterio
    from rasterio.transform import from_origin
    from rasterio.warp import transform_bounds
    from rasterio.windows import Window
    tiles = gpd.read_file(f"{META}/tiles.geojson").to_crs(4326).cx[REGIAO[0]:REGIAO[2], REGIAO[1]:REGIAO[3]]
    w3, s3, e3, n3 = transform_bounds("EPSG:4326", "EPSG:3857", *REGIAO)
    px = 2 * 20037508.342789244 / 2 ** 14 / LADO
    x0, y0 = math.floor(w3 / px) * px, math.ceil(n3 / px) * px
    largura, altura = math.ceil((e3 - x0) / px), math.ceil((y0 - s3) / px)
    perfil = {"crs": "EPSG:3857", "transform": from_origin(x0, y0, px, px), "width": largura, "height": altura}
    J = 8

    def preencher(dst):
        for k, t in enumerate(sorted(tiles.tile), start=1):
            with rasterio.open(f"/vsicurl/{META}/chm/{t}.tif") as src:
                c0 = round((src.bounds.left - x0) / px)
                r0 = round((y0 - src.bounds.top) / px)
                for lin in range(0, src.height, 1024):
                    a = src.read(1, window=Window(0, lin, src.width, 1024))
                    m = (a >= 3).reshape(a.shape[0] // J, J, a.shape[1] // J, J).mean(axis=(1, 3)) >= 0.5
                    r, c = r0 + lin // J, c0
                    cut_r0, cut_c0 = max(0, -r), max(0, -c)
                    rr, cc = max(r, 0), max(c, 0)
                    hh, ww = min(m.shape[0] - cut_r0, altura - rr), min(m.shape[1] - cut_c0, largura - cc)
                    if hh > 0 and ww > 0:
                        dst.write(m[cut_r0:cut_r0 + hh, cut_c0:cut_c0 + ww].astype("uint8"), 1,
                                  window=Window(cc, rr, ww, hh))
            log(f"  arquivo {k} de {len(tiles)} ({t})")
    _escrever(copia("altura_meta"), perfil, preencher, log)


DATAGEO = "https://datageo.ambiente.sp.gov.br/geoserver/datageo/ows"


def _baixar_inventario(log=print, pagina=5000):
    """Polígonos do Inventário Florestal 2020 dentro da região, em páginas, pelo serviço WFS do DataGEO."""
    import geopandas as gpd
    import requests
    w, s, e, n = REGIAO
    partes, inicio = [], 0
    while True:
        r = requests.get(DATAGEO, timeout=300, params={
            "service": "WFS", "version": "2.0.0", "request": "GetFeature", "typeNames": "datageo:InventarioFlorestal2020",
            "count": pagina, "startIndex": inicio,
            "bbox": f"{s},{w},{n},{e},urn:ogc:def:crs:EPSG::4674", "outputFormat": "application/json"})
        r.raise_for_status()
        d = r.json()
        if not d["features"]:
            break
        partes.append(gpd.GeoDataFrame.from_features(d["features"], crs=4674))
        inicio += len(d["features"])
        log(f"  {inicio} de {d.get('totalFeatures', '?')} polígonos")
        if len(d["features"]) < pagina:
            break
    import pandas as pd
    g = gpd.GeoDataFrame(pd.concat(partes, ignore_index=True), crs=4674)
    return g[~g.geometry.is_empty & g.geometry.notna()]


def preparar_inventario(log=print):
    """Baixa os polígonos (guarda em .gpkg ao lado) e desenha em 10 m. Fora de SP fica sem dado."""
    from rasterio.enums import Resampling
    from rasterio.features import rasterize
    from rasterio.warp import reproject
    from rasterio.windows import Window
    g = _baixar_inventario(log)
    vet = copia("inventario_sp_2020").replace(".tif", ".gpkg")
    os.makedirs(pasta(), exist_ok=True)
    g.to_file(vet + ".novo.gpkg", driver="GPKG")
    os.replace(vet + ".novo.gpkg", vet)
    log(f"  {len(g)} polígonos guardados; tipos: {sorted(g.FITOFISION.dropna().unique())}")
    g = g.to_crs(4326)          # SIRGAS 2000 e WGS 84 diferem em centímetros
    res = 1 / 12000
    tr, largura, altura = _grade_geo(res)
    sp = _arquivo_mapbiomas()

    def preencher(dst):
        import rasterio
        mb = rasterio.open(sp) if sp else None
        for lin in range(0, altura, 2000):
            h = min(2000, altura - lin)
            t = tr * tr.translation(0, lin)
            caixa = (tr.c, tr.f - (lin + h) * res, tr.c + largura * res, tr.f - lin * res)
            parte = g.cx[caixa[0]:caixa[2], caixa[1]:caixa[3]]
            m = rasterize(((geo, 1) for geo in parte.geometry), out_shape=(h, largura), transform=t, fill=0,
                          dtype="uint8") if len(parte) else np.zeros((h, largura), "uint8")
            if mb is not None:          # fora do Estado de SP não há inventário: sem dado
                dentro = np.zeros((h, largura), "uint8")
                reproject(rasterio.band(mb, 1), dentro, dst_transform=t, dst_crs="EPSG:4326",
                          resampling=Resampling.nearest)
                m[dentro == 0] = SEM_DADO
            dst.write(m, 1, window=Window(0, lin, largura, h))
            log(f"  linha {lin + h} de {altura}")
    _escrever(copia("inventario_sp_2020"), {"crs": "EPSG:4326", "transform": tr, "width": largura, "height": altura},
              preencher, log)


PREPARAR = {"worldcover_2021": preparar_worldcover, "io_lulc_2024": preparar_io,
            "hansen_2024": preparar_hansen, "altura_meta": preparar_meta, "inventario_sp_2020": preparar_inventario}


def main(argv=None):
    ap = argparse.ArgumentParser(description="Bases de mata da Ficha Rural.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("preparar", help="baixa as cópias regionais (pode levar meia hora)")
    p.add_argument("bases", nargs="*", help=f"padrão: todas ({', '.join(PREPARAR)})")
    p.add_argument("--refazer", action="store_true")
    a = ap.parse_args(argv)
    for chave in a.bases or PREPARAR:
        if os.path.exists(copia(chave)) and not a.refazer:
            print(f"{chave}: já existe")
            continue
        print(f"{chave}: baixando")
        PREPARAR[chave]()


if __name__ == "__main__":
    main()
