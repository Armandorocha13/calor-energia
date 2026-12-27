-- SILVER: dados tipados, padronizados e sem invalidos. Uma tabela por fonte.
-- Entradas: bronze_ons, bronze_inmet, bronze_anatel (texto, como veio da fonte).

CREATE OR REPLACE TABLE silver_carga AS
SELECT DISTINCT
    CAST(substr(din_instante, 1, 10) AS DATE)                          AS data,
    upper(trim(id_subsistema))                                         AS regiao,
    TRY_CAST(replace(val_cargaenergiamwmed, ',', '.') AS DOUBLE)       AS carga_mwmed
FROM bronze_ons
WHERE TRY_CAST(replace(val_cargaenergiamwmed, ',', '.') AS DOUBLE) > 0;

CREATE OR REPLACE TABLE silver_clima_diario AS
WITH horas AS (
    SELECT uf,
           TRY_CAST(replace(data, '/', '-') AS DATE)   AS data,
           TRY_CAST(replace(temp, ',', '.') AS DOUBLE)  AS temp,
           TRY_CAST(replace(chuva, ',', '.') AS DOUBLE) AS chuva,
           estacao
    FROM bronze_inmet
), validas AS (  -- -9999 significa sem leitura
    SELECT uf, data, estacao,
           CASE WHEN temp  BETWEEN -15 AND 50  THEN temp  END AS temp,
           CASE WHEN chuva BETWEEN 0   AND 200 THEN chuva END AS chuva
    FROM horas
    WHERE data IS NOT NULL
), por_estacao AS (  -- dia com menos de 18 horas medidas e descartado
    SELECT uf, data, estacao,
           CASE WHEN count(temp) >= 18 THEN avg(temp) END  AS temp_media,
           CASE WHEN count(temp) >= 18 THEN max(temp) END  AS temp_max,
           CASE WHEN count(chuva) >= 18 THEN sum(chuva) END AS chuva_mm
    FROM validas
    GROUP BY uf, data, estacao
)
SELECT uf, data, avg(temp_media) AS temp_media, avg(temp_max) AS temp_max, avg(chuva_mm) AS chuva_mm
FROM por_estacao
GROUP BY uf, data;

CREATE OR REPLACE TABLE silver_reclamacoes AS
SELECT upper(trim(UF))                        AS uf,
       "AnoMês"                               AS mes,
       coalesce("Serviço", 'Nao informado')   AS servico,
       coalesce(Assunto, '')                  AS assunto,
       coalesce(Problema, '')                 AS problema,
       regexp_matches(upper(strip_accents(coalesce(Assunto, '') || ' | ' || coalesce(Problema, ''))),
                      'INTERRUP|LENTID|SEM SINAL|QUEDA|REPARO|NAO FUNCIONA|INDISPONI') AS falha,
       sum(TRY_CAST("SOLICITAÇÕES" AS BIGINT)) AS quantidade
FROM bronze_anatel
WHERE upper(strip_accents(TipoAtendimento)) = 'RECLAMACAO'
  -- os dois arquivos da Anatel se sobrepoem em 2020
  AND ((arquivo = 'reclamacoes.csv' AND "AnoMês" < '2020-01')
    OR (arquivo = 'reclamacoes_contexto.csv' AND "AnoMês" >= '2020-01'))
GROUP BY ALL;
