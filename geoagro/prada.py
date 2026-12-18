"""Rascunho do PRADA: APP de rio e Reserva Legal a recompor, para o profissional revisar.

Regras usadas (Lei 12.651/2012, Código Florestal), de forma simplificada:
- APP de rio em área rural consolidada (uso já existente em 22/07/2008, art. 61-A):
  faixa a recompor conforme o tamanho do imóvel em módulos fiscais (MF):
  até 1 MF = 5 m; 1 a 2 MF = 8 m; 2 a 4 MF = 15 m; 4 a 10 MF = 20 m (rio até 10 m de largura);
  acima de 10 MF = 30 m (mínimo da regra da metade da largura do rio).
- Onde a mata existia em 2008 e foi tirada depois, vale a APP cheia de 30 m (art. 4º, rio até 10 m).
- Reserva Legal: 20% da área (fora da Amazônia, art. 12). Imóvel de até 4 MF: basta a vegetação
  nativa que existia em 22/07/2008 (art. 67). A APP pode entrar no cálculo da RL (art. 15).
Nascentes: raio de 15 m (consolidada) ou 50 m (mata tirada depois de 2008); são estimadas pelas pontas
de rio da base do Ibama. Lagos e represas: só avisa a área de água (MapBiomas) para conferir.
O que não entra: veredas, topo de morro, rios mais largos que 10 m.
"""
from __future__ import annotations

import geopandas as gpd
import numpy as np
from rasterio.features import geometry_mask

from .analise import ALBERS_BR
from .usosolo import NATIVA

APP_CHEIA_M = 30.0
NASCENTE_CONS_M = 15.0   # art. 61-A §5º federal; art. 14 §6º Lei SP 15.684/2015
NASCENTE_CHEIA_M = 50.0  # art. 4º IV
AGUA = 33
RL_PCT = 0.20
# classes que não se recompõem com mata: água, área urbana, mineração
NAO_RECOMPOE = {24, 30, 33, 31, 25}


def faixa_app_consolidada(modulos: float) -> float:
    if modulos <= 1:
        return 5.0
    if modulos <= 2:
        return 8.0
    if modulos <= 4:
        return 15.0
    if modulos <= 10:
        return 20.0
    return 30.0


def nascentes(rios_m: gpd.GeoDataFrame | None, imovel_m):
    """Pontas de rio que não encostam em outro trecho: aproximação das nascentes."""
    from collections import Counter
    from shapely.geometry import MultiPoint
    if rios_m is None or rios_m.empty:
        return []
    pontas = Counter()
    for g in rios_m.geometry:
        for parte in getattr(g, "geoms", [g]):
            c = list(parte.coords)
            if len(c) >= 2:
                pontas[(round(c[0][0], 1), round(c[0][1], 1))] += 1
                pontas[(round(c[-1][0], 1), round(c[-1][1], 1))] += 1
    from shapely.geometry import Point
    pts = [Point(xy) for xy, n in pontas.items() if n == 1]
    return [p for p in pts if imovel_m.contains(p)] if pts else []


def _faixa(imovel_m, rios_m, largura, pontos=(), raio=0.0):
    from shapely.ops import unary_union
    partes = []
    if rios_m is not None and not rios_m.empty and largura > 0:
        partes.append(rios_m.buffer(largura).union_all())
    partes += [p.buffer(raio) for p in pontos] if raio > 0 else []
    if not partes:
        return None
    g = unary_union(partes).intersection(imovel_m)
    return None if g.is_empty else g


def _mascara(geom_m, shape, transform, crs):
    if geom_m is None:
        return np.zeros(shape, bool)
    g = gpd.GeoSeries([geom_m], crs=ALBERS_BR).to_crs(crs).iloc[0]
    return geometry_mask([g], out_shape=shape, transform=transform, invert=True, all_touched=True)


def _dilatar(m: np.ndarray) -> np.ndarray:
    d = m.copy()
    d[1:, :] |= m[:-1, :]
    d[:-1, :] |= m[1:, :]
    d[:, 1:] |= m[:, :-1]
    d[:, :-1] |= m[:, 1:]
    return d


def sugerir_rl(candidatos: np.ndarray, nativa: np.ndarray, n_pixels: int) -> np.ndarray:
    """Escolhe os pixels de uso mais perto da mata existente (forma corredores), até n_pixels."""
    escolha = np.zeros_like(candidatos)
    if n_pixels <= 0 or not candidatos.any():
        return escolha
    frente = nativa.copy()
    if not frente.any():
        frente = np.zeros_like(nativa)
        frente[np.unravel_index(np.argmax(candidatos), candidatos.shape)] = True
    while escolha.sum() < n_pixels:
        anel = _dilatar(frente) & candidatos & ~escolha
        if not anel.any():
            break
        idx = np.flatnonzero(anel)
        falta = n_pixels - int(escolha.sum())
        escolha.flat[idx[:falta]] = True
        frente = frente | anel
    return escolha


def analisar(imovel: gpd.GeoDataFrame, rios: gpd.GeoDataFrame | None, modulos: float,
             antes: np.ndarray, depois: np.ndarray, dentro: np.ndarray, px_ha: float,
             transform, crs, corregos: dict | None = None) -> dict:
    """`corregos`: saída de drenagem.corregos_imovel (córregos e nascentes prováveis pelo relevo)."""
    imovel_m = imovel.to_crs(ALBERS_BR).union_all()
    area_ha = imovel_m.area / 10_000
    rios_m = rios.to_crs(ALBERS_BR) if rios is not None and not rios.empty else None
    larg = faixa_app_consolidada(modulos)
    so_ibama = _faixa(imovel_m, rios_m, APP_CHEIA_M, nascentes(rios_m, imovel_m), NASCENTE_CHEIA_M)
    if corregos is not None and not corregos["linhas"].empty:
        # relevo cobre os rios da base e acrescenta os córregos pequenos; as nascentes
        # passam a ser as cabeceiras do relevo (as pontas da base são cortes de mapa)
        rel = corregos["linhas"].to_crs(ALBERS_BR)
        rios_m = rel if rios_m is None else gpd.GeoDataFrame(
            geometry=list(rios_m.geometry) + list(rel.geometry), crs=ALBERS_BR)
        nasc = [p for p in corregos["nascentes"].to_crs(ALBERS_BR).geometry if imovel_m.contains(p)]
    else:
        nasc = nascentes(rios_m, imovel_m)
    cons = _faixa(imovel_m, rios_m, larg, nasc, NASCENTE_CONS_M)
    cheia = _faixa(imovel_m, rios_m, APP_CHEIA_M, nasc, NASCENTE_CHEIA_M)
    anel = cheia.difference(cons) if cheia is not None and cons is not None else None

    nat_a = np.isin(antes, list(NATIVA)) & dentro
    nat_d = np.isin(depois, list(NATIVA)) & dentro
    recompoe = dentro & (depois > 0) & ~nat_d & ~np.isin(depois, list(NAO_RECOMPOE))
    perdida = nat_a & recompoe

    def parte(geom, criterio):
        """Área (vetor, exata) x fração dos pixels tocados que atendem o critério."""
        if geom is None or geom.is_empty:
            return 0.0, 0.0, np.zeros(dentro.shape, bool)
        m = _mascara(geom, dentro.shape, transform, crs) & dentro & (depois > 0)
        a = geom.area / 10_000
        if not m.any():
            return a, 0.0, m
        return a, a * float((criterio & m).sum()) / float(m.sum()), m & criterio

    app_cons_ha, rec_cons_ha, px_cons = parte(cons, recompoe)
    _, rec_anel_ha, px_anel = parte(anel, perdida)
    app_ha = (cheia.area / 10_000) if cheia is not None else 0.0
    nativa_app_ha = 0.0
    if cheia is not None:
        m = _mascara(cheia, dentro.shape, transform, crs) & dentro & (depois > 0)
        if m.any():
            nativa_app_ha = app_ha * float((nat_d & m).sum()) / float(m.sum())

    nat_hoje_ha = float(nat_d.sum() * px_ha)
    nat_2008_ha = float(nat_a.sum() * px_ha)
    meta_rl = RL_PCT * area_ha
    if modulos <= 4:
        meta_rl = min(meta_rl, nat_2008_ha)
    # a mata que for plantada na APP também conta para a RL (art. 15)
    deficit_rl = max(0.0, meta_rl - nat_hoje_ha - rec_cons_ha - rec_anel_ha)

    px_app = px_cons | px_anel
    cand = recompoe & ~px_app
    sug = sugerir_rl(cand, nat_d | px_app, int(round(deficit_rl / px_ha)))
    return {
        "modulos": modulos, "faixa_app_m": larg, "area_ha": area_ha,
        "app_ha": app_ha, "app_consolidada_ha": app_cons_ha, "nativa_app_ha": nativa_app_ha,
        "app_recompor_consolidada_ha": rec_cons_ha, "app_recompor_pos2008_ha": rec_anel_ha,
        "app_recompor_ha": rec_cons_ha + rec_anel_ha,
        "nativa_2008_ha": nat_2008_ha, "nativa_hoje_ha": nat_hoje_ha,
        "rl_meta_ha": meta_rl, "rl_deficit_ha": deficit_rl,
        "rl_sugerida_ha": float(sug.sum() * px_ha),
        "tem_rios": cheia is not None,
        "nascentes": len(nasc),
        "usa_relevo": corregos is not None and not corregos["linhas"].empty,
        "app_relevo_ha": max(0.0, app_ha - (so_ibama.area / 10_000 if so_ibama is not None else 0.0))
        if corregos is not None and not corregos["linhas"].empty else 0.0,
        "agua_ha": float((dentro & (depois == AGUA)).sum() * px_ha),
        "_mapa": (nat_d, px_app, sug),
    }
