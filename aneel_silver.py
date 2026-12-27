"""Silver da parte 2: interrupcoes da ANEEL somadas por dia e distribuidora -> curated/silver."""
import json
import logging
import os
from pathlib import Path

import duckdb
import oci

log = logging.getLogger("aneel_silver")

# 2017-2025 e 2026 tem colunas diferentes
ANTIGO = """SELECT SigAgente AS distribuidora, TRY_CAST(DatInicioInterrupcao AS TIMESTAMP)::DATE AS data,
  CAST(DscTipoInterrupcao AS VARCHAR) AS tipo, CAST(DscFatoGeradorInterrupcao AS VARCHAR) AS fator,
  TRY_CAST(NumUnidadeConsumidora AS BIGINT) AS consumidores FROM '{f}'"""
NOVO = """SELECT SigAgente AS distribuidora, TRY_CAST(DatInicioInterrupcao AS TIMESTAMP)::DATE AS data,
  CAST(DscFatoGeradorTipo AS VARCHAR) AS tipo,
  concat_ws(';', DscFatoGeradorOrigem, DscFatoGeradorTipo, DscFatoGeradorCausa, DscFatoGeradorDetalhe) AS fator,
  TRY_CAST(QtdConsumidoresAfetados AS BIGINT) AS consumidores FROM '{f}'"""


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    namespace = os.environ["OCI_NAMESPACE"].strip()
    cliente = oci.object_storage.ObjectStorageClient(oci.config.from_file())
    envio = oci.object_storage.UploadManager(cliente)
    con = duckdb.connect()
    for ano in range(2017, 2027):
        nome = f"aneel_interrupcoes-energia-eletrica-{ano}.parquet"
        corpo = cliente.get_object(namespace, "raw", nome).data
        with open(nome, "wb") as f:
            for bloco in corpo.raw.stream(1 << 20, decode_content=False):
                f.write(bloco)
        consulta = (NOVO if ano == 2026 else ANTIGO).format(f=nome)
        con.execute(f"""CREATE TABLE a{ano} AS SELECT {ano} AS arquivo, distribuidora, data, tipo, fator,
            count(*) AS interrupcoes, sum(consumidores) AS consumidores FROM ({consulta}) GROUP BY ALL""")
        linhas, sem_data = con.execute(f"SELECT sum(interrupcoes), sum(interrupcoes) FILTER (data IS NULL) FROM a{ano}").fetchall()[0]
        log.info("%d: %s linhas, %s sem data", ano, linhas, sem_data)
        Path(nome).unlink()
    con.execute("CREATE TABLE s AS " + " UNION ALL ".join(f"SELECT * FROM a{a}" for a in range(2017, 2027)))
    con.execute("COPY s TO 'aneel_diario.parquet' (FORMAT parquet, COMPRESSION zstd)")
    envio.upload_file(namespace, "curated", "silver/aneel_diario.parquet", "aneel_diario.parquet")

    def resumo(sql):
        return json.dumps(con.execute(sql).fetchall(), ensure_ascii=False, default=str)

    log.info("PERIODO %s", resumo("SELECT arquivo, min(data), max(data) FROM s WHERE year(data)=arquivo GROUP BY 1 ORDER BY 1"))
    log.info("TIPOS %s", resumo("SELECT arquivo=2026, tipo, sum(interrupcoes) FROM s GROUP BY 1,2 ORDER BY 3 DESC LIMIT 20"))
    log.info("FATORES %s", resumo("SELECT arquivo=2026, fator, sum(interrupcoes) FROM s GROUP BY 1,2 ORDER BY 3 DESC LIMIT 60"))
    log.info("DISTRIBUIDORAS %s", resumo("SELECT distribuidora, sum(interrupcoes), min(arquivo), max(arquivo) FROM s GROUP BY 1 ORDER BY 2 DESC"))


if __name__ == "__main__":
    main()
