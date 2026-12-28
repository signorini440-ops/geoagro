"""Dados do escritório que usa a Ficha Rural (consultoria e responsável técnico).

Vão no cabeçalho e na assinatura do rascunho do PRADA. Em branco = só Ficha Rural.
Arquivo: GEOAGRO_CONFIG (padrão: ao lado da pasta do cache do CAR, config.json).
"""
from __future__ import annotations

import json
import os
from . import CACHE_CAR_PADRAO

CAMPOS = {
    "consultoria": "Nome da consultoria",
    "responsavel": "Responsável técnico",
    "registro": "Registro no conselho (CREA/CRBio)",
    "contato": "Telefone ou e-mail",
}

# Córregos tirados do relevo: valor guardado -> texto da página
RELEVO = {"20": "Usar (padrão: córregos a partir de 20 ha de área que escoa)",
          "50": "Usar só os maiores (a partir de 50 ha)",
          "nao": "Não usar (só rios da base do Ibama)"}


def arquivo() -> str:
    pasta = os.path.dirname(os.path.normpath(os.environ.get("GEOAGRO_CACHE_CAR",
                                                            CACHE_CAR_PADRAO)))
    return os.environ.get("GEOAGRO_CONFIG", os.path.join(pasta, "config.json"))


def ler() -> dict:
    try:
        with open(arquivo(), encoding="utf-8") as f:
            c = json.load(f)
    except (OSError, ValueError):
        c = {}
    r = {k: str(c.get(k, ""))[:120] for k in CAMPOS}
    r["relevo"] = c.get("relevo") if c.get("relevo") in RELEVO else "20"
    return r


def gravar(dados: dict):
    c = {k: str(dados.get(k, "")).strip()[:120] for k in CAMPOS}
    c["relevo"] = dados.get("relevo") if dados.get("relevo") in RELEVO else "20"
    arq = arquivo()
    os.makedirs(os.path.dirname(arq) or ".", exist_ok=True)
    with open(arq + ".novo", "w", encoding="utf-8") as f:
        json.dump(c, f, ensure_ascii=False, indent=1)
    os.replace(arq + ".novo", arq)
    return c


def limite_relevo():
    """Área mínima (ha) para marcar córrego pelo relevo, ou None para não usar."""
    v = ler()["relevo"]
    return None if v == "nao" else float(v)
