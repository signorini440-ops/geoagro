"""Dados do escritório que usa o GeoAgro (consultoria e responsável técnico).

Vão no cabeçalho e na assinatura do rascunho do PRADA. Em branco = só GeoAgro.
Arquivo: GEOAGRO_CONFIG (padrão: ao lado da pasta do cache do CAR, config.json).
"""
from __future__ import annotations

import json
import os

CAMPOS = {
    "consultoria": "Nome da consultoria",
    "responsavel": "Responsável técnico",
    "registro": "Registro no conselho (CREA/CRBio)",
    "contato": "Telefone ou e-mail",
}


def arquivo() -> str:
    pasta = os.path.dirname(os.path.normpath(os.environ.get("GEOAGRO_CACHE_CAR",
                                                            "/mnt/project-files/geoagro/cache_car")))
    return os.environ.get("GEOAGRO_CONFIG", os.path.join(pasta, "config.json"))


def ler() -> dict:
    try:
        with open(arquivo(), encoding="utf-8") as f:
            c = json.load(f)
    except (OSError, ValueError):
        c = {}
    return {k: str(c.get(k, ""))[:120] for k in CAMPOS}


def gravar(dados: dict):
    c = {k: str(dados.get(k, "")).strip()[:120] for k in CAMPOS}
    arq = arquivo()
    os.makedirs(os.path.dirname(arq) or ".", exist_ok=True)
    with open(arq + ".novo", "w", encoding="utf-8") as f:
        json.dump(c, f, ensure_ascii=False, indent=1)
    os.replace(arq + ".novo", arq)
    return c
