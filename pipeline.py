"""Calor x energia: coleta (ONS + INMET), camadas landing/raw/curated e regressao.

Sem OCI_NAMESPACE definido, roda tudo localmente e nao envia nada para a Oracle.
"""
import io
import logging
import os
import shutil
import sys
import unicodedata
import zipfile
from datetime import date
from pathlib import Path

import holidays
import numpy as np
import pandas as pd
import requests

ANO_INICIAL = int(os.getenv("ANO_INICIAL", "2016"))
ANO_FINAL = int(os.getenv("ANO_FINAL", "2026"))
DADOS = Path(os.getenv("PASTA_DADOS", "dados"))
SAIDA = Path(os.getenv("PASTA_SAIDA", "saida"))

URL_ONS = ("https://ons-aws-prod-opendata.s3.amazonaws.com/dataset/"
           "carga_energia_di/CARGA_ENERGIA_{ano}.csv")
URL_INMET = "https://portal.inmet.gov.br/uploads/dadoshistoricos/{ano}.zip"

# Data em que o ONS passou a somar a geracao distribuida (MMGD) na carga.
INICIO_MMGD = pd.Timestamp("2023-04-29")

# UF: (subsistema, nome da capital nas estacoes, populacao em mil hab., Censo 2022 aprox.)
CAPITAIS = {
    "SP": ("SE", "SAO PAULO", 11452), "RJ": ("SE", "RIO DE JANEIRO", 6211),
    "MG": ("SE", "BELO HORIZONTE", 2316), "ES": ("SE", "VITORIA", 323),
    "DF": ("SE", "BRASILIA", 2817), "GO": ("SE", "GOIANIA", 1437),
    "MT": ("SE", "CUIABA", 651), "MS": ("SE", "CAMPO GRANDE", 898),
    "AC": ("SE", "RIO BRANCO", 365), "RO": ("SE", "PORTO VELHO", 460),
    "PR": ("S", "CURITIBA", 1774), "SC": ("S", "FLORIANOPOLIS", 537),
    "RS": ("S", "PORTO ALEGRE", 1333),
    "BA": ("NE", "SALVADOR", 2418), "SE": ("NE", "ARACAJU", 603),
    "AL": ("NE", "MACEIO", 958), "PE": ("NE", "RECIFE", 1489),
    "PB": ("NE", "JOAO PESSOA", 834), "RN": ("NE", "NATAL", 751),
    "CE": ("NE", "FORTALEZA", 2429), "PI": ("NE", "TERESINA", 866),
    "PA": ("N", "BELEM", 1303), "AM": ("N", "MANAUS", 2064),
    "AP": ("N", "MACAPA", 443), "TO": ("N", "PALMAS", 303),
    "MA": ("N", "SAO LUIS", 1037),
}

log = logging.getLogger("pipeline")


def sem_acento(texto):
    return unicodedata.normalize("NFKD", str(texto)).encode("ascii", "ignore").decode().upper().strip()


def baixar(url, destino):
    """Baixa para landing/; arquivo ja existente e reaproveitado."""
    if destino.exists() and destino.stat().st_size > 0:
        return destino
    destino.parent.mkdir(parents=True, exist_ok=True)
    parcial = destino.with_suffix(destino.suffix + ".part")
    for tentativa in range(1, 4):
        try:
            with requests.get(url, stream=True, timeout=180,
                              headers={"User-Agent": "Mozilla/5.0 (projeto academico)"}) as r:
                r.raise_for_status()
                with open(parcial, "wb") as f:
                    for bloco in r.iter_content(1 << 20):
                        f.write(bloco)
            parcial.rename(destino)
            log.info("Baixado %s (%.1f MB)", destino.name, destino.stat().st_size / 1e6)
            return destino
        except requests.RequestException as erro:
            log.warning("Tentativa %d falhou para %s: %s", tentativa, url, erro)
    raise RuntimeError(f"Nao foi possivel baixar {url}")


def ler_ons(caminho):
    df = pd.read_csv(caminho, sep=";")
    df.columns = [c.strip().lower() for c in df.columns]
    obrigatorias = {"id_subsistema", "din_instante", "val_cargaenergiamwmed"}
    if not obrigatorias <= set(df.columns):
        raise ValueError(f"Colunas inesperadas no ONS ({caminho.name}): {list(df.columns)}")
    carga = df["val_cargaenergiamwmed"]
    if carga.dtype == object:
        carga = carga.str.replace(",", ".")
    return pd.DataFrame({
        "data": pd.to_datetime(df["din_instante"]).dt.normalize(),
        "regiao": df["id_subsistema"].str.strip().str.upper(),
        "carga_mwmed": pd.to_numeric(carga, errors="coerce"),
    }).dropna()


def ler_estacao(bruto):
    """CSV horario do INMET: 8 linhas de metadados e depois a tabela."""
    linhas = bruto.decode("latin-1").splitlines()
    inicio = next((i for i, l in enumerate(linhas[:20]) if sem_acento(l).startswith("DATA")
                   and "HORA" in sem_acento(l)), None)
    if inicio is None:
        raise ValueError("cabecalho da tabela nao encontrado: " + " | ".join(linhas[:10]))
    df = pd.read_csv(io.StringIO("\n".join(linhas[inicio:])), sep=";", decimal=",", dtype=str)
    nomes = {c: sem_acento(c) for c in df.columns}
    col_data = next(c for c, n in nomes.items() if n.startswith("DATA"))
    col_temp = next(c for c, n in nomes.items() if "BULBO SECO" in n)
    temp = pd.to_numeric(df[col_temp].str.replace(",", "."), errors="coerce")
    out = pd.DataFrame({
        "data": pd.to_datetime(df[col_data].str.replace("/", "-"), format="%Y-%m-%d", errors="coerce"),
        "temp": temp.where(temp.between(-15, 50)),  # -9999 = sem leitura
    }).dropna()
    dia = out.groupby("data")["temp"].agg(["mean", "max", "count"])
    dia = dia[dia["count"] >= 18]  # dia com poucas horas medidas e descartado
    return dia[["mean", "max"]].rename(columns={"mean": "temp_media", "max": "temp_max"}).reset_index()


def ler_inmet(caminho_zip):
    """Temperatura diaria das estacoes localizadas nas capitais."""
    partes = []
    with zipfile.ZipFile(caminho_zip) as z:
        for nome in z.namelist():
            campos = Path(nome).name.split("_")
            if not nome.upper().endswith(".CSV") or len(campos) < 6:
                continue
            uf, estacao = campos[2].upper(), sem_acento(campos[4])
            if uf not in CAPITAIS or not estacao.startswith(CAPITAIS[uf][1]):
                continue
            dia = ler_estacao(z.read(nome))
            dia["uf"] = uf
            partes.append(dia)
    if not partes:
        raise ValueError(f"Nenhuma estacao de capital em {caminho_zip.name}")
    return pd.concat(partes).groupby(["uf", "data"], as_index=False)[["temp_media", "temp_max"]].mean()


def temperatura_regional(estacoes):
    """Media das capitais de cada regiao, ponderada pela populacao."""
    df = estacoes.copy()
    df["regiao"] = df["uf"].map(lambda u: CAPITAIS[u][0])
    df["peso"] = df["uf"].map(lambda u: CAPITAIS[u][2])
    for col in ("temp_media", "temp_max"):
        df[col] = df[col] * df["peso"]
    g = df.groupby(["regiao", "data"])[["temp_media", "temp_max", "peso"]].sum()
    g["temp_media"] /= g["peso"]
    g["temp_max"] /= g["peso"]
    total = pd.Series({r: sum(c[2] for c in CAPITAIS.values() if c[0] == r) for r in ("SE", "S", "NE", "N")})
    g["cobertura"] = g["peso"] / total.reindex(g.index.get_level_values("regiao")).values
    return g[g["cobertura"] >= 0.6].drop(columns="peso").reset_index()


def montar_base(carga, temperatura):
    base = carga.merge(temperatura, on=["data", "regiao"], how="inner").sort_values(["regiao", "data"])
    feriados = holidays.country_holidays("BR", years=range(ANO_INICIAL, ANO_FINAL + 1))
    base["dia_semana"] = base["data"].dt.day_of_week
    base["feriado"] = base["data"].dt.date.map(lambda d: int(d in feriados))
    base["mes"] = base["data"].dt.month
    base["pos_mmgd"] = (base["data"] >= INICIO_MMGD).astype(int)
    return base.reset_index(drop=True)


def matriz(df, limiar):
    colunas = {
        "intercepto": np.ones(len(df)),
        "graus_acima": np.maximum(df["temp_media"] - limiar, 0),
        "temp_media": df["temp_media"],
        "feriado": df["feriado"],
        "tendencia": (df["data"] - pd.Timestamp(date(ANO_INICIAL, 1, 1))).dt.days / 365.25,
        "pos_mmgd": df["pos_mmgd"],
    }
    for d in range(1, 7):
        colunas[f"dia_{d}"] = (df["dia_semana"] == d).astype(int)
    for m in range(2, 13):
        colunas[f"mes_{m}"] = (df["mes"] == m).astype(int)
    return pd.DataFrame(colunas, index=df.index).astype(float)


def modelar(base):
    """Regressao linear por regiao; o limiar de calor e escolhido pelo menor erro."""
    resultados, previsoes = [], []
    for regiao, df in base.groupby("regiao"):
        y = df["carga_mwmed"].to_numpy(float)
        melhor = None
        for limiar in np.arange(18, 32.5, 0.5):
            X = matriz(df, limiar)
            coef = np.linalg.lstsq(X.to_numpy(), y, rcond=None)[0]
            erro = float(((y - X.to_numpy() @ coef) ** 2).sum())
            if melhor is None or erro < melhor[0]:
                melhor = (erro, limiar, X, coef)
        erro, limiar, X, coef = melhor
        c = dict(zip(X.columns, coef))
        efeito = c["temp_media"] + c["graus_acima"]
        resultados.append({
            "regiao": regiao, "dias": len(df), "limiar_c": limiar,
            "mw_por_grau_abaixo": c["temp_media"], "mw_por_grau_acima": efeito,
            "pct_por_grau_acima": 100 * efeito / y.mean(),
            "r2": 1 - erro / float(((y - y.mean()) ** 2).sum()),
        })
        previsoes.append(df[["data", "regiao", "carga_mwmed"]].assign(carga_prevista=X.to_numpy() @ coef))
    return pd.DataFrame(resultados), pd.concat(previsoes)


def enviar_oci(arquivos_por_bucket):
    namespace = os.getenv("OCI_NAMESPACE")
    if not namespace:
        log.info("OCI_NAMESPACE vazio: envio para a Oracle ignorado")
        return
    import oci
    config = oci.config.from_file(os.getenv("OCI_CONFIG_FILE", "~/.oci/config"),
                                  os.getenv("OCI_PROFILE", "DEFAULT"))
    cliente = oci.object_storage.ObjectStorageClient(config)
    envio = oci.object_storage.UploadManager(cliente)
    for bucket, arquivos in arquivos_por_bucket.items():
        for arquivo in arquivos:
            envio.upload_file(namespace.strip(), bucket, arquivo.name, str(arquivo))
            log.info("Enviado %s -> %s", arquivo.name, bucket)


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    anos = range(ANO_INICIAL, ANO_FINAL + 1)
    originais, cargas, estacoes = [], [], []
    for ano in anos:
        try:
            ons = baixar(URL_ONS.format(ano=ano), DADOS / "landing" / f"ons_carga_{ano}.csv")
            inmet = baixar(URL_INMET.format(ano=ano), DADOS / "landing" / f"inmet_{ano}.zip")
        except RuntimeError as erro:
            if ano < 2026:
                raise
            log.warning("Ano %d ainda indisponivel: %s", ano, erro)
            continue
        originais += [ons, inmet]
        cargas.append(ler_ons(ons))
        estacoes.append(ler_inmet(inmet))
        log.info("%d lido: capitais com dados = %s", ano, sorted(estacoes[-1]["uf"].unique()))

    raw = DADOS / "raw"
    raw.mkdir(parents=True, exist_ok=True)
    copias = [Path(shutil.copy2(a, raw / a.name)) for a in originais]

    base = montar_base(pd.concat(cargas), temperatura_regional(pd.concat(estacoes)))
    log.info("Periodo da base: %s a %s", base["data"].min().date(), base["data"].max().date())
    if base.empty:
        sys.exit("Base vazia: datas ou regioes nao casaram entre ONS e INMET")
    resultados, previsoes = modelar(base)

    SAIDA.mkdir(parents=True, exist_ok=True)
    curados = []
    for nome, df in (("base_diaria", base), ("resultados", resultados), ("previsoes", previsoes)):
        caminho = SAIDA / f"{nome}.csv"
        df.to_csv(caminho, index=False)
        curados.append(caminho)
    log.info("Linhas por regiao: %s", base["regiao"].value_counts().to_dict())
    log.info("Resultados:\n%s", resultados.round(2).to_string(index=False))

    enviar_oci({
        os.getenv("BUCKET_LANDING", "landing"): originais,
        os.getenv("BUCKET_RAW", "raw"): copias,
        os.getenv("BUCKET_CURATED", "curated"): curados,
    })


if __name__ == "__main__":
    main()
