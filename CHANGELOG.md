# Changelog — GEMAP SR1

Todas as mudanças relevantes deste complemento são registradas neste arquivo, seguindo o formato [Keep a Changelog](https://keepachangelog.com/pt-BR/1.1.0/) e [Versionamento Semântico](https://semver.org/lang/pt-BR/).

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
