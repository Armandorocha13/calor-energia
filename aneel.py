"""Bronze da parte 2: interrupcoes na rede eletrica (ANEEL) -> bucket raw, sem alteracao."""
import logging
import os
from pathlib import Path

import duckdb
import oci
import requests

API = "https://dadosabertos.aneel.gov.br/api/3/action/package_show"
CONJUNTO = "interrupcoes-de-energia-eletrica-nas-redes-de-distribuicao"
log = logging.getLogger("aneel")


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    namespace = os.environ["OCI_NAMESPACE"].strip()
    envio = oci.object_storage.UploadManager(oci.object_storage.ObjectStorageClient(oci.config.from_file()))
    resposta = requests.get(API, params={"id": CONJUNTO}, timeout=60)
    resposta.raise_for_status()
    recursos = [r for r in resposta.json()["result"]["resources"] if r["url"].lower().endswith(".parquet")]
    if not recursos:
        raise SystemExit("Nenhum arquivo parquet encontrado no catalogo da ANEEL")
    falhas = []
    for r in sorted(recursos, key=lambda r: r["url"]):
        nome = "aneel_" + r["url"].rsplit("/", 1)[-1]
        local = Path(nome)
        try:
            with requests.get(r["url"], stream=True, timeout=600) as d:
                d.raise_for_status()
                with open(local, "wb") as f:
                    for bloco in d.iter_content(1 << 20):
                        f.write(bloco)
            linhas = duckdb.sql(f"SELECT count(*) FROM '{nome}'").fetchall()[0][0]
            envio.upload_file(namespace, "raw", nome, nome)
            log.info("Enviado raw/%s: %.0f MB, %d linhas", nome, local.stat().st_size / 1e6, linhas)
            log.info("Colunas: %s", [c[0] for c in duckdb.sql(f"DESCRIBE SELECT * FROM '{nome}'").fetchall()])
        except Exception as erro:  # um ano com problema nao interrompe os demais
            log.error("Falhou %s: %s", nome, erro)
            falhas.append(nome)
        finally:
            local.unlink(missing_ok=True)
    if falhas:
        raise SystemExit(f"Arquivos com falha: {falhas}")


if __name__ == "__main__":
    main()
