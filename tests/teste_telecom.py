"""Confere a leitura e o modelo de telecom com dados ficticios."""
import io
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import numpy as np
import pandas as pd

import telecom as t

csv = ("\ufeffSOLICITAÇÕES;AnoMês;UF;TipoAtendimento;Assunto;Problema\n"
       "3;2020-01;SP;Reclamação;Qualidade e Funcionamento;Interrupção do serviço\n"
       "2;2020-01;SP;Reclamação;Cobrança;Valor indevido\n"
       "9;2020-01;SP;Pedido de Informação;Outros;Interrupção do serviço\n")
total, cat = t.ler_reclamacoes(io.BytesIO(csv.encode("utf-8")))
assert total[["reclamacoes", "falhas"]].values.tolist() == [[5, 3]], total

import zipfile

cab = "\ufeffSOLICITAÇÕES;AnoMês;UF;TipoAtendimento;Assunto;Problema\n"
linha = "{};{};SP;Reclamação;Qualidade, Funcionamento e Reparo;Sem sinal\n"
buf = io.BytesIO()
with zipfile.ZipFile(buf, "w") as z:
    z.writestr("x/reclamacoes.csv", (cab + linha.format(1, "2019-12") + linha.format(7, "2020-01")).encode("utf-8"))
    z.writestr("x/reclamacoes_contexto.csv", (cab + linha.format(4, "2020-01")).encode("utf-8"))
with zipfile.ZipFile(buf) as z:
    junto, _ = t.ler_bases(z)
assert junto[["mes", "falhas"]].values.tolist() == [["2019-12", 1], ["2020-01", 4]], junto

linhas = ["X:;Y"] * 8 + ["Data;Hora UTC;PRECIPITAÇÃO TOTAL, HORÁRIO (mm);TEMPERATURA DO AR - BULBO SECO, HORARIA (°C);"]
linhas += [f"2020/01/01;{h:02d}00 UTC;1,5;{20 + h % 10},0;" for h in range(24)]
dia = t.ler_estacao("\n".join(linhas).encode("latin-1"))
assert dia["chuva"].iloc[0] == 36 and dia["temp_max"].iloc[0] == 29, dia

rng = np.random.default_rng(0)
x = rng.normal(size=5000)
y = (rng.random(5000) < 1 / (1 + np.exp(1 - 0.7 * x))).astype(float)
coef, _ = t.regressao_logistica(np.column_stack([np.ones(5000), x]), y)
assert abs(coef[1] - 0.7) < 0.1, coef
print("TESTE TELECOM OK")
