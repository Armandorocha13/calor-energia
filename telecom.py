"""Clima x falhas de telecom: reclamacoes da Anatel + temperatura e chuva do INMET, por estado e mes."""
import io
import logging
import shutil
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd

import pipeline as p

URL_ANATEL = ("https://www.anatel.gov.br/dadosabertos/paineis_de_dados/consumidor/"
              "consumidor_reclamacoes.zip")
UFS = {**{uf: c[1] for uf, c in p.CAPITAIS.items()}, "RR": "BOA VISTA"}
TERMOS_FALHA = "INTERRUP|LENTID|SEM SINAL|QUEDA|REPARO|NAO FUNCIONA|INDISPONI"

log = logging.getLogger("telecom")


def ler_estacao(bruto):
    """Temperatura maxima e chuva total por dia de uma estacao."""
    linhas = bruto.decode("latin-1").splitlines()
    inicio = next(i for i, l in enumerate(linhas[:20])
                  if p.sem_acento(l).startswith("DATA") and "HORA" in p.sem_acento(l))
    df = pd.read_csv(io.StringIO("\n".join(linhas[inicio:])), sep=";", dtype=str)
    nomes = {c: p.sem_acento(c) for c in df.columns}
    col_data = next(c for c, n in nomes.items() if n.startswith("DATA"))
    col_temp = next(c for c, n in nomes.items() if "BULBO SECO" in n)
    col_chuva = next(c for c, n in nomes.items() if n.startswith("PRECIPITA"))

    def numero(col):
        return pd.to_numeric(df[col].str.replace(",", "."), errors="coerce")

    temp, chuva = numero(col_temp), numero(col_chuva)
    out = pd.DataFrame({
        "data": pd.to_datetime(df[col_data].str.replace("/", "-"), format="%Y-%m-%d", errors="coerce"),
        "temp": temp.where(temp.between(-15, 50)),
        "chuva": chuva.where(chuva.between(0, 200)),
    }).dropna(subset=["data"])
    dia = out.groupby("data").agg(temp_max=("temp", "max"), horas_temp=("temp", "count"),
                                  chuva=("chuva", "sum"), horas_chuva=("chuva", "count"))
    dia.loc[dia["horas_temp"] < 18, "temp_max"] = np.nan
    dia.loc[dia["horas_chuva"] < 18, "chuva"] = np.nan
    return dia[["temp_max", "chuva"]].reset_index()


def ler_clima(caminho_zip):
    partes = []
    with zipfile.ZipFile(caminho_zip) as z:
        for nome in z.namelist():
            campos = Path(nome).name.split("_")
            if not nome.upper().endswith(".CSV") or len(campos) < 6:
                continue
            uf, estacao = campos[2].upper(), p.sem_acento(campos[4])
            if uf in UFS and estacao.startswith(UFS[uf]):
                partes.append(ler_estacao(z.read(nome)).assign(uf=uf))
    return pd.concat(partes).groupby(["uf", "data"], as_index=False)[["temp_max", "chuva"]].mean()


def clima_mensal(diario):
    """Dias muito quentes (acima do percentil 90 do proprio estado) e de chuva forte por mes."""
    df = diario.copy()
    p90 = df.groupby("uf")["temp_max"].transform(lambda s: s.quantile(0.9))
    df["quente"] = (df["temp_max"] > p90).astype(float).where(df["temp_max"].notna())
    df["chuva_forte"] = (df["chuva"] >= 30).astype(float).where(df["chuva"].notna())
    df["mes"] = df["data"].dt.to_period("M").astype(str)
    m = df.groupby(["uf", "mes"]).agg(prop_quente=("quente", "mean"), prop_chuva_forte=("chuva_forte", "mean"),
                                      chuva_media=("chuva", "mean"), dias=("temp_max", "count")).reset_index()
    return m[m["dias"] >= 20].dropna()


def ler_reclamacoes(arquivo):
    """Le o CSV em partes e conta, por estado e mes, as reclamacoes de falha."""
    somas, categorias = [], []
    colunas = ["SOLICITAÇÕES", "AnoMês", "UF", "TipoAtendimento", "Assunto", "Problema"]
    for parte in pd.read_csv(arquivo, sep=";", encoding="utf-8-sig", usecols=colunas,
                             dtype=str, chunksize=500_000):
        parte = parte[parte["TipoAtendimento"].fillna("").map(p.sem_acento) == "RECLAMACAO"].copy()
        parte["n"] = pd.to_numeric(parte["SOLICITAÇÕES"], errors="coerce").fillna(0)
        chave = parte["Assunto"].fillna("") + " | " + parte["Problema"].fillna("")
        normal = {v: p.sem_acento(v) for v in chave.unique()}
        falha = chave.map(normal).str.contains(TERMOS_FALHA)
        parte["falha"] = parte["n"].where(falha, 0)
        somas.append(parte.groupby(["UF", "AnoMês"])[["n", "falha"]].sum())
        categorias.append(parte[falha].groupby(["Assunto", "Problema"])["n"].sum())
    total = pd.concat(somas).groupby(level=[0, 1]).sum().reset_index()
    total.columns = ["uf", "mes", "reclamacoes", "falhas"]
    cat = pd.concat(categorias).groupby(level=[0, 1]).sum().sort_values(ascending=False).reset_index()
    return total, cat


def ler_bases(z):
    """Junta os dois arquivos da Anatel sem contar em dobro os meses em comum.

    reclamacoes.csv vai de 2015 a mai/2020; reclamacoes_contexto.csv, de 2020 em diante.
    """
    totais, categorias = [], []
    for sufixo, inicio, fim in (("reclamacoes.csv", "0000-00", "2019-12"),
                                ("reclamacoes_contexto.csv", "2020-01", "9999-99")):
        alvo = next(n for n in z.namelist() if n.split("/")[-1] == sufixo)
        with z.open(alvo) as f:
            total, cat = ler_reclamacoes(f)
        totais.append(total[total["mes"].between(inicio, fim)])
        categorias.append(cat.assign(arquivo=sufixo))
    return pd.concat(totais, ignore_index=True), pd.concat(categorias, ignore_index=True)


def montar_base(falhas, clima):
    """Mes anormal: falhas 20% acima da mediana dos 12 meses anteriores do mesmo estado."""
    f = falhas.sort_values(["uf", "mes"]).copy()
    f["referencia"] = f.groupby("uf")["falhas"].transform(lambda s: s.shift(1).rolling(12).median())
    f = f.dropna(subset=["referencia"])
    f["anormal"] = (f["falhas"] > 1.2 * f["referencia"]).astype(int)
    base = f.merge(clima, on=["uf", "mes"])
    # anomalia: quanto o mes fugiu do normal daquele estado naquele mes do ano
    mes_do_ano = base["mes"].str[5:]
    for col in ("prop_quente", "prop_chuva_forte", "chuva_media"):
        base[col + "_anom"] = base[col] - base.groupby([base["uf"], mes_do_ano])[col].transform("mean")
    return base


def regressao_logistica(X, y, ridge=1e-6, passos=50):
    coef = np.zeros(X.shape[1])
    for _ in range(passos):
        prob = 1 / (1 + np.exp(-np.clip(X @ coef, -30, 30)))
        H = (X * (prob * (1 - prob))[:, None]).T @ X + ridge * np.eye(X.shape[1])
        coef += np.linalg.solve(H, X.T @ (y - prob) - ridge * coef)
    erro = np.sqrt(np.diag(np.linalg.inv(H)))
    return coef, erro


def modelar(base):
    nomes = ["prop_quente_anom", "prop_chuva_forte_anom", "chuva_media_anom"]
    Z = (base[nomes] - base[nomes].mean()) / base[nomes].std()
    X = np.column_stack([np.ones(len(base)), Z.to_numpy()])
    coef, erro = regressao_logistica(X, base["anormal"].to_numpy(float))
    return pd.DataFrame({
        "variavel": nomes, "razao_de_chances": np.exp(coef[1:]),
        "ic95_min": np.exp(coef[1:] - 1.96 * erro[1:]), "ic95_max": np.exp(coef[1:] + 1.96 * erro[1:]),
    })


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    landing = p.DADOS / "landing"
    clima = []
    for ano in range(p.ANO_INICIAL, p.ANO_FINAL + 1):
        try:
            zip_ano = p.baixar(p.URL_INMET.format(ano=ano), landing / f"inmet_{ano}.zip")
        except RuntimeError as erro:
            if ano < 2026:
                raise
            log.warning("Ano %d ainda indisponivel: %s", ano, erro)
            continue
        clima.append(ler_clima(zip_ano))
        log.info("Clima %d lido", ano)
    anatel = p.baixar(URL_ANATEL, landing / "anatel_reclamacoes.zip")
    with zipfile.ZipFile(anatel) as z:
        falhas, categorias = ler_bases(z)
    falhas = falhas[falhas["mes"].between(f"{p.ANO_INICIAL - 1}-01", f"{p.ANO_FINAL}-12")]
    log.info("Categorias contadas como falha:\n%s", categorias.groupby("arquivo").head(15).to_string(index=False))

    base = montar_base(falhas, clima_mensal(pd.concat(clima)))
    resultado = modelar(base)
    log.info("Periodo da base: %s a %s", base["mes"].min(), base["mes"].max())
    p.SAIDA.mkdir(parents=True, exist_ok=True)
    for nome, df in (("telecom_base", base), ("telecom_resultado", resultado), ("telecom_categorias", categorias)):
        df.to_csv(p.SAIDA / f"{nome}.csv", index=False)
    raw = p.DADOS / "raw"
    raw.mkdir(parents=True, exist_ok=True)
    p.enviar_oci({
        "landing": [anatel],
        "raw": [Path(shutil.copy2(anatel, raw / anatel.name))],
        "curated": sorted(p.SAIDA.glob("telecom_*.csv")),
    })
    log.info("Linhas: %d | estados: %d | meses anormais: %.1f%%",
             len(base), base["uf"].nunique(), 100 * base["anormal"].mean())
    log.info("Falhas por ano:\n%s", base.groupby(base["mes"].str[:4])["falhas"].sum().to_string())
    log.info("Resultado:\n%s", resultado.round(3).to_string(index=False))


if __name__ == "__main__":
    main()
