"""Gera o painel.html a partir dos numeros da camada gold."""
import json
import sys
from pathlib import Path

AQUI = Path(__file__).resolve().parent


def montar(dados, destino):
    mapa = json.loads((AQUI / "mapa.json").read_text(encoding="utf-8"))
    html = (AQUI / "modelo.html").read_text(encoding="utf-8")
    for marca, valor in (("/*DADOS*/null", dados), ("/*MAPA*/null", mapa)):
        html = html.replace(marca, json.dumps(valor, ensure_ascii=False, default=float).replace("</", "<\\/"))
    Path(destino).write_text(html, encoding="utf-8")


if __name__ == "__main__":
    montar(json.loads(Path(sys.argv[1]).read_text(encoding="utf-8")), sys.argv[2])
