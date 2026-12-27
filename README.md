# Calor e energia

Quanto o consumo de energia sobe quando esquenta, e em quais regioes do Brasil o efeito e maior?

- Carga diaria por subsistema: ONS (dados.ons.org.br)
- Temperatura horaria das capitais: INMET (portal.inmet.gov.br/dadoshistoricos), ponderada por populacao
- Camadas: landing (original), raw (copia), curated (base diaria, resultados, previsoes)
- Modelo: regressao linear por regiao com limiar de calor, dia da semana, feriado, mes, tendencia e MMGD
- Execucao: GitHub Actions (aba Actions > pipeline-calor-energia)

