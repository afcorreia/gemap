# Manual do Usuário — GEMAP SR1 (v0.50.0)

Este manual descreve o fluxo operacional completo do complemento **GEMAP SR1 (v0.50.0)** no **QGIS 3.34 LTR+** e **QGIS 4.x**, desde a preparação das imagens e edição de talhões/croquis com **Doses Quantitativas e Unidades (`1A–1D`)** até a extração contextual (`02A–02D`) e as análises da Etapa 3 (**`3A` Talhões & ML**, **`3B` Séries Temporais & Manchas Persistentes**, **`3C` Experimentos Qualitativo + Regressão Polinomial**), entregando o produto único **JSON canônico + PDF Cartográfico Multipáginas (300 DPI)** em padrão decimal `pt-BR`.

---

## 1. Visão Geral das 3 Etapas

O painel lateral encaixável (**GEMAP SR1 — Fluxo de Trabalho**) adota o **Modo Talhões Comerciais como padrão** (mantendo integralmente o **Modo Experimental**) e organiza toda a rotina em três blocos sequenciais:

1. **Etapa 1 — Camadas, Talhões e Croqui (`1A–1D`):** escolha da fonte de entrada (Ortofoto Multibanda, Bandas Separadas/Sentinel-2 ou Índice Pronto), delimitação ou importação de talhões comerciais ou parcelas experimentais (`1A–1C`), **Editor Interativo `1D`** (com suporte a **Doses Quantitativas + Unidades**), data da imagem (`DD/MM/AAAA`), recuo de bordadura métrico UTM, **Diagnóstico Pré-Voo (QA)** e agrupamento padronizado de saídas.
2. **Etapa 2 — Sensor, Perfil e Classificação (`02A–02D`):** seleção contextual de sensor/perfil, calibração interativa de limiares no histograma e execução assíncrona via `QgsProcessingAlgRunnerTask` (sem travar o QGIS), gerando GeoTIFF *tiled* LZW + `.qml`, GeoPackage multi-tabela `Vetores/GEMAP_<DDMMAA>.gpkg` e manifesto `Relatorio_Extracao_*.json` com `raster_source`, `qa_summary` e `k_std`.
3. **Etapa 3 — Estatística, Machine Learning e Relatórios Cartográficos:**
   - **`3A` — Análise de Talhões & Machine Learning (`03C`):** descritiva intra-talhão (`IQR`, `IUD%`, zonas, gradiente X/Y), sub-blocos espaciais intra-talhão (`N = 1` ou `N ≥ 2`), tamanhos de efeito, gráfico 2×2 300 DPI e **ML nativo** (**K-Means++ / Silhouette**, **PCA/SVD**, **Moran Global** e **Hotspots Getis-Ord $G_i^*$**).
   - **`3B` — Séries Temporais & Manchas Persistentes (`03D`):** seleção guiada por índice e camadas (datas editáveis `DD/MM/AAAA`), pareamento automático de rasters, malha espacial pareada, mapa `Delta_<INDICE>_<D1>_a_<D2>.tif`, **AACVV** e classificação de **Manchas Persistentes Espaço-Temporais** + agrupamento de trajetórias.
   - **`3C` — Experimentos Agronômicos (`03B`):** **DIC, DBC (Tipo II), Quadrado Latino (`DQL`), Fatorial Duplo (`A × B`) e Split-Plot (Satterthwaite 1946)** para fatores **Qualitativos (Tukey-Kramer / Piepho 2004)** e **Quantitativos (Regressão Polinomial 1º–3º graus, Desvio da Regressão, $R^2$ e Dose Ótima $x^*$)**, com selos de alerta **`⚠ Atenção:`**, entregando **JSON canônico + PDF Cartográfico 300 DPI** (e `.xlsx`/`.R` opcionais).

---

## 2. Etapa 1 — Fontes de Entrada, Talhões, Doses Quantitativas e Pré-Voo (QA)

### 2.1 Tipos de Fonte de Entrada

| Modo na Etapa 1 | O que aceita | Comportamento Automático |
| :--- | :--- | :--- |
| **Ortofoto / Raster Multibanda (Projeto)** | Ortomosaicos GeoTIFF já carregados no QGIS (**Agisoft Metashape** RGB/multiespectral, WebODM RGB/RGN, DJI Termal, stacks orbitais). | Filtra sensores compatíveis com as bandas físicas reais, detecta banda Alfa (`GCI_AlphaBand`) e reconhece ortomosaicos termais de 1 banda (`Float32`/`UInt16`). |
| **Bandas Separadas / Sentinel-2 (`.SAFE`, `.zip` ou pasta)** | Pasta `.SAFE`, arquivo `.zip` direto do **Copernicus Browser** (lido via `/vsizip/` sem descompactar) ou pasta com bandas individuais (Sentinel-2 `B02/B03/B04/B05/B08/B8A/SCL` ou Mavic 3M / MicaSense `MS_G/MS_R/MS_RE/MS_NIR`). | Descobre bandas pelo nome, extrai a data `DD/MM/AAAA` automaticamente, lê `<BOA_ADD_OFFSET>` em `MTD_MSIL2A.xml`, trava o sensor correto e monta um **Raster Virtual (`GDAL VRT`)** instantâneo. |
| **Índice / Raster Já Processado (`02D`)** | 1 ou múltiplos rasters contínuos de 1 banda já calculados externamente (`NDVI`, `NDRE`, `OSAVI`, `CHM`, `LAI`, etc.). | Infere o código do índice pelo nome da camada, bloqueia imagens visuais RGB 8-bit usadas por engano e classifica diretamente em 3 zonas compatíveis com a Etapa 3. |

### 2.2 Delimitação de Talhões Comerciais, Parcelas Experimentais e Doses Quantitativas (`1A–1D`)

- **Modo Talhões Comerciais (padrão desde `v0.41.0`):** cria ou importa polígonos comerciais com `Plot_ID`, `Talhao`, `Cultivar`, `Safra`, `Zona_Manejo`, `Area_ha` e `Codigo` (sem colunas experimentais `Bloco`/`Tratamento`). Em **`01C` (Polígono)**, `Subdividir` inicia desmarcado para preservar geometrias e atributos originais de 1 ou vários talhões.
- **Modo Experimento Agronômico (`1A`, `1B`, `1C` e Editor `1D`):**
  - **1A — 4 Cantos:** clique nos 4 vértices externos da área no mapa (`1 → 2 → 3 → 4`; `ESC`/botão direito cancela) e configure linhas (blocos), colunas, tratamentos e semente de casualização (`RANDOM_SEED`).
  - **1B — Dimensões:** gera a malha por largura, comprimento, corredor/espaçamento, azimute e ponto de origem.
  - **1C — Polígono:** importa ou subdivide uma camada poligonal existente adicionando campos padronizados ausentes e `Area_ha` geodésica (`QgsDistanceArea`).
  - **Tratamentos Quantitativos (Doses + Unidades — `v0.50.0`):**
    - Em `01A–01C` (parâmetros `TRAT_NATURE`, `DOSE_VALUES`, `DOSE_UNIT`) e no **Editor Interativo `1D`**, escolha entre **Qualitativo (`T1, T2...`)** ou **Quantitativo (Doses + Unidade)**.
    - Informe a sequência de doses separada por `;`, `,` ou espaço (aceitando vírgula decimal brasileira, ex.: `0; 50; 100; 150; 200` ou `0; 2,5; 5; 7,5; 10`) e selecione uma das **18 unidades pré-configuradas** (`kg/ha`, `L/ha`, `t/ha`, `g/L`, `mL/ha`, `mL/L`, `g/planta`, `mg/L`, `dias`, `horas`, `DAS`, `DAE`, `DAP`, `mm`, `%`, `plantas/m`, `sementes/m`) ou digite qualquer unidade personalizada.
    - O plugin substitui automaticamente os rótulos genéricos `T1, T2...` por rótulos limpos (`0 kg/ha`, `50 kg/ha`, `100 kg/ha`...) na coluna `Tratamento` e grava `Trat_Tipo = "Quantitativo"`, `Dose_Val` (`Double`) e `Dose_Unid` (`String`).
    - Em **Fatorial Duplo / Split-Plot** no Editor `1D`, `Fator_A` e `Fator_B` podem ser configurados independentemente como **Qualitativo** ou **Quantitativo** (gravando `FatorA_Tipo/Val/Unid` e `FatorB_Tipo/Val/Unid`).
  - **Editor Interativo `1D`:** permite editar a matriz 2D colorida sincronizada com o mapa do QGIS, sortear croquis (DIC, DBC, DQL, Split-Plot), **colar diretamente do Excel (`Ctrl+V`)** e salvar transacionalmente preservando todas as colunas `*_Med` já extraídas.
- **Data da Imagem (`DD/MM/AAAA`):** exibida em formato brasileiro completo (`DD/MM/AAAA`) nos painéis, gráficos e PDFs, mantendo a tag compacta segura `DDMMAA` nos nomes de arquivos e tabelas (ex.: `26/10/2026` → `EXGR_261026`).
- **Recuo de bordadura (m):** aplica buffer negativo interno em projeção métrica UTM temporária mesmo quando o raster está em `EPSG:4326`/`4674`, sem alterar o vetor original.

### 2.3 Guia do Diagnóstico Pré-Voo (Pre-Flight QA)

A barra de diagnóstico na Etapa 1 verifica a entrada em `< 50 ms` e grava o resumo (`qa_summary` + `raster_source`) no manifesto JSON para exibição na **Prancha Cartográfica (Pág. 1)** e no **Laudo Técnico (Pág. 2)**:

| Nível | Categoria | O que detecta | Ação recomendada / automática |
| :---: | :--- | :--- | :--- |
| 🔴 **BLOQUEIO** | **SRC** | Imagem sem georreferenciamento ou sem interseção com as parcelas/talhões. | Conferir SRC / fuso UTM (ex.: `SIRGAS 2000 / UTM`). |
| 🔴 **BLOQUEIO** | **Radiometria** | Imagem visual RGB/RGBA 8-bit informada como *Índice Pronto* (`02D`) ou 8-bit como *Termal* (`02B`). | Usar o GeoTIFF analítico (`Float32`/`Int16`/`UInt16`). |
| 🔴 **BLOQUEIO** | **Densidade** | Área útil `< 0,8 px/parcela` ou `GSD ≥ 0,50 m` na ferramenta de Plantas Daninhas (`02C`). | Usar ortomosaico de maior resolução espacial ou unidades compatíveis com o GSD. |
| 🟡 **ALERTA** | **Densidade** | `< 15 px/parcela` ou cena orbital (`GSD ≥ 1 m`). | Desativa filtros de drone (`Mediana`/`Sieve`) e ativa rasterização `all_touched` (`< 9 px/parcela`). |
| 🟡 **ALERTA** | **Nuvens (SCL)** | Cobertura de nuvens/sombras na banda `SCL` do Sentinel-2. | Ativa automaticamente a máscara de nuvens `SCL` no Assistente Contextual. |
| 🟡 **ALERTA** | **Radiometria** | Saturação (`> 5%`) ou `NoData` elevado na ROI. | Verificar exposição da câmera ou nuvens na cena. |

---

## 3. Etapa 2 — Assistente Contextual, Limiares e Organização das Saídas

### 3.1 Ajuste de Limiares via Histograma
Clique em **Definir Limiares (Histograma)** para inspecionar a distribuição real na ROI:
- **Corte Simétrico (`Média ± k·DP`, padrão `k = 0,5`):** **Baixo** `< Média − k·DP`, **Médio** `Média ± k·DP`, **Alto** `> Média + k·DP`. O valor real de `k` (`k_std`) é propagado ao manifesto JSON e exibido automaticamente no quadro **`COMO LER OS RÓTULOS NO MAPA`** da Prancha.
- **Corte Manual Assimétrico:** ajuste direto de $L_1 < L_2$ no histograma.

### 3.2 Nomenclatura Canônica e Estrutura de Pastas

```text
Pasta_de_Resultados/
├── Rasters/
│   ├── EXGR_261026.tif                       # GeoTIFF Float32 Tiled (LZW, BIGTIFF=IF_SAFER, NoData=-9999)
│   ├── EXGR_261026.qml                       # Estilo RdYlGn (invertido para TempC/CWSI)
│   ├── Delta_EXGR_261026_a_101126.tif        # Diferença temporal (3B / 03D)
│   ├── Zonas_ML_EXGR_261026.tif              # Zonas K-Means++ (3A / 03C)
│   ├── Manchas_GiStar_EXGR_261026.tif        # Hotspots Getis-Ord Gi* (3A / 03C)
│   └── Manchas_Persistentes_EXGR_*.tif       # Persistência Espaço-Temporal (3B / 03D)
├── Vetores/
│   └── GEMAP_261026.gpkg                     # GeoPackage multi-tabela (<INDICE>_<DATA>, rollover _r2 anti-lock)
└── Relatorios/
    ├── Relatorio_*.json                      # Manifesto canônico Schema 1.0 (ponto decimal + SHA-256 + QA)
    ├── Relatorio_*.pdf                       # PDF Cartográfico Multipáginas 300 DPI (vírgula decimal pt-BR)
    ├── *.png                                 # Gráficos científicos 300 DPI (vírgula decimal pt-BR)
    ├── *.xlsx                                # [Opcional — False por padrão] Planilha OpenXML (ponto decimal)
    └── *.R / *.csv                           # [Opcional — False por padrão] Script ExpDes.pt (ponto decimal)
```

> **Regra de Formatação Decimal (`v0.42.1+`):** a **vírgula decimal (`pt-BR`)** é aplicada **exclusivamente** na camada de apresentação (**PDF Cartográfico, relatórios HTML/PDF, gráficos PNG e tabelas na GUI**). Todos os arquivos de dados e código (`.csv`, `.xlsx`, `.gpkg`, `.json` e `.R`) mantêm estritamente o **ponto decimal** para compatibilidade total com R, Python, QGIS e Excel.

### 3.3 Dicionário Completo de Colunas (GeoPackage e `.xlsx`)

| Coluna | Tipo | Descrição |
| :--- | :--- | :--- |
| `Plot_ID` | Inteiro | Identificador único sequencial da parcela ou talhão. |
| `Bloco` | Texto | Identificador do bloco experimental (`B01`, `B02`, …) — modo Experimento. |
| `Tratamento` / `Trat_Cod` | Texto | Rótulo do tratamento (ex.: `T01`, `Testemunha`, `50 kg/ha`, `100 kg/ha`) e código curto — modo Experimento. |
| `Trat_Tipo` | Texto | Natureza do tratamento (`"Qualitativo"` ou `"Quantitativo"`) — `v0.50.0`. |
| `Dose_Val` | Real | Valor numérico da dose (em ponto decimal; nulo se qualitativo) — `v0.50.0`. |
| `Dose_Unid` | Texto | Unidade agronômica da dose (ex.: `kg/ha`, `L/ha`, `DAS`) — `v0.50.0`. |
| `Fator_A` / `Fator_B` | Texto | Níveis dos fatores A e B em Fatorial Duplo / Split-Plot. |
| `FatorA_Tipo` / `FatorA_Val` / `FatorA_Unid` | Texto / Real / Texto | Natureza, valor numérico da dose e unidade do Fator A (opcional, `v0.50.0`). |
| `FatorB_Tipo` / `FatorB_Val` / `FatorB_Unid` | Texto / Real / Texto | Natureza, valor numérico da dose e unidade do Fator B (opcional, `v0.50.0`). |
| `Talhao` / `Cultivar` / `Safra` / `Zona_Manejo` | Texto | Identificação comercial no modo Talhões Comerciais (sem `Bloco`/`Tratamento`). |
| `Area_ha` | Real (ha) | Área geodésica/elipsoidal real em hectares (`QgsDistanceArea`). |
| `Codigo` | Texto | Código composto `P001_B01_T01` (Experimento) ou `TAL_001` (Talhão). |
| `FCV_Pct` / `Solo_Sup_Pct` | Real (%) | Fração de Cobertura Vegetal e percentual de solo suprimido/exposto pela máscara de Otsu (`100 - FCV_Pct`). |
| `<IDX>_Med` / `<IDX>_Mdn` / `<IDX>_DP` | Real | Média, mediana e desvio-padrão intra-unidade dos pixels válidos. |
| `<IDX>_Min` / `<IDX>_Max` / `<IDX>_P10` / `<IDX>_P90` | Real | Extremos e percentis 10% e 90%. |
| `<IDX>_IUD` | Real (%) | Índice de Uniformidade de Dossel ponderado pela FCV (`0%` a `100%`). |
| `<IDX>_P_Baixo` / `_P_Medio` / `_P_Alto` | Real (%) | Percentuais de área classificados nas zonas **Baixo**, **Médio** e **Alto**. |
| `Dan_Cont` / `Dan_Area_m2` / `Dan_Pct` | Inteiro / Real | Contagem de focos, área infestada (`m²`) e cobertura (`%`) de plantas daninhas (`02C`). |
| `Label_X`, `Label_Y`, `Rotulo` | Real / Texto | Centroide interno (`pointOnSurface`) e rótulo compacto (`ID (Média)` + `A/M/B%`). |

---

## 4. Etapa 3 — Talhões & ML (`3A`), Séries (`3B`) e Experimentos (`3C`)

### 4.1 `3A` — Análise de Talhões Comerciais & Machine Learning (`03C`)
- **Dentro de Cada Talhão:** estatística descritiva (`N`, Média, Mediana, DP, CV%, P10, P90, IQR, IUD%, zonas B/M/A, gradientes $r_X$/$r_Y$) e **subamostragem espacial em sub-blocos intra-talhão** quando há apenas 1 polígono por talhão (`N = 1`), viabilizando boxplots, testes e autocorrelação espacial.
- **Entre Talhões:** Welch *t* / Mann-Whitney U ($k = 2$, guiado por Shapiro-Wilk) ou Kruskal-Wallis + Holm ($k \ge 3$), com **tamanhos de efeito** ($\varepsilon^2$, Cliff's $\delta$, Hedges' $g$, $V$ de Cramér) e **gráfico composto 2×2 em 300 DPI**.
- **Machine Learning Nativo (`core/ml_ops.py`, NumPy/SciPy puro):**
  - **Zonas de Manejo (K-Means++):** seleciona automaticamente $k \in [2..5]$ maximizando o índice de **Silhouette**, gera diagnósticos **PCA (SVD)** e exporta `Zonas_ML_<INDICE>_<DATA>.tif`.
  - **Autocorrelação e Manchas Espaciais:** calcula **Moran Global** ($I, z, p$) e **Getis-Ord $G_i^*$** (Coldspots/Hotspots 95% e 99% + LISA), exportando `Manchas_GiStar_<INDICE>_<DATA>.tif`.

### 4.2 `3B` — Séries Temporais Multi-Datas & Manchas Persistentes (`03D`)
- **Seleção Guiada:** escolha o **Índice** e marque as camadas de `2+` datas na tabela interativa (com edição de data `DD/MM/AAAA` e pareamento automático exato dos rasters `.tif`).
- **Inferência Intra-Talhão e Mapa `Δ`:** cria malha espacial pareada intra-talhão (*t* pareado, Wilcoxon, Friedman + Holm, correlação de estabilidade espacial $r$, com fallback $\chi^2$ de transição de zonas), calcula taxa diária ($\Delta/\text{dia}$) e **AACVV** (com ANOVA da AACVV quando experimental), e gera o raster divergente **`Delta_<INDICE>_<D1>_a_<D2>.tif`**.
- **Manchas Persistentes Espaço-Temporais:** classifica a dinâmica multitemporal pixel a pixel em 6 classes (**Crônica Baixa**, **Queda/Degradação**, **Instável**, **Estável**, **Ganho Progressivo**, **Alto Persistente**) e agrupa trajetórias temporais via K-Means++, carregando `Manchas_Persistentes_*.tif` automaticamente no QGIS.

### 4.3 `3C` — Estatística Experimental: Qualitativo + Regressão Polinomial (`03B`)
- **Delineamentos suportados:** **DIC**, **DBC** (balanceado & MQO Tipo II), **Quadrado Latino (`DQL`)**, **Fatorial Duplo (`A × B` em DIC/DBC)** e **Parcelas Subdivididas (*Split-Plot* em DIC/DBC com Satterthwaite 1946)**.
- **Detecção automática e override manual (`v0.50.0`):** ao selecionar a camada no Assistente `3C`, o plugin detecta automaticamente se os tratamentos (ou `Fator_A`/`Fator_B`) são **Qualitativos** ou **Quantitativos (Doses + Unidade)**, permitindo override manual da natureza, do grau polinomial máximo (`Automático até 3º grau`, `Linear`, `Quadrático`, `Cúbico`) e da unidade da dose.
- **Fatores Qualitativos:** ANOVA completa + **Shapiro-Wilk**, **Bartlett**, **Levene** + **Tukey-Kramer** (`α = 5%` ou `1%`) com letras exatas (**Piepho, 2004**).
- **Fatores Quantitativos (Regressão Polinomial):**
  - Executa ANOVA completa + **Desdobramento da Regressão Polinomial (1º, 2º e 3º graus)** e **Desvio da Regressão (Lack of Fit)** testados contra `QM_Erro`/`GL_Erro` (incluindo Erro A, Erro B e Satterthwaite em Split-Plot).
  - Calcula **$R^2$**, **$R^2_{\text{aj}}$**, **$R^2_{\text{total}}$**, **RMSE**, **Equação Ajustada** em `pt-BR` e **Dose Ótima ($x^*$, $\hat{y}^*$, Máximo/Mínimo)** indicando claramente se está **dentro** ou **fora** da faixa de doses testada.
  - Em **Fatorial Duplo / Split-Plot**: ajusta regressões para efeitos principais (`main_A`, `main_B`) quando a interação é não significativa, ou realiza o **desdobramento quantitativo por nível** (`A_within_B`, `B_within_A`) quando a interação é significativa.
  - Gera gráficos 300 DPI de **Curva de Regressão Polinomial** (e multi-curvas em fatorial) com pontos observados, médias ± DP, equação, $R^2$, $p$ e marcador de Dose Ótima $x^*$.

### 4.4 Prancha Cartográfica (Pág. 1), Guia de Rótulos e Alertas `⚠ Atenção:`
- **Prancha A4 Paisagem (Página 1 — 6 blocos sem sobreposição):**
  1. **Cabeçalho Institucional** (`GEMAP SR1 v0.50.0` / `GEMAP / CCA / Unioeste`).
  2. **Descrição do Estudo:** `Responsável Técnico`, `Instituição de Pesquisa`, Projeto, Local, Cultivo, Terreno/Solo, **Data (`DD/MM/AAAA`)**, SRC e **Fonte Raster**.
  3. **Qualidade da Imagem Raster (QA Pré-Voo):** selo de status (`OK`/`ALERTAS`/`CRÍTICO`), GSD, `px/talhão` ou `px/parc.`, bandas/tipo de dado, `NoData`, saturação, nuvens `SCL` e `BOA -1000`.
  4. **Legenda (`DejaVu Sans`, vírgula decimal) + Ficha Técnica Dinâmica do Índice:** fórmula matemática, base lógica e referência científica.
  5. **`COMO LER OS RÓTULOS NO MAPA`:** explica `ID (Média)`, classes `Baixo (< Média − k·DP)`, `Médio (±k·DP)` e `Alto (> Média + k·DP)` exibindo o **`k` real** do estudo, e `Solo (%)` = fração exposta/suprimida pela máscara de Otsu.
  6. **Carimbo de Auditoria:** `DOI: 10.5281/zenodo.24841165`, hash `SHA-256` e `Gerado em: DD/MM/AAAA HH:MM:SS`.
- **Alertas Visuais de Pressupostos (`⚠ Atenção:`):** exibidos automaticamente como quadros destacados (vermelho/âmbar/azul) nas Páginas 2..N do PDF, nos visualizadores GUI e no rodapé dos gráficos sempre que houver violação de normalidade (`Shapiro-Wilk p < 0,05`), heterogeneidade (`Levene`/`Bartlett p < 0,05`), $n < 3$, CV elevado (`> 30,0%`), desbalanceamento, **Desvio da Regressão significativo (`p < 0,05`)**, **Dose Ótima extrapolada** ou $R^2 < 0,70$.
- **Exportações Opcionais (`.xlsx` e `.R`):** desativadas por padrão (`False`). Quando ativadas em ensaios quantitativos, o script `.R` (`ExpDes.pt`) inclui coluna numérica `Dose` em ponto decimal e `quali = FALSE` (ou `quali = c(a_quali, b_quali)` em Fatorial/Split-Plot), e a planilha `.xlsx` inclui as abas `Regressao_Polinomial` e `Desdobr_Quantitativo` com ponto decimal preservado.
