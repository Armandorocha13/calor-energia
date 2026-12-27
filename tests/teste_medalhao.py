"""Roda silver e gold com arquivos ficticios."""
import os
import sys
import tempfile
import zipfile
from pathlib import Path

tmp = Path(tempfile.mkdtemp())
os.environ.update(PASTA_DADOS=str(tmp / "d"), PASTA_SAIDA=str(tmp / "s"))
os.environ.pop("OCI_NAMESPACE", None)
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import numpy as np
import pandas as pd

import medalhao as m

raw = tmp / "d" / "raw"
raw.mkdir(parents=True)
dias = pd.date_range("2019-01-01", "2020-12-31")
rng = np.random.default_rng(0)
linhas = [f"{r};{r};{d:%Y-%m-%d};{10000 + rng.integers(0, 900)}" for d in dias for r in ("N", "NE", "S", "SE")]
(raw / "ons_carga_2019.csv").write_text(
    "id_subsistema;nom_subsistema;din_instante;val_cargaenergiamwmed\n" + "\n".join(linhas))
with zipfile.ZipFile(raw / "inmet_2019.zip", "w") as z:
    for uf, cidade in m.t.UFS.items():
        txt = ["REGIAO:;X"] * 8 + ["Data;Hora UTC;PRECIPITAÇÃO TOTAL, HORÁRIO (mm);TEMPERATURA DO AR - BULBO SECO, HORARIA (°C);"]
        for d in dias:
            base = 24 + 6 * rng.random()
            txt += [f"{d:%Y/%m/%d};{h:02d}00 UTC;0,2;{base:.1f};".replace(".", ",") for h in range(20)]
            txt += [f"{d:%Y/%m/%d};2300 UTC;-9999;-9999;"]
        z.writestr(f"2019/INMET_X_{uf}_A000_{cidade}_01-01-2019_A_31-12-2019.CSV", "\n".join(txt).encode("latin-1"))
cab = "\ufeffSOLICITAÇÕES;AnoMês;UF;TipoAtendimento;Serviço;Assunto;Problema\n"
with zipfile.ZipFile(raw / "anatel_reclamacoes.zip", "w") as z:
    for nome, meses in (("reclamacoes.csv", pd.period_range("2018-01", "2020-05", freq="M")),
                        ("reclamacoes_contexto.csv", pd.period_range("2020-01", "2020-12", freq="M"))):
        corpo = [f"{rng.integers(1, 50)};{mes};{uf};Reclamação;SMP;Qualidade;Sem sinal"
                 for uf in m.t.UFS for mes in meses]
        z.writestr(f"x/{nome}", (cab + "\n".join(corpo) + "\n").encode("utf-8"))

m.main()
g = tmp / "s" / "medalhao" / "gold"
diaria = pd.read_csv(g / "energia_diaria.csv")
assert len(diaria) == len(dias) * 4 and diaria["temp_media"].between(24, 30).all()
tel = pd.read_csv(g / "telecom_mensal.csv")
assert not tel.duplicated(["uf", "mes"]).any() and len(tel) == 27 * 36
print("TESTE MEDALHAO OK")
