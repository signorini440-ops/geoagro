"""Rascunho do PRADA: APP de rio e Reserva Legal a recompor, para o profissional revisar.

Regras usadas (Lei 12.651/2012, Código Florestal), de forma simplificada:
- APP de rio em área rural consolidada (uso já existente em 22/07/2008, art. 61-A):
  faixa a recompor conforme o tamanho do imóvel em módulos fiscais (MF):
  até 1 MF = 5 m; 1 a 2 MF = 8 m; 2 a 4 MF = 15 m; 4 a 10 MF = 20 m (rio até 10 m de largura);
  acima de 10 MF = 30 m (mínimo da regra da metade da largura do rio).
- Onde a mata existia em 2008 e foi tirada depois, vale a APP cheia de 30 m (art. 4º, rio até 10 m).
- Reserva Legal: 20% da área (fora da Amazônia, art. 12). Imóvel de até 4 MF: basta a vegetação
  nativa que existia em 22/07/2008 (art. 67). A APP pode entrar no cálculo da RL (art. 15).
O que não entra: nascentes, lagos, veredas, topo de morro, rios mais largos que 10 m.
"""
from __future__ import annotations

import geopandas as gpd
import numpy as np
from rasterio.features import geometry_mask

from .analise import ALBERS_BR
from .usosolo import NATIVA

APP_CHEIA_M = 30.0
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


def _faixa(imovel_m, rios_m, largura):
    if rios_m is None or rios_m.empty or largura <= 0:
        return None
    g = rios_m.buffer(largura).union_all().intersection(imovel_m)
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
             transform, crs) -> dict:
    imovel_m = imovel.to_crs(ALBERS_BR).union_all()
    area_ha = imovel_m.area / 10_000
    rios_m = rios.to_crs(ALBERS_BR) if rios is not None and not rios.empty else None
    larg = faixa_app_consolidada(modulos)
    cons = _faixa(imovel_m, rios_m, larg)
    cheia = _faixa(imovel_m, rios_m, APP_CHEIA_M)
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
        "_mapa": (nat_d, px_app, sug),
    }
