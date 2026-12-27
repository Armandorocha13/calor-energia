"""Bronze (buckets) -> silver e gold em SQL (DuckDB) -> bucket curated."""
import csv
import io
import json
import logging
import os
import zipfile
from pathlib import Path

import duckdb
import holidays
import pandas as pd

import pipeline as p
import telecom as t
from painel import montar as painel

log = logging.getLogger("medalhao")
RAIZ = Path(__file__).resolve().parent


def cliente_oci():
    import oci
    return oci.object_storage.ObjectStorageClient(oci.config.from_file())


def baixar_bronze(pasta):
    """Copia os arquivos do bucket raw. Sem OCI_NAMESPACE, usa o que ja estiver na pasta."""
    namespace = os.getenv("OCI_NAMESPACE", "").strip()
    if not namespace:
        return
    cliente = cliente_oci()
    nomes, inicio = [], None
    while True:
        resposta = cliente.list_objects(namespace, "raw", start=inicio).data
        nomes += [o.name for o in resposta.objects]
        inicio = resposta.next_start_with
        if not inicio:
            break
    for nome in nomes:
        if not nome.startswith(("ons_", "inmet_", "anatel_")):
            continue
        conteudo = cliente.get_object(namespace, "raw", nome).data
        with open(pasta / Path(nome).name, "wb") as f:
            for bloco in conteudo.raw.stream(1 << 20, decode_content=False):
                f.write(bloco)
        log.info("Bronze: %s", nome)


def extrair_inmet(pasta, destino):
    """So converte formato (zip, latin-1, cabecalho). A limpeza fica no SQL."""
    with open(destino, "w", newline="", encoding="utf-8") as saida:
        escrever = csv.writer(saida)
        escrever.writerow(["uf", "estacao", "data", "temp", "chuva"])
        for caminho in sorted(pasta.glob("inmet_*.zip")):
            with zipfile.ZipFile(caminho) as z:
                for nome in z.namelist():
                    campos = Path(nome).name.split("_")
                    if not nome.upper().endswith(".CSV") or len(campos) < 6:
                        continue
                    uf, estacao = campos[2].upper(), p.sem_acento(campos[4])
                    if uf not in t.UFS or not estacao.startswith(t.UFS[uf]):
                        continue
                    linhas = csv.reader(io.StringIO(z.read(nome).decode("latin-1")), delimiter=";")
                    for linha in linhas:
                        nomes = [p.sem_acento(c) for c in linha]
                        if nomes and nomes[0].startswith("DATA") and any("BULBO SECO" in n for n in nomes):
                            break
                    i_temp = next(i for i, n in enumerate(nomes) if "BULBO SECO" in n)
                    i_chuva = next(i for i, n in enumerate(nomes) if n.startswith("PRECIPITA"))
                    for linha in linhas:
                        if len(linha) > max(i_temp, i_chuva):
                            escrever.writerow([uf, estacao, linha[0], linha[i_temp], linha[i_chuva]])
            log.info("Extraido %s", caminho.name)


def extrair_anatel(pasta, destino):
    destino.mkdir(exist_ok=True)
    with zipfile.ZipFile(pasta / "anatel_reclamacoes.zip") as z:
        for nome in z.namelist():
            base = nome.split("/")[-1]
            if base in ("reclamacoes.csv", "reclamacoes_contexto.csv"):
                with z.open(nome) as origem, open(destino / base, "wb") as f:
                    while bloco := origem.read(1 << 20):
                        f.write(bloco)
                log.info("Extraido %s", base)


def criar_bronze(con, pasta, trabalho):
    extrair_inmet(pasta, trabalho / "inmet.csv")
    extrair_anatel(pasta, trabalho / "anatel")
    con.execute(f"""CREATE VIEW bronze_ons AS SELECT * FROM read_csv('{pasta}/ons_carga_*.csv',
                    delim=';', header=true, all_varchar=true, union_by_name=true)""")
    con.execute(f"""CREATE VIEW bronze_inmet AS SELECT * FROM read_csv('{trabalho}/inmet.csv',
                    header=true, all_varchar=true)""")
    partes = " UNION ALL BY NAME ".join(
        f"""SELECT *, '{a.name}' AS arquivo FROM read_csv('{a}', delim=';', header=true, all_varchar=true)"""
        for a in sorted((trabalho / "anatel").glob("*.csv")))
    con.execute(f"CREATE VIEW bronze_anatel AS {partes}")


def enviar(pasta_saida):
    namespace = os.getenv("OCI_NAMESPACE", "").strip()
    if not namespace:
        return
    import oci
    envio = oci.object_storage.UploadManager(cliente_oci())
    for arquivo in sorted(pasta_saida.rglob("*")):
        if arquivo.is_file():
            nome = arquivo.relative_to(pasta_saida).as_posix()
            envio.upload_file(namespace, "curated", nome, str(arquivo))
            log.info("Enviado curated/%s", nome)


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    pasta, trabalho = p.DADOS / "raw", p.DADOS / "trabalho"
    pasta.mkdir(parents=True, exist_ok=True)
    trabalho.mkdir(parents=True, exist_ok=True)
    baixar_bronze(pasta)

    con = duckdb.connect(str(trabalho / "medalhao.duckdb"))
    criar_bronze(con, pasta, trabalho)
    ufs = pd.DataFrame([(uf, c[0], c[2]) for uf, c in p.CAPITAIS.items()] + [("RR", "N", 413)],
                       columns=["uf", "regiao", "populacao"])
    feriados = pd.DataFrame({"data": sorted(holidays.country_holidays("BR", years=range(2015, 2028)))})
    con.register("ufs", ufs)
    con.register("feriados", feriados)
    con.register("ref_estados", pd.read_csv(RAIZ / "ref" / "estados.csv"))
    for arquivo in ("silver.sql", "gold.sql"):
        con.execute((RAIZ / "sql" / arquivo).read_text(encoding="utf-8"))
        log.info("Executado %s", arquivo)

    saida = p.SAIDA / "medalhao"
    for camada, tabelas in (("silver", ["carga", "clima_diario", "reclamacoes"]),
                            ("gold", ["energia_diaria", "energia_mensal", "telecom_mensal", "risco_verao"])):
        (saida / camada).mkdir(parents=True, exist_ok=True)
        for tabela in tabelas:
            nome = f"{camada}_{tabela}"
            formato = "parquet" if camada == "silver" else "csv"
            con.execute(f"COPY {nome} TO '{saida / camada / (tabela + '.' + formato)}'")
            log.info("%s: %d linhas", nome, con.execute(f"SELECT count(*) FROM {nome}").fetchone()[0])

    # modelos em Python, sobre a gold
    diaria = con.execute("SELECT * FROM gold_energia_diaria").df()
    diaria["data"] = pd.to_datetime(diaria["data"])
    resultados, _ = p.modelar(diaria)
    resultados.to_csv(saida / "gold" / "energia_resultados.csv", index=False)
    log.info("Periodo energia: %s a %s", diaria["data"].min().date(), diaria["data"].max().date())
    log.info("Resultados energia:\n%s", resultados.round(2).to_string(index=False))

    falhas = con.execute("SELECT * FROM gold_telecom_mensal").df()
    clima = con.execute("SELECT uf, data, temp_max, chuva_mm AS chuva FROM silver_clima_diario").df()
    clima["data"] = pd.to_datetime(clima["data"])
    telecom = None
    base = t.montar_base(falhas, t.clima_mensal(clima))
    if len(base) > 50 and base["anormal"].nunique() > 1:
        telecom = t.modelar(base)
        base.to_csv(saida / "gold" / "telecom_base.csv", index=False)
        telecom.to_csv(saida / "gold" / "telecom_resultado.csv", index=False)
        log.info("Resultado telecom:\n%s", telecom.round(3).to_string(index=False))
    dados = resumo(con, resultados, telecom)
    painel.montar(dados, saida / "gold" / "painel.html")
    enviar(saida)


def resumo(con, resultados, telecom):
    """Numeros da gold usados no painel (tambem vao para o log)."""
    def linhas(sql):
        return con.execute(sql).fetchall()

    dados = {
        "periodo": linhas("SELECT strftime(min(data), '%m/%Y'), strftime(max(data), '%m/%Y') FROM gold_energia_diaria")[0],
        "energia_mensal": linhas("SELECT regiao, mes, carga_media_mwmed, temp_media, dias FROM gold_energia_mensal"),
        "anual": linhas("""SELECT regiao, year(data), round(avg(temp_media), 2), round(avg(carga_mwmed)), count(*)
                           FROM gold_energia_diaria GROUP BY ALL ORDER BY 1, 2"""),
        "dispersao": linhas("""SELECT regiao, round(temp_media) AS g, round(avg(carga_mwmed)), count(*)
                               FROM gold_energia_diaria WHERE dia_semana < 5 AND feriado = 0
                               GROUP BY ALL HAVING count(*) >= 10 ORDER BY 1, 2"""),
        "falhas_ano": linhas("""SELECT substr(mes, 1, 4), sum(falhas) FROM gold_telecom_mensal
                                WHERE mes >= '2016' GROUP BY ALL ORDER BY 1"""),
        "falhas_uf_ano": linhas("""SELECT uf, substr(mes, 1, 4), sum(falhas) FROM gold_telecom_mensal
                                   WHERE mes >= '2016' GROUP BY ALL ORDER BY 1, 2"""),
        "clima_uf": linhas("""SELECT uf, month(data), round(avg(temp_max) FILTER (WHERE year(data) < 2026), 1),
                                     round(avg(temp_max) FILTER (WHERE year(data) = 2026), 1),
                                     count(temp_max) FILTER (WHERE year(data) = 2026)
                              FROM silver_clima_diario GROUP BY ALL ORDER BY 1, 2"""),
        "risco": linhas("SELECT uf, regiao, calor_graus, nota, falhas_100mil_mes FROM gold_risco_verao"),
        "energia_resultados": resultados.round(3).to_dict("records"),
        "telecom": [] if telecom is None else telecom.round(3).to_dict("records"),
    }
    print("@@RESUMO@@" + json.dumps(dados, default=float, separators=(",", ":")) + "@@FIM@@", flush=True)
    return dados


if __name__ == "__main__":
    main()
