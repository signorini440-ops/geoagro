"""Acesso às bases públicas (CAR, PRODES, Ibama/ICMBio/INCRA, Sentinel-2).

Cada função devolve um GeoDataFrame em EPSG:4326. Falhas de rede viram
`FonteIndisponivel`, para a ficha registrar "não consultado" em vez de
afirmar que não há nada.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass

import geopandas as gpd
import requests
from shapely.geometry import shape

CAR_WFS = "https://geoserver.car.gov.br/geoserver/sicar/wfs"
PRODES_WFS = "https://terrabrasilis.dpi.inpe.br/geoserver/{ws}/ows"
IBAMA = "https://pamgia.ibama.gov.br/server/rest/services/01_Publicacoes_Bases/{svc}/FeatureServer"
STAC = "https://earth-search.aws.element84.com/v1"

UA = {"User-Agent": "geoagro-ficha/0.1"}


class FonteIndisponivel(RuntimeError):
    pass


class _AdaptadorLegado(requests.adapters.HTTPAdapter):
    """O servidor do CAR só aceita cifras antigas (troca de chave RSA), que o
    Python bloqueia por padrão. Liberamos só elas, mantendo a verificação do certificado."""

    def _ctx(self):
        import os
        import ssl

        import certifi
        ctx = ssl.create_default_context(cafile=os.environ.get("REQUESTS_CA_BUNDLE") or certifi.where())
        ctx.set_ciphers("DEFAULT:AES256-GCM-SHA384:AES128-GCM-SHA256:@SECLEVEL=1")
        return ctx

    def init_poolmanager(self, *a, **k):
        k["ssl_context"] = self._ctx()
        return super().init_poolmanager(*a, **k)

    def proxy_manager_for(self, *a, **k):
        k["ssl_context"] = self._ctx()
        return super().proxy_manager_for(*a, **k)


SESSAO = requests.Session()
SESSAO.headers.update(UA)
SESSAO.mount("https://", _AdaptadorLegado())


PAUSA_FORA_S = 300          # servidor que acabou de falhar: não insiste por 5 min
_fora_desde: dict[str, float] = {}


def _get(url, params=None, timeout=90, tentativas=4):
    from urllib.parse import urlparse
    host = urlparse(url).netloc
    t0 = _fora_desde.get(host)
    if t0 and time.time() - t0 < PAUSA_FORA_S:
        raise FonteIndisponivel(f"{url}: fora do ar há pouco (nova tentativa em alguns minutos)")
    erro = None
    for i in range(tentativas):
        try:
            r = SESSAO.get(url, params=params, timeout=timeout)
            if r.status_code in (429, 502, 503, 504):
                raise requests.HTTPError(f"HTTP {r.status_code}")
            r.raise_for_status()
            _fora_desde.pop(host, None)
            return r
        except (requests.RequestException, ValueError) as e:  # noqa: PERF203
            erro = e
            if i < tentativas - 1:
                time.sleep(5 * (i + 1))
    _fora_desde[host] = time.time()
    raise FonteIndisponivel(f"{url}: {erro}")


def _gdf(geojson) -> gpd.GeoDataFrame:
    feats = geojson.get("features", [])
    if not feats:
        return gpd.GeoDataFrame({"geometry": []}, geometry="geometry", crs=4326)
    return gpd.GeoDataFrame.from_features(feats, crs=4326)


# ---------------------------------------------------------------- CAR
def car_por_codigo(cod_imovel: str) -> gpd.GeoDataFrame:
    """Polígono e dados públicos de um imóvel do CAR (ex.: SP-3541406-...)."""
    cod = cod_imovel.strip().upper()
    uf = cod.split("-")[0].lower()
    if len(uf) != 2 or "'" in cod:
        raise ValueError(f"Código do CAR inválido: {cod_imovel}")
    import os
    cache = os.path.join(os.environ.get("GEOAGRO_CACHE_CAR", "/mnt/project-files/geoagro/cache_car"),
                         f"{re.sub(r'[^A-Z0-9-]', '', cod)}.geojson")
    # com cópia guardada à mão, não vale esperar muito pelo servidor quando ele está fora
    tem_copia = os.path.exists(cache) or os.path.exists(_copia_car())
    try:
        r = _get(CAR_WFS, {
            "service": "WFS", "version": "2.0.0", "request": "GetFeature",
            "typeNames": f"sicar:sicar_imoveis_{uf}", "outputFormat": "application/json",
            "CQL_FILTER": f"cod_imovel='{cod}'",
        }, **({"timeout": 40, "tentativas": 2} if tem_copia else {}))
    except FonteIndisponivel as e:
        if os.path.exists(cache):
            gdf = gpd.read_file(cache)
            gdf.attrs["do_cache"] = True
            return gdf
        gdf = car_local(cod=cod)
        if gdf is not None and not gdf.empty:
            gdf.attrs["do_cache"] = True
            return gdf
        raise FonteIndisponivel(
            "O servidor público do CAR (geoserver.car.gov.br) não respondeu. "
            "A ficha precisa dele para achar o imóvel; tente de novo mais tarde.") from e
    gdf = _gdf(r.json())
    if gdf.empty:
        raise LookupError(f"Imóvel {cod} não encontrado na base pública do CAR")
    try:  # guarda uma cópia para quando o servidor cair
        os.makedirs(os.path.dirname(cache), exist_ok=True)
        gdf.to_file(cache, driver="GeoJSON")
    except OSError:
        pass
    return gdf


def _copia_car() -> str:
    import os
    pasta = os.environ.get("GEOAGRO_CACHE_CAR", "/mnt/project-files/geoagro/cache_car")
    return os.environ.get("GEOAGRO_CAR_LOCAL", os.path.join(pasta, "car_oeste_sp.gpkg"))


def car_local(cod: str | None = None, bbox=None) -> gpd.GeoDataFrame | None:
    """CARs da cópia guardada da região. Por código ou por caixa; None se não há cópia
    ou se a caixa sai da área coberta."""
    import os
    import pyogrio
    from shapely.geometry import box
    arq = _copia_car()
    if not os.path.exists(arq):
        return None
    if cod is not None:
        if not re.fullmatch(r"[A-Z]{2}-\d{7}-[0-9A-Z]{4,40}", cod):
            return None
        g = gpd.read_file(arq, where=f"cod_imovel = '{cod}'")
    else:
        info = pyogrio.read_info(arq)
        cobre = (info.get("layer_metadata") or {}).get("cobertura")
        if not cobre or not box(*map(float, cobre.split(","))).contains(box(*bbox)):
            return None
        g = gpd.read_file(arq, bbox=tuple(bbox))
    return g if g.crs else g.set_crs(4326)


def car_vizinhos(bbox, uf: str, excluir: str | None = None, limite=500) -> gpd.GeoDataFrame:
    try:
        gdf = _car_vizinhos_online(bbox, uf, limite)
    except FonteIndisponivel:
        gdf = car_local(bbox=bbox)
        if gdf is None:
            raise
        gdf.attrs["da_copia"] = True
    if excluir and not gdf.empty:
        gdf = gdf[gdf["cod_imovel"] != excluir]
    return gdf


def _car_vizinhos_online(bbox, uf: str, limite=500) -> gpd.GeoDataFrame:
    minx, miny, maxx, maxy = bbox
    r = _get(CAR_WFS, {
        "service": "WFS", "version": "2.0.0", "request": "GetFeature",
        "typeNames": f"sicar:sicar_imoveis_{uf.lower()}", "outputFormat": "application/json",
        "count": limite,
        "CQL_FILTER": f"BBOX(geo_area_imovel,{minx},{miny},{maxx},{maxy},'CRS:84')",
    })
    return _gdf(r.json())


# ---------------------------------------------------------------- PRODES
PRODES_BIOMAS = {
    "Mata Atlântica": ("prodes-mata-atlantica-nb", "yearly_deforestation"),
    "Cerrado": ("prodes-cerrado-nb", "yearly_deforestation"),
    "Amazônia": ("prodes-legal-amz", "yearly_deforestation"),
    "Caatinga": ("prodes-caatinga-nb", "yearly_deforestation"),
    "Pantanal": ("prodes-pantanal-nb", "yearly_deforestation"),
    "Pampa": ("prodes-pampa-nb", "yearly_deforestation"),
}


def _copia_prodes() -> str:
    import os
    pasta = os.path.dirname(os.path.normpath(os.environ.get("GEOAGRO_CACHE_CAR", "/mnt/project-files/geoagro/cache_car")))
    return os.environ.get("GEOAGRO_PRODES_LOCAL", os.path.join(pasta, "cache_prodes", "prodes_oeste_sp.gpkg"))


def _copia_prodes_cobre(bbox) -> bool:
    import os
    from shapely.geometry import box
    arq = _copia_prodes()
    if not os.path.exists(arq):
        return False
    try:
        import pyogrio
        cobre = (pyogrio.read_info(arq).get("layer_metadata") or {}).get("cobertura")
        return bool(cobre) and box(*map(float, cobre.split(","))).contains(box(*bbox))
    except Exception:  # noqa: BLE001
        return False


def prodes_local(bbox) -> gpd.GeoDataFrame | None:
    """PRODES da cópia guardada da região (Oeste Paulista). None se a caixa sai da cópia."""
    import os
    from shapely.geometry import box
    arq = _copia_prodes()
    if not os.path.exists(arq):
        return None
    import pyogrio
    info = pyogrio.read_info(arq, force_total_bounds=True)
    cobre = (info.get("layer_metadata") or {}).get("cobertura")
    caixa = tuple(float(v) for v in cobre.split(",")) if cobre else tuple(info["total_bounds"])
    if not box(*caixa).contains(box(*bbox)):
        return None
    g = gpd.read_file(arq, bbox=tuple(bbox))
    if g.crs is None:
        g = g.set_crs(4326)
    g.attrs["data_copia"] = (info.get("layer_metadata") or {}).get("baixado_em", "")
    return g


def prodes(bbox, biomas=("Mata Atlântica", "Cerrado")) -> gpd.GeoDataFrame:
    """Polígonos de desmatamento anual do PRODES (INPE) na caixa do imóvel.

    Se o INPE não responde, usa a cópia guardada da região (atributo attrs["da_copia"])."""
    rapido = _copia_prodes_cobre(bbox)  # com a cópia guardada, não vale esperar o INPE travado
    try:
        return _prodes_online(bbox, biomas, rapido)
    except FonteIndisponivel:
        g = prodes_local(bbox)
        if g is None:
            raise
        g.attrs["da_copia"] = True
        return g


def _prodes_online(bbox, biomas, rapido=False) -> gpd.GeoDataFrame:
    minx, miny, maxx, maxy = bbox
    partes = []
    for bioma in biomas:
        ws, camada = PRODES_BIOMAS[bioma]
        r = _get(PRODES_WFS.format(ws=ws), {
            "service": "WFS", "version": "2.0.0", "request": "GetFeature",
            "typeNames": f"{ws}:{camada}", "outputFormat": "application/json",
            "bbox": f"{miny},{minx},{maxy},{maxx},urn:ogc:def:crs:EPSG::4326",
        }, timeout=25 if rapido else 45, tentativas=1 if rapido else 2)  # INPE às vezes trava: melhor marcar "não consultado" que esperar 12 min
        g = _gdf(r.json())
        if not g.empty:
            g["bioma"] = bioma
            partes.append(g)
    if not partes:
        return _gdf({})
    return gpd.GeoDataFrame(
        __import__("pandas").concat(partes, ignore_index=True), crs=4326)


DETER_WFS = "https://terrabrasilis.dpi.inpe.br/geoserver/deter-cerrado-nb/ows"


def deter(bbox) -> gpd.GeoDataFrame:
    """Alertas DETER Cerrado (INPE, quase diários) na caixa. Mata Atlântica não tem DETER."""
    minx, miny, maxx, maxy = bbox
    r = _get(DETER_WFS, {
        "service": "WFS", "version": "2.0.0", "request": "GetFeature",
        "typeNames": "deter-cerrado-nb:deter_cerrado", "outputFormat": "application/json",
        "bbox": f"{miny},{minx},{maxy},{maxx},urn:ogc:def:crs:EPSG::4326",
    }, timeout=45, tentativas=2)
    return _gdf(r.json())


# ---------------------------------------------------------------- Ibama (ArcGIS)
CAMADAS_RESTRICAO = {
    "Embargo Ibama": "adm_embargos_ibama_a",
    "Embargo ICMBio": "adm_embargo_icmbio_a",
    "Unidade de conservação federal": "lim_unidade_conservacao_a",
    "Unidade de conservação estadual": "lim_unidade_conservacao_est_a",
    "Terra indígena": "lim_terra_indigena_a",
    "Assentamento INCRA": "assentamentos_incra",
    "Floresta pública": "lim_floresta_publica_a",
}
_layer_cache: dict[str, int] = {}


def _layer_id(svc: str) -> int:
    if svc not in _layer_cache:
        d = _get(IBAMA.format(svc=svc), {"f": "json"}).json()
        _layer_cache[svc] = d["layers"][0]["id"]
    return _layer_cache[svc]


def arcgis(svc: str, bbox, campos="*") -> gpd.GeoDataFrame:
    url = IBAMA.format(svc=svc) + f"/{_layer_id(svc)}/query"
    minx, miny, maxx, maxy = bbox
    r = _get(url, {
        "where": "1=1", "geometry": f"{minx},{miny},{maxx},{maxy}",
        "geometryType": "esriGeometryEnvelope", "inSR": 4326,
        "spatialRel": "esriSpatialRelIntersects", "outFields": campos,
        "outSR": 4326, "f": "geojson", "resultRecordCount": 2000,
    })
    return _gdf(r.json())


def rios(bbox) -> gpd.GeoDataFrame:
    return arcgis("hid_trecho_drenagem_l", bbox, campos="objectid")


# ---------------------------------------------------------------- Sentinel-2
@dataclass
class Cena:
    id: str
    data: str
    nuvens: float
    visual: str  # COG RGB
    red: str
    nir: str


def sentinel_recente(bbox, dias=120, max_nuvens=20) -> Cena | None:
    import datetime as dt
    fim = dt.date.today()
    ini = fim - dt.timedelta(days=dias)
    corpo = {
        "collections": ["sentinel-2-l2a"], "bbox": list(bbox),
        "datetime": f"{ini}T00:00:00Z/{fim}T23:59:59Z",
        "query": {"eo:cloud_cover": {"lt": max_nuvens}},
        "sortby": [{"field": "properties.eo:cloud_cover", "direction": "asc"}],
        "limit": 20,
    }
    try:
        r = SESSAO.post(f"{STAC}/search", json=corpo, timeout=60)
        r.raise_for_status()
    except requests.RequestException as e:
        raise FonteIndisponivel(f"Sentinel-2: {e}") from e
    feats = r.json().get("features", [])
    # a cena precisa cobrir o imóvel inteiro
    from shapely.geometry import box
    alvo = box(*bbox)
    feats = [f for f in feats if shape(f["geometry"]).contains(alvo)]
    if not feats:
        return None
    # prefere a mais recente com até 5% de nuvem; senão, a de menos nuvem
    limpas = [f for f in feats if f["properties"]["eo:cloud_cover"] <= 5]
    f = max(limpas, key=_ts) if limpas else min(feats, key=lambda f: f["properties"]["eo:cloud_cover"])
    a = f["assets"]
    return Cena(f["id"], f["properties"]["datetime"][:10], f["properties"]["eo:cloud_cover"],
                a["visual"]["href"], a["red"]["href"], a["nir"]["href"])


def _ts(f):
    import datetime as dt
    return dt.datetime.fromisoformat(f["properties"]["datetime"].replace("Z", "+00:00")).timestamp()


# ---------------------------------------------------------------- Landsat (2008 x hoje)
PC_STAC = "https://planetarycomputer.microsoft.com/api/stac/v1"
PC_SAS = "https://planetarycomputer.microsoft.com/api/sas/v1/token/landsat-c2-l2"


@dataclass
class CenaLandsat:
    id: str
    data: str
    nuvens: float
    bandas: dict  # red, green, blue, nir08, qa_pixel -> href assinado


_token_cache: dict = {}


def _token_pc() -> str:
    """Senha temporária (válida ~1 h) para ler as imagens do Planetary Computer."""
    if "t" not in _token_cache:
        dados = _get(PC_SAS, timeout=30, tentativas=5).json()
        if "token" not in dados:
            raise FonteIndisponivel(f"Planetary Computer recusou a senha: {str(dados)[:80]}")
        _token_cache["t"] = dados["token"]
    return _token_cache["t"]


def landsat_seca(bbox, ano: int, plataformas=None, max_nuvens=10, perto_de: str | None = None) -> CenaLandsat | None:
    """Cena Landsat do auge da seca (jul-ago) do ano pedido, cobrindo o imóvel.

    Comparar sempre a mesma época evita confundir pasto seco com desmatamento.
    Em setembro as primeiras chuvas já esverdeiam o pasto em alguns anos, por isso fica de fora.
    `perto_de` (AAAA-MM-DD): escolhe a cena com dia do ano mais próximo dessa data.
    """
    if plataformas is None:
        plataformas = ["landsat-5"] if ano < 2012 else ["landsat-8", "landsat-9"]
    corpo = {
        "collections": ["landsat-c2-l2"], "bbox": list(bbox),
        "datetime": f"{ano}-07-01T00:00:00Z/{ano}-08-31T23:59:59Z",
        "query": {"eo:cloud_cover": {"lt": max_nuvens}, "platform": {"in": plataformas}},
        "limit": 50,
    }
    try:
        r = SESSAO.post(f"{PC_STAC}/search", json=corpo, timeout=60)
        r.raise_for_status()
        token = _token_pc()
    except (requests.RequestException, KeyError, ValueError) as e:
        raise FonteIndisponivel(f"Landsat {ano}: {e}") from e
    from shapely.geometry import box
    alvo = box(*bbox)
    feats = [f for f in r.json().get("features", []) if shape(f["geometry"]).contains(alvo)]
    if not feats:
        return None
    if perto_de:
        import datetime as dt
        alvo_doy = dt.date.fromisoformat(perto_de).timetuple().tm_yday

        def dist(f):
            doy = dt.date.fromisoformat(f["properties"]["datetime"][:10]).timetuple().tm_yday
            return (f["properties"]["eo:cloud_cover"] > 5, abs(doy - alvo_doy))
        f = min(feats, key=dist)
    else:
        f = min(feats, key=lambda f: (f["properties"]["eo:cloud_cover"], -_ts(f)))
    a = f["assets"]
    bandas = {k: f"{a[k]['href']}?{token}" for k in ("red", "green", "blue", "nir08", "qa_pixel")}
    return CenaLandsat(f["id"], f["properties"]["datetime"][:10], f["properties"]["eo:cloud_cover"], bandas)
