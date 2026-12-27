"""Gera arquivos ficticios no formato ONS/INMET e confere se o pipeline recupera o efeito."""
import os
import sys
import tempfile
import zipfile
from pathlib import Path

tmp = Path(tempfile.mkdtemp())
os.environ.update(ANO_INICIAL="2022", ANO_FINAL="2023", PASTA_DADOS=str(tmp / "d"), PASTA_SAIDA=str(tmp / "s"))
os.environ.pop("OCI_NAMESPACE", None)
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np
import pandas as pd

import pipeline as p

rng = np.random.default_rng(1)
landing = tmp / "d" / "landing"
landing.mkdir(parents=True)
for ano in (2022, 2023):
    dias = pd.date_range(f"{ano}-01-01", f"{ano}-12-31")
    temp = 24 + 4 * np.sin(np.arange(len(dias)) / 58) + rng.normal(0, 2, len(dias))
    ons = []
    for r in ("N", "NE", "S", "SE"):
        carga = 10000 + 300 * np.maximum(temp - 24, 0) + rng.normal(0, 50, len(dias))
        ons.append(pd.DataFrame({"id_subsistema": r, "nom_subsistema": r, "din_instante": dias,
                                 "val_cargaenergiamwmed": carga}))
    pd.concat(ons).to_csv(landing / f"ons_carga_{ano}.csv", sep=";", index=False)
    with zipfile.ZipFile(landing / f"inmet_{ano}.zip", "w") as z:
        for uf, (_, cidade, _) in p.CAPITAIS.items():
            linhas = ["REGIAO:;X"] * 8 + ["Data;Hora UTC;TEMPERATURA DO AR - BULBO SECO, HORARIA (°C);"]
            for d, t in zip(dias, temp):
                linhas += [f"{d:%Y/%m/%d};{h:02d}00 UTC;{t:.1f};".replace(".", ",") for h in range(24)]
            z.writestr(f"{ano}/INMET_X_{uf}_A000_{cidade}_01-01-{ano}_A_31-12-{ano}.CSV",
                       "\n".join(linhas).encode("latin-1"))

p.main()
res = pd.read_csv(tmp / "s" / "resultados.csv")
assert len(res) == 4
assert res["mw_por_grau_acima"].between(285, 315).all(), res
assert res["limiar_c"].between(23, 25).all(), res
print("TESTE OK")
