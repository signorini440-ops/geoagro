"""Uso: python -m geoagro SP-3541406-XXXX [-o ficha.pdf] [--sem-imagem]"""
import argparse
import sys

from .ficha import gerar


def main(argv=None):
    ap = argparse.ArgumentParser(prog="geoagro", description="Gera a Ficha do Imóvel a partir do código do CAR")
    ap.add_argument("codigos", nargs="+", help="código(s) do CAR")
    ap.add_argument("-o", "--saida", default="saida", help="pasta de saída")
    ap.add_argument("--sem-imagem", action="store_true", help="não usa imagem de satélite")
    a = ap.parse_args(argv)
    import os
    os.makedirs(a.saida, exist_ok=True)
    falhas = 0
    for cod in a.codigos:
        base = os.path.join(a.saida, cod)
        try:
            r = gerar(cod, base + ".pdf", base + ".json", com_imagem=not a.sem_imagem)
            alertas = [c["nome"] for c in r.checagens if c["encontrados"]]
            print(f"OK {cod}: {r.area_calculada_ha:.1f} ha; alertas: {alertas or 'nenhum'}; avisos: {len(r.avisos)}")
            for aviso in r.avisos:
                print(f"   aviso: {aviso}")
            if r.comparacao_2008:
                c = r.comparacao_2008
                print(f"   2008 x hoje: densa {c['densa_antes_ha']:.1f} -> {c['densa_depois_ha']:.1f} ha; "
                      f"perda {c['perda_ha']:.1f} ha; ganho {c['ganho_ha']:.1f} ha; sem dado {c['sem_dado_pct']:.0f}%")
        except Exception as e:  # noqa: BLE001
            falhas += 1
            print(f"ERRO {cod}: {e}", file=sys.stderr)
    return 1 if falhas else 0


if __name__ == "__main__":
    sys.exit(main())
