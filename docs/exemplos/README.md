# Exemplos Práticos e Estudos de Caso — GEMAP SR1

Este diretório é destinado a tutoriais ilustrados, roteiros passo a passo e pequenos conjuntos de dados de demonstração para facilitar o treinamento de estudantes, técnicos e pesquisadores.

> **Status:** estrutura pronta para receber os exemplos práticos e capturas de tela da equipe GEMAP / Unioeste. Novos exemplos podem ser adicionados diretamente nesta pasta sem necessidade de alterar o código-fonte do complemento.

---

## Estudos de Caso Planejados

1. **Caso 1 — Parcelas Experimentais (VANT RGB / Multiespectral — WebODM / Mavic 3M)**
   - Delimitação da malha experimental (`1A` / `1B`), recuo de bordadura (`0,20 m`), cálculo contextual de índices (`02A`) e análise ANOVA DBC + Tukey + script `.R` (`3A`).
2. **Caso 2 — Monitoramento de Talhões Comerciais com Sentinel-2 (Copernicus Browser)**
   - Importação direta do arquivo `.zip` ou pasta `.SAFE`, verificação de nuvens `SCL` e compensação `BOA -1000`, extração de `OSAVI`/`NDRE` e comparação estatística entre talhões sem ANOVA (`3B`).
3. **Caso 3 — Estresse Hídrico por Termografia Infravermelha (DJI Mavic 3T / CWSI)**
   - Detecção automática da unidade radiométrica (Centikelvin → °C), calibração de `T_wet`/`T_dry` e mapas de temperatura e `CWSI` (`02B`).
4. **Caso 4 — Acompanhamento Temporal Multi-Datas e AACVV**
   - Integração de múltiplas datas a partir de `Vetores/GEMAP_<DDMMAA>.gpkg`, evolução temporal do vigor vegetativo e comparação de `AACVV` (`3C`).

---

## Como Adicionar Novos Exemplos Futuramente

1. Salve as capturas de tela (`.png`, largura recomendada de `900–1200 px`) em `docs/img/`.
2. Crie um arquivo Markdown por estudo de caso nesta pasta (ex.: `docs/exemplos/caso_01_parcelas_soja.md`).
3. Caso inclua rasters ou GeoPackages de demonstração, mantenha-os recortados para a área de teste (`< 5 MB` por arquivo) para preservar o repositório ágil no GitHub.
4. Envie as alterações normalmente via Git:
   ```bash
   git add docs/
   git commit -m "docs: adiciona estudo de caso prático"
   git push
   ```
