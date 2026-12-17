# Changelog — GEMAP SR1

Todas as mudanças relevantes deste complemento são registradas neste arquivo, seguindo o formato [Keep a Changelog](https://keepachangelog.com/pt-BR/1.1.0/) e [Versionamento Semântico](https://semver.org/lang/pt-BR/).

---

## [0.50.0] — 2026-12-17

### Adicionado
- **Tratamentos Quantitativos (Doses + Unidades) na Etapa 1 (`01A`, `01B`, `01C` e Editor Interativo `1D`)** (`core/vector_ops.py`, `processing/algorithms.py`, `gui/plot_layout_editor_dialog.py`):
  - Suporte nativo à natureza dos tratamentos (**Qualitativo** vs. **Quantitativo**) com 18 unidades agronômicas pré-configuradas (`DOSE_UNIT_PRESETS`: `kg/ha`, `L/ha`, `t/ha`, `g/L`, `mL/ha`, `mL/L`, `g/planta`, `mg/L`, `dias`, `horas`, `DAS`, `DAE`, `DAP`, `mm`, `%`, `plantas/m`, `sementes/m`) e entrada personalizada livre.
  - Gravação retrocompatível das colunas vetoriais `Trat_Tipo`, `Dose_Val` (`Double`), `Dose_Unid` (e `FatorA_Tipo`/`FatorA_Val`/`FatorA_Unid`, `FatorB_Tipo`/`FatorB_Val`/`FatorB_Unid` em Fatorial Duplo e Split-Plot), substituindo `T1, T2...` por rótulos agronômicos limpos (ex.: `0 kg/ha`, `50 kg/ha`, `100 kg/ha`) sem prefixo `"T"` duplicado nos mapas.
  - Autodetecção inteligente (`infer_treatment_nature_from_layer` / `extract_numeric_dose`) capaz de identificar doses e unidades inclusive em camadas legadas.
- **Motor Nativo de Regressão Polinomial (1º, 2º e 3º Graus) para Experimentos Quantitativos (`3C` / `03B`)** (`core/stats_ops.py`, `core/assumption_alerts.py`, `core/chart_engine.py`, `core/cartographic_layout.py`, `core/exporters.py`, `gui/stats_execution_dialog.py`, `gui/report_dialog.py`):
  - Decomposição sequencial/ortogonal exata da Soma de Quadrados de Tratamentos (`SQ_Trat`) em 1º grau (Linear), 2º grau (Quadrático), 3º grau (Cúbico) e **Desvio da Regressão (Lack of Fit)** testados contra `QM_Erro`/`GL_Erro` da ANOVA (suportando doses igualmente ou desigualmente espaçadas, balanceadas ou desbalanceadas).
  - Cálculo de $R^2$ (`SQ_Reg / SQ_Trat`), $R^2_{\text{aj}}$, $R^2_{\text{total}}$, `RMSE`, equações formatadas em pt-BR (`equation_pt`) e inglês (`equation_en`), **Dose Ótima ($x^*$, $\hat{y}^*$, Máximo/Mínimo)** com verificação de faixa testada (`in_range`) e seleção automática do melhor grau significativo.
  - Integração completa em **DIC**, **DBC**, **Quadrado Latino (`DQL`)**, **Fatorial Duplo (`A × B`)** e **Parcelas Subdivididas (`Split-Plot` com Erro A, Erro B e Satterthwaite 1946)** — cobrindo efeitos principais (`main_A`, `main_B`) e desdobramento quantitativo de interação (`A_within_B`, `B_within_A`).
  - Novos alertas automáticos em `core/assumption_alerts.py`: `LACK_OF_FIT`, `LOW_DOSE_LEVELS`, `EXTRAPOLATED_OPTIMUM`, `NON_SIGNIFICANT_REG` e `LOW_R2`.
  - Novos gráficos científicos 300 DPI (`render_polynomial_regression_chart` e `render_factorial_regression_chart`, 100% `Figure` + `FigureCanvasAgg`, vírgula decimal pt-BR) com dispersão de observações, médias ± DP, curva ajustada, marcador de Dose Ótima $x^*$ e selo `⚠ Atenção:`.
  - Renderização vetorial nativa no PDF Cartográfico (`cartographic_layout.py`): cartão destacado da **Equação Ajustada + Dose Ótima**, **Quadro de Desdobramento Polinomial** (com `⚠` em Desvio significativo), **Médias Observadas vs. Preditas** e **Tabela Resumo de Equações por Nível** em Fatorial/Split-Plot.
  - Exportação opcional `.R` (`ExpDes.pt`) atualizada com `quali = FALSE` / `quali = c(a_quali, b_quali)` e colunas numéricas `Dose`/`Dose_A`/`Dose_B` em ponto decimal; exportação opcional `.xlsx` com abas `Regressao_Polinomial` e `Desdobr_Quantitativo` em ponto decimal intacto.
- **Documentação Completa e Tutorial Agisoft Metashape (`docs/exemplos/caso_01_agisoft_metashape.md`)**: guia passo a passo partindo da exportação de ortomosaicos no **Agisoft Metashape** até a análise de Regressão Polinomial de doses, Zonas ML e Prancha Cartográfica 300 DPI.

---

## [0.42.1] — 2026-12-15

### Adicionado
- **Formatação Decimal Brasileira (`pt-BR`) Exclusiva na Camada de Apresentação (`core/locale_br.py`)**: aplicação padronizada de vírgula decimal (`fmt_br`, `fmt_p_br`, `localize_decimal_text`) em todos os textos, tabelas, p-valores (`p < 0,001`), CV%, DMS, QA e rampa de legenda do **PDF Cartográfico**, relatórios **HTML/PDF** (`pdf_exporter.py`), gráficos 300 DPI (`chart_engine.py`) e visualizadores GUI (`report_dialog.py`, `field_report_dialog.py`), mantendo **ponto decimal 100% intacto** em `.csv`, `.xlsx`, `.gpkg`, `.json` e `.R` (preservando versões, DOIs e nomes de arquivos).
- **Quadro Explicativo de Rótulos na Prancha Cartográfica (`Página 1`)**: painel lateral direito rebalanceado em 6 blocos sem sobreposição com inclusão do quadro **`COMO LER OS RÓTULOS NO MAPA`** explicando `ID (Média)`, classes `Baixo (< Média − k·DP)`, `Médio (Média ± k·DP)` e `Alto (> Média + k·DP)` utilizando o valor real de `k` (`k_std`) do estudo e `Solo (%)` pela máscara de Otsu.
- **Sistema de Alertas Visuais de Pressupostos e Parâmetros (`core/assumption_alerts.py`)**: diagnóstico automático gravado em `res["assumption_alerts"]` e exibido como quadros destacados vermelho/âmbar/azul (`⚠ Atenção: ...`), indicadores `⚠` nas tabelas e rodapé dos gráficos para violações de normalidade (Shapiro-Wilk), homogeneidade (Levene/Bartlett), $n$ amostral reduzido, desbalanceamento, variância residual nula, CV elevado/inválido, sub-blocos intra-talhão (`N = 1`) e séries com `< 3` datas.

---

## [0.42.0] — 2026-12-14

### Adicionado
- **Motor de Machine Learning Espacial Nativo (`core/ml_ops.py`) em NumPy/SciPy Puro (sem dependências externas)**:
  - **Zonas de Manejo (`03C`):** agrupamento **K-Means++** com seleção automática de $k \in [2..5]$ pelo coeficiente de **Silhouette**, redução/diagnóstico via **PCA (SVD)** e exportação de GeoTIFF/polígonos `Zonas_ML_<INDICE>_<DATA>`.
  - **Autocorrelação Espacial e Manchas (`03C`):** **Índice de Moran Global** ($I$, $z$, $p$) e estatística local **Getis-Ord $G_i^*$** (Coldspots/Hotspots 95% e 99%, LISA) com saída `Manchas_GiStar_<INDICE>_<DATA>`.
  - **Manchas Persistentes Espaço-Temporais (`03D`):** classificação multitemporal de pixels/talhões em 6 classes (Baixo Persistente / Mancha Crônica, Queda/Degradação, Alta Instabilidade, Estável, Ganho Progressivo e Alto Persistente) + agrupamento de trajetórias temporais (`Manchas_Persistentes_<INDICE>_<D1>_a_<D2>`).
- **Estatística Avançada de Talhões (`03C`)**: subamostragem em **sub-blocos espaciais intra-talhão** viabilizando testes inferenciais, boxplots e IUD mesmo com `N = 1` polígono/talhão; tamanhos de efeito ($\varepsilon^2$, Cliff's $\delta$, Hedges' $g$, $V$ de Cramér) e **gráfico composto 2×2 em 300 DPI**.
- **Fonte do Raster, Análise de Qualidade da Imagem (QA) e Datas `DD/MM/AAAA`**: propagação de `raster_source` e `qa_summary` da Etapa 2 para a Prancha Cartográfica (Pág. 1) e Laudo Técnico (Pág. 2), com inspeção sob demanda em memória quando o manifesto prévio não existe; padronização integral de datas exibidas em `DD/MM/AAAA` (`DD/MM/AAAA a DD/MM/AAAA` em séries temporais).

### Alterado / Corrigido
- **Padronização `<INDICE>_<DATA>` e Pareamento Exato Vetor↔Raster**: adoção de `TempC_`, `CWSI_`, `Delta_` e pareamento por fronteira exata de token (eliminando colisões `NDVI`/`GNDVI`, `EXG`/`EXGR`, `SAVI`/`OSAVI`), remoção de saídas genéricas duplicadas (`createByDefault=False` em `OUTPUT_SHAPE`/`OUTPUT_XLSX`), contorno vetorial transparente automático sobre rasters e proteção contra mutação do nome original das camadas na legenda do `QgsPrintLayout`.

---

## [0.41.0] — 2026-12-09

### Adicionado
- **Modo Talhões Comerciais como Padrão em Todo o Complemento** (`core/vector_ops.py`, `processing/algorithms.py`, `gui/plot_layout_editor_dialog.py`, `gui/main_dialog.py`, `gui/stats_execution_dialog.py`): inferência de camadas sem colunas experimentais (`Tratamento`/`Fator_A`) como `TALHAO` por padrão, `AREA_MODE` padrão em Talhões (`01A`/`01B`/`01C`), `POLY_SUBDIVIDE=False` padrão em `01C`, Editor `1D` abrindo em Talhões (ocultando sorteio experimental nesse modo), e Etapa 3 priorizando **3A. Análise de Talhões → 3B. Séries Temporais → 3C. Parcelas Experimentais** mantendo integralmente todos os delineamentos experimentais.
- **Seleção Guiada por Índice e Camadas em Séries Temporais (`3B` / `03D`)** (`core/layer_group_ops.py`, `gui/stats_execution_dialog.py`, `processing/algorithms.py`): substituição do seletor rígido de pasta única por escolha explícita do **Índice analisado** + **tabela multi-seleção das camadas geradas pelo complemento** no QGIS (com adição de `.gpkg`/`.shp` de outros voos, coluna **Data `DD/MM/AA` editável** via `@DDMMAA`, pareamento automático do raster `.tif` correspondente na árvore do projeto ou em `../Rasters/` e seletor automático de identificador do talhão).
- **Comparação Estatística Intra-Talhão para o Mesmo Talhão (`2+` datas) e Mapa `Δ Índice`** (`core/raster_ops.py`, `core/stats_ops.py`, `core/workflow_specs.py`): extração de **malha espacial pareada fixa intra-talhão** (Teste *t* pareado, Wilcoxon, Friedman + Holm e correlação de estabilidade espacial *r* mesmo para `N = 1` talhão, além de *p* intra-talhão por unidade quando `N >= 2`), *fallback* automático por **Teste Qui-Quadrado ($\chi^2$) de Transição de Zonas** quando somente vetores estão disponíveis, e geração de GeoTIFF Float32 *tiled* LZW **`Delta_<ÍNDICE>_<D1>_a_<D2>.tif`** com rampa divergente simétrica centrada em zero, resumo `% Ganho / % Estável / % Queda` e ficha técnica `Δ <ÍNDICE>` na Prancha Cartográfica.
- **Gráfico Temporal Duplo 300 DPI** (`core/chart_engine.py`, `gui/field_report_dialog.py`, `core/cartographic_layout.py`): painel combinado com **(a)** linha temporal sobre eixo X proporcional aos dias reais decorridos + faixa sombreada `P10–P90` + letras estatísticas e **(b)** barras empilhadas 100% da evolução das zonas `% Baixo / % Médio / % Alto` (mantendo curvas por Tratamento + Ranking `AACVV` no Modo Experimental).

---

## [0.40.0] — 2026-12-09

### Adicionado
- **Separação de `Responsável Técnico` e `Instituição de Pesquisa`** (`core/report_bundle.py`, `core/pdf_exporter.py`, `gui/stats_execution_dialog.py`, `gui/report_dialog.py`, `gui/field_report_dialog.py` e `processing/algorithms.py` `03B`/`03C`/`03D`): dois campos independentes (`STUDY_RESPONSIBLE` e `STUDY_INSTITUTION`) persistidos no projeto QGIS (`.qgz`) e no manifesto `.json` (com migração automática de entradas multilinhas legadas), exibidos separadamente na **Página 1 (`DESCRIÇÃO DO ESTUDO`)** e no cabeçalho técnico da **Página 2** do relatório cartográfico.
- **Ficha Técnica Dinâmica de Cada Índice no Quadro `LEGENDA`** (`core/workflow_specs.py` e `core/cartographic_layout.py`): catálogo completo (`INDEX_TECHNICAL_CATALOG` / `resolve_index_technical_info`) exibindo dinamicamente **nome técnico, fórmula matemática, base lógica agronômica e referência bibliográfica** do índice correspondente à prancha — cobrindo todos os **13 índices espectrais** (`NGRDI`, `VARI`, `GLI`, `EXG`, `EXGR`, `BI`, `NDVI`, `GNDVI`, `OSAVI`, `SAVI`, `MSAVI`, `NDRE`, `CIRE`), **Termografia (`Temp °C`)**, **`CWSI`**, **Plantas Daninhas**, **`FCV%`**, **`CHM`** e **`LAI`**, com fallback informativo para rasters externos (`02D`).
- **Rótulos Transparentes com Halo Tipográfico, Orientação Automática e Formato Contextual Compacto** (`core/vector_ops.py` e `core/raster_ops.py`):
  - Substituição da caixa branca opaca por **halo branco translúcido fino** (`0,68 mm` / `88%` de opacidade sobre texto `#111111`), mantendo o mapa do índice totalmente visível ao fundo.
  - Cálculo das dimensões reais da parcela via **`orientedMinimumBoundingBox()`** com **rotação automática paralela ao eixo longitudinal** (`[-90°, +90°)`, sempre no sentido de leitura) em parcelas inclinadas/alongadas, garantindo exibição integral de 100% dos rótulos sem sobreposição nem omissão pelo motor PAL (`OverPoint`, `displayAll=True`, `AlwaysShow=True`, `AllowOverlapIfRequired`).
  - Identificação contextual + classes compactas: `Tratamento • Bloco (Média)` (ou `Fator_A×Fator_B • Bloco` em Fatorial/Split-Plot e `Tratamento • L1-C2` em DQL) em experimentos, e `<Nome do Talhão> (Média)` em talhões comerciais, seguidos de `A:XX% M:XX% B:XX%` (atualizando automaticamente mesmo camadas vetoriais processadas em versões anteriores).

### Alterado
- **Grade de Coordenadas da Prancha Cartográfica (`Página 1`)**: exibida exclusivamente nas bordas **Inferior (horizontal)** e **Direita (vertical)** com traços externos (`ExteriorTicks`), fonte reduzida para **`6,5 pt` (`DejaVu Sans`)** e **0 casas decimais** (metros inteiros em SRC projetado e `DMS` inteiro em SRC geográfico).
- **Padronização Tipográfica e Limpeza Visual do Quadro `LEGENDA` e Barra de Escala**: todos os níveis de `QgsLegendStyle` (`LEGENDA` `8,2 pt` negrito `#373A68`, camada `7,4 pt` e itens `7,2 pt`) e barra de escala (`7,0 pt`) unificados em `DejaVu Sans`; remoção automática do subitem redundante `Banda 1 (Gray)` em rasters pseudocor, títulos diferenciados entre contorno de parcelas/talhões e raster do índice, e escala da rampa de cores formatada em **3 casas decimais**.

### Corrigido
- **Cabeçalhos de Tabelas Vetoriais (`QgsLayoutItemTextTable`) no QGIS 4**: substituição da chamada inexistente `setHeaderBackgroundColor` por `QgsLayoutTableStyle` em `CellStyleGroup.HeaderRow` (`#373A68` com texto branco em negrito e linhas pares `#F8FAFC`), garantindo contraste nítido nas páginas 2..N do laudo.

---

## [0.30.0] — 2026-12-08

### Adicionado
- **Editor Interativo `1D` de Croqui Experimental 2D, Tratamentos e Talhões** (`gui/plot_layout_editor_dialog.py`): alterna entre **Experimento Agronômico** e **Talhões Comerciais** (omitindo `Bloco` e `Tratamento`), permite renomear tratamentos (`T01 → nome real`), configurar colunas `Fator_A`/`Fator_B`, editar grade 2D colorida sincronizada com o canvas do QGIS, casualizar com semente reproduzível (DIC, DBC por linha/coluna, Quadrado Latino e Split-Plot), colar croquis diretamente do Excel (`Ctrl+V`) e gravar transacionalmente preservando todas as colunas `*_Med` já extraídas, com cálculo geodésico de `Area_ha`.
- **Novos Delineamentos Experimentais Nativos em Python** (`core/stats_ops.py` e `03B`):
  - **Quadrado Latino (`DQL`)** balanceado e desbalanceado (MQO Tipo II para Tratamento + Linha + Coluna).
  - **Fatorial Duplo (`A × B` em DIC e DBC)** com desdobramento automático da interação (minúsculas para `A` dentro de `B_j`; MAIÚSCULAS para `B` dentro de `A_i`).
  - **Parcelas Subdivididas (*Split-Plot* em DIC e DBC)** com Erro A (`CVa`), Erro B (`CVb`) e erro composto / graus de liberdade efetivos pela aproximação de **Satterthwaite (1946)**.
  - Pressupostos completos (**Shapiro-Wilk**, **Bartlett** e **Levene pela mediana**), **Tukey-Kramer** para grupos desbalanceados com escolha de nível de significância (`α = 5%` ou `1%`) e gerador completo de scripts `ExpDes.pt` (`dic`, `dbc`, `dql`, `fat2.dic`, `fat2.dbc`, `psub2.dic`, `psub2.dbc`).
- **Produto Único de Relatório — `JSON` Canônico + `PDF Cartográfico Multipáginas (300 DPI)`**:
  - Manifesto estruturado `ReportBundle` Schema 1.0 (`core/report_bundle.py`) com proveniência `SHA-256`, versões do ambiente e metadados descritivos persistidos no projeto QGIS (`.qgz`).
  - Motor cartográfico nativo via `QgsPrintLayout` (`core/cartographic_layout.py`): Página 1 em A4 Paisagem (mapa temático real com grade de coordenadas, seta norte SVG, barra de escala métrica, legenda manual e selo institucional GEMAP/Unioeste com DOI) + Páginas 2..N em A4 Retrato (tabelas vetoriais `QgsLayoutItemTextTable` paginadas e gráficos 300 DPI) + botão **"Abrir no Compositor de Impressão do QGIS"**.
  - Motor gráfico 100% thread-safe (`core/chart_engine.py`, exclusivamente `Figure` + `FigureCanvasAgg`, sem estado global `pyplot`).
- **Assistente Contextual de Estatística (`3A`/`3B`/`3C`)** (`gui/stats_execution_dialog.py`): exibe somente fatores exigidos pelo delineamento escolhido, detecta automaticamente camadas em modo Talhão e executa de forma assíncrona.
- **Motor GeoTIFF Tiled/BigTIFF e Overviews** (`core/tile_engine.py`): grava rasters com `TILED=YES`, `COMPRESS=LZW`, `PREDICTOR=2/3`, `BIGTIFF=IF_SAFER`, leitura por janelas e pirâmides automáticas.
- **Nomes oficiais dos 11 integrantes do GEMAP sincronizados com o ORCID** em `CITATION.cff`, `.zenodo.json` e `README.md`, além de validação cruzada de versão em `scripts/build_zip.py` e novo ícone em alta resolução (`256×256 px`).

### Alterado
- **Exportações `.xlsx` e `.R` agora são opcionais e desativadas por padrão (`EXPORT_XLSX=False`, `EXPORT_R_SCRIPT=False`)** em `02A–02D`, `03B–03D` e nos assistentes contextuais, podendo ser ativadas antes da execução ou disparadas sob demanda pelos painéis de relatório. Planilhas `.xlsx` opcionais agora incluem estilização OpenXML nativa (`xl/styles.xml`, autofiltro e proteção contra injeção de fórmulas).
- Execução das Etapas 2 e 3 migrada para `QgsProcessingAlgRunnerTask` (assíncrona com progresso e cancelamento cooperativo) e persistência de configurações do painel lateral no projeto QGIS (`.qgz`).

### Corrigido
- **`01C` (Importar Polígono):** corrigido erro que subdividia indevidamente uma camada com 1 único polígono comercial mesmo quando `POLY_SUBDIVIDE=False`; agora preserva integralmente geometrias e atributos originais do usuário.
- **Execução dupla no Assistente Contextual (`execution_dialog.py`)**: eliminada a chamada duplicada de `processing.run` no fluxo de execução.
- **Área geodésica em CRS geográfico (`EPSG:4326`/`4674`)**: `compute_pixel_area_m2` usa área elipsoidal real (corrigindo contagem/filtragem de plantas daninhas em graus) e vetorização via LUT + `scipy.ndimage.find_objects` acelera extração zonal para $O(N)$.
- **Histograma Termal (`threshold_dialog.py`)**: converte valores Centikelvin/Decikelvin para `°C` antes do histograma e recorta pela ROI das parcelas selecionadas.
- **Estatística `03C` e `03D`**: escolha paramétrica/não-paramétrica em `03C`/`03D` guiada por Shapiro-Wilk (eliminando inflação de Erro Tipo I por `min(p_t, p_u)`), propagação correta de `design_mode` (DBC vs DIC) na ANOVA da AACVV em `03D`, detecção robusta de banda Alfa (`gdal.GCI_AlphaBand`) e pré-máscara `NoData` antes do cast `float32`.

---

## [0.24.0] — 2026-12-04

### Adicionado
- Integração oficial **GitHub ↔ Zenodo** com arquivo `.zenodo.json` e registro do DOI **`10.5281/zenodo.24841165`** no `README.md`, `CITATION.cff` e `metadata.txt`.
- Registro institucional oficial do **GEMAP — Grupo de Pesquisa em Geoprocessamento, Meio Ambiente e Agricultura de Precisão** (CCA / Unioeste).
- Inclusão dos identificadores **ORCID** das lideranças e equipes de Pós-Graduação e Graduação em Agronomia no `README.md`, `.zenodo.json` e pré-estrutura no `CITATION.cff` (para consolidação nominal na versão `0.5.0`).

---

## [0.23.0] — 2026-12-04

### Adicionado
- **Assistente de Execução Contextual (Opção A)** (`gui/execution_dialog.py`): ao acionar a Etapa 2, abre uma janela enxuta contendo apenas as opções pertinentes à fonte, bandas físicas reais, sensor, perfil agronômico e presença de camada de parcelas — preservando o acesso ao diálogo clássico do Processing pelo botão *"Modo Avançado (Processing)"*.
- **Motor de Regras Contextuais** (`core/workflow_specs.py`): filtra índices espectrais fisicamente possíveis com base nas bandas reais da imagem (ex.: oculta `NIR`/`RE` em ortofotos WebODM RGB; oculta `EXGR`/`GLI`/`EXG`/`VARI`/`BI` em pastas Mavic 3M sem banda Azul; oculta `NDRE`/`CIRE` em RGN de 3 bandas sem `RedEdge`).
- **Travamento inteligente no Painel Lateral** (`gui/main_dialog.py`): desabilita automaticamente sensores e perfis incompatíveis com a fonte selecionada na Etapa 1.
- Controle explícito `CALC_TEMP_C` na ferramenta `02B` (Termal DJI / CWSI) e `CALC_FCV` na ferramenta `02C` (Plantas Daninhas).
- Documentação completa para GitHub e `plugins.qgis.org` (`README.md`, `LICENSE` GPL-3.0, `CITATION.cff`, `docs/manual_usuario.md`, `docs/fundamentacao_metodologica.md`, `docs/exemplos/`), suíte portável `pytest` e automação CI/Release.

### Corrigido
- **Cálculo estrito apenas das opções marcadas**: removido na `02A` o comportamento anterior que reinjetava automaticamente todos os índices padrão do perfil cultural mesmo quando o usuário os desmarcava. Agora somente os checkboxes marcados são calculados, e nenhuma execução silenciosa ocorre com zero opções marcadas.
- **Isolamento completo Drone × Sentinel-2**: opções de `BOA_OFFSET_MODE` (`-1000`) e `APPLY_SCL_MASK` são ocultadas e desativadas no backend para ortofotos/bandas de drone; em cenas Sentinel-2 (`10 m/px`), filtros espaciais de drone (`Mediana`/`Sieve`) são desativados e `Remover Solo (Otsu)` inicia desmarcado por padrão para preservar pixels mistos.

---

## [0.22.0] — 2026-12-04

### Adicionado
- **Inspetor Pré-Voo (Pre-Flight QA)** (`core/input_inspector.py`): diagnóstico rápido (`< 50 ms`) de georreferenciamento/SRC, interseção `Raster ∩ Parcelas`, densidade de pixels (`GSD` e `px/parcela`), bloqueio de falsos índices RGB 8-bit e termal 8-bit, saturação radiométrica, detecção de offset `BOA -1000` e nuvens `SCL`.
- **Suporte a Bandas Individuais e Sentinel-2 Copernicus** (`core/band_stacker.py`): descoberta automática em `.SAFE`, `.zip` (leitura direta via `/vsizip/` sem extração) e pastas avulsas, extração automática de data `DDMMAA`, leitura de `<BOA_ADD_OFFSET>` em `MTD_MSIL2A.xml`, máscara de nuvens `SCL` e empilhamento virtual `GDAL VRT` com recorte por ROI.
- **Ferramenta `02D` — Índices / Rasters Já Processados**: importação de 1 ou múltiplos rasters analíticos prontos (`NDVI`, `NDRE`, `CHM`, etc.) com classificação em 3 zonas e saída padronizada para a Etapa 3.
- **Organização Opção B e Agrupamento Sem Conflito** (`core/layer_group_ops.py`): subpastas padronizadas `Rasters/`, `Vetores/GEMAP_<DDMMAA>.gpkg` (GeoPackage multi-tabela consolidado com fallback anti-lock `_r2`/`_r3`) e `Relatorios/`, com inserção de grupo exclusivo no topo da Árvore de Camadas exclusivamente na Main Thread (`postProcessAlgorithm()`).
- Recuo de bordadura interno sempre calculado em projeção métrica UTM (`prepare_metric_buffered_plots`), mesmo quando o raster está em coordenadas geográficas (`EPSG:4326`/`4674`).
- Compatibilidade da ferramenta `03D` (Séries Temporais) com GeoPackages multi-tabela em `Vetores/`.

---

## [0.21.0] — 2026-12-02

### Adicionado
- Camada de compatibilidade **QGIS 3.34 LTR+ e QGIS 4.x (PyQt6 / SIP6 / GDAL 4)** (`core/qt_compat.py`): abstração de `QMetaType.Type`, `QgsVectorFileWriter.create()`, enums escopados Qt6 e `QTextDocument.print`/`print_`.
- Suporte a ANOVA DBC desbalanceada (Soma de Quadrados Parcial Tipo II via MQO) e algoritmo exato de agrupamento de letras por cliques maximais de **Piepho (2004)**.
- Consolidação multi-índice por data em Séries Temporais (`3C`).

### Corrigido
- Normalização radiométrica uniforme em nível de sensor (fator único entre bandas) e preservação de pixels válidos escuros em bandas individuais.
- Rampa de cores térmica/CWSI invertida (verde = dossel frio/hidratado; vermelho = estresse hídrico).
- Ativação completa dos perfis agronômicos 1–6, sanitização segura contra injeção em CSV/R/HTML e exportação `.xlsx` nativa sem dependências externas.

---

## [0.20.1] — 2026-12-02

### Adicionado
- Arquitetura modular completa em 3 etapas (`core/`, `processing/`, `gui/`):
  - Etapa 1: malhas de parcelas `1A` (4 Cantos), `1B` (Dimensões/Ângulo), `1C` (Polígono), data `DD/MM/AA` → `DDMMAA` e recuo de bordadura.
  - Etapa 2: presets de sensor, perfis de cultura, plantas daninhas (`02C`), termal DJI/CWSI (`02B`), ajuste de limiares via histograma e fallback de recorte via `gdal.Warp`.
  - Etapa 3: ANOVA DIC/DBC + Tukey (`03B`), Análise de Talhões sem ANOVA (`03C`), Séries Temporais / AACVV (`03D`), gráficos 300 DPI, `.xlsx`, `.R` (`ExpDes.pt`) e exportação `.PDF` com metadados.
