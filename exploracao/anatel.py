"""Confere se a base de reclamacoes da Anatel serve: colunas, periodo e valores."""
import zipfile
import pandas as pd
import requests

URL = "https://www.anatel.gov.br/dadosabertos/paineis_de_dados/consumidor/consumidor_reclamacoes.zip"

with requests.get(URL, stream=True, timeout=600, headers={"User-Agent": "Mozilla/5.0 (projeto academico)"}) as r:
    print("HTTP", r.status_code, r.headers.get("content-type"), r.headers.get("content-length"))
    r.raise_for_status()
    with open("anatel.zip", "wb") as f:
        for bloco in r.iter_content(1 << 20):
            f.write(bloco)

with zipfile.ZipFile("anatel.zip") as z:
    for info in z.infolist():
        print("ARQUIVO", info.filename, round(info.file_size / 1e6, 1), "MB")
        if info.filename.lower().endswith(".csv"):
            with z.open(info) as f:
                inicio = [f.readline() for _ in range(6)]
            for linha in inicio:
                print("  ", linha.decode("utf-8", "replace").rstrip()[:700])

# periodo coberto por cada arquivo
print("=== PERIODO ===")
with zipfile.ZipFile("anatel.zip") as z:
    for nome in z.namelist():
        if not nome.lower().endswith(".csv"):
            continue
        total = None
        with z.open(nome) as f:
            for parte in pd.read_csv(f, sep=";", encoding="utf-8-sig", dtype=str,
                                     usecols=["DataExtracao", "AnoMês", "SOLICITAÇÕES"], chunksize=500_000):
                parte["n"] = pd.to_numeric(parte["SOLICITAÇÕES"], errors="coerce")
                s = parte.groupby("AnoMês").agg(n=("n", "sum"), extracao=("DataExtracao", "max"))
                total = s if total is None else pd.concat([total, s]).groupby(level=0).agg({"n": "sum", "extracao": "max"})
        print(nome, total.index.min(), "a", total.index.max())
        print(total.to_string())
