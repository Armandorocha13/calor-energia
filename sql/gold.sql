-- GOLD: tabelas prontas para o painel.
-- Entradas: silver_* e a tabela ufs (uf, regiao, populacao, feriados em tabela feriados).

CREATE OR REPLACE TABLE gold_energia_diaria AS
WITH totais AS (
    SELECT regiao, sum(populacao) AS total FROM ufs WHERE uf <> 'RR' GROUP BY regiao
), temperatura AS (  -- media das capitais ponderada pela populacao
    SELECT u.regiao, c.data,
           sum(c.temp_media * u.populacao) / sum(u.populacao) AS temp_media,
           sum(c.temp_max * u.populacao) / sum(u.populacao)   AS temp_max,
           sum(u.populacao) / any_value(t.total)              AS cobertura
    FROM silver_clima_diario c
    JOIN ufs u USING (uf)
    JOIN totais t ON t.regiao = u.regiao
    WHERE u.uf <> 'RR' AND c.temp_media IS NOT NULL
    GROUP BY u.regiao, c.data
)
SELECT e.data, e.regiao, e.carga_mwmed, t.temp_media, t.temp_max, t.cobertura,
       isodow(e.data) - 1                                   AS dia_semana,
       CAST(f.data IS NOT NULL AS INTEGER)                  AS feriado,
       month(e.data)                                        AS mes,
       CAST(e.data >= DATE '2023-04-29' AS INTEGER)         AS pos_mmgd
FROM silver_carga e
JOIN temperatura t ON t.regiao = e.regiao AND t.data = e.data
LEFT JOIN feriados f ON f.data = e.data
WHERE t.cobertura >= 0.6
ORDER BY e.regiao, e.data;

CREATE OR REPLACE TABLE gold_energia_mensal AS
SELECT regiao, strftime(data, '%Y-%m') AS mes, round(avg(carga_mwmed), 1) AS carga_media_mwmed,
       round(avg(temp_media), 2) AS temp_media, count(*) AS dias
FROM gold_energia_diaria
GROUP BY regiao, strftime(data, '%Y-%m')
ORDER BY regiao, mes;

CREATE OR REPLACE TABLE gold_telecom_mensal AS
SELECT uf, mes, sum(quantidade) AS reclamacoes,
       coalesce(sum(quantidade) FILTER (WHERE falha), 0) AS falhas
FROM silver_reclamacoes
WHERE uf IN (SELECT uf FROM ufs)
GROUP BY uf, mes
ORDER BY uf, mes;

-- Base do mapa: previsao de calor do INMET (ref_estados) e reclamacoes de falha
-- nos ultimos tres veroes (dezembro a marco), por 100 mil habitantes ao mes.
CREATE OR REPLACE TABLE gold_risco_verao AS
WITH veroes AS (
    SELECT uf, sum(falhas) AS falhas, count(*) AS meses
    FROM gold_telecom_mensal
    WHERE mes BETWEEN '2023-12' AND '2024-03'
       OR mes BETWEEN '2024-12' AND '2025-03'
       OR mes BETWEEN '2025-12' AND '2026-03'
    GROUP BY uf
)
SELECT r.uf, u.regiao, r.calor_graus, r.nota, r.populacao_mil,
       round(v.falhas * 100.0 / nullif(v.meses, 0) / r.populacao_mil, 2) AS falhas_100mil_mes
FROM ref_estados r
JOIN ufs u USING (uf)
LEFT JOIN veroes v USING (uf)
ORDER BY r.uf;
