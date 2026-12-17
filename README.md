# GEMAP SR1 — Fenotipagem Agrícola, Sensoriamento Remoto, Machine Learning e Estatística para QGIS

[![Versão](https://img.shields.io/badge/vers%C3%A3o-0.50.0-157006.svg)](https://github.com/afcorreia/gemap/releases)
[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.24841165.svg)](https://doi.org/10.5281/zenodo.24841165)
[![QGIS](https://img.shields.io/badge/QGIS-3.34%20LTR%2B%20%7C%204.x%20(Qt6)-373A68.svg)](https://qgis.org/)
[![Licença](https://img.shields.io/badge/licen%C3%A7a-GPL--3.0--or--later-B0284B.svg)](LICENSE)
[![ORCID](https://img.shields.io/badge/ORCID-0000--0001--8020--5425-A6CE39.svg)](https://orcid.org/0000-0001-8020-5425)

> **Desenvolvido pelo GEMAP — Grupo de Pesquisa em Geoprocessamento, Meio Ambiente e Agricultura de Precisão**  
> Centro de Ciências Agrárias (CCA) • Universidade Estadual do Oeste do Paraná (**Unioeste**) — Campus Marechal Cândido Rondon (PR, Brasil).

---

### English Overview
**GEMAP SR1 (v0.50.0)** is an open-source Processing & GUI plugin for **QGIS 3.34 LTR+ and QGIS 4.x (PyQt6 / GDAL 4)** designed for precision agriculture, high-throughput field phenotyping, spatial Machine Learning, and reproducible agronomic statistics. Defaulting to **Commercial Fields (`Talhões`)** while preserving full **Experimental Designs**, it integrates plot and field delineation (`1A–1C`), an interactive **1D 2D Plot Layout & Commercial Fields Editor** (supporting **Quantitative Doses + Units**, `Trat_Tipo`/`Dose_Val`/`Dose_Unid`, `Factor_A`/`Factor_B`, seeded randomization, Excel clipboard paste, and ellipsoidal `Area_ha`), fast pre-flight QA inspection (`CRS`, `GSD`/pixel density, radiometry, and `SCL` clouds), tiled/BigTIFF asynchronous extraction (`QgsProcessingAlgRunnerTask`) of 13 spectral indices (UAV RGB/multispectral — including **Agisoft Metashape**, WebODM, DJI Mavic 3M/MicaSense — and Copernicus Sentinel-2 `.SAFE`/`.zip` via GDAL `VRT` with `BOA -1000` compensation), isolated weed detection, DJI thermal / `CWSI` processing, and pre-computed index ingestion. Stage 3 delivers **(3A) Commercial Fields & Native Machine Learning** (pure NumPy/SciPy `K-Means++` with Silhouette auto-selection, `PCA/SVD`, `Global Moran's I`, `Getis-Ord Gi*` hotspots, intra-field spatial sub-blocks even for `N = 1`, and effect sizes), **(3B) Multi-Date Time-Series & Persistent Spatiotemporal Patches** (`Δ` rasters, paired spatial meshes, `AACVV`, and trajectory clustering), and **(3C) Experimental Statistics** (**CRD `DIC`, RCBD `DBC`, Latin Square `DQL`, Two-Way Factorial `A × B`, and Split-Plot with Satterthwaite 1946**) supporting both **Qualitative (Tukey-Kramer / Piepho 2004)** and **Quantitative Polynomial Regression (1st–3rd degree orthogonal/sequential ANOVA, Lack of Fit, $R^2$, optimal dose $x^*$, and factorial slicing)** with automatic visual assumption alerts (`⚠ Atenção:`). Results are delivered as a unified product — **canonical audit `JSON` (Schema 1.0) + 300 DPI multi-page Cartographic `PDF` via native `QgsPrintLayout`** with Brazilian Portuguese decimal commas (`pt-BR`) exclusively in PDF/HTML/charts (while keeping decimal dots intact in `.csv`, `.xlsx`, `.gpkg`, `.json`, and `.R` scripts), `DD/MM/YYYY` dates, Raster Source & QA summary blocks, dynamic index formula cards, and a map label guide (`COMO LER OS RÓTULOS NO MAPA`).

---

## Fluxo de Trabalho Integrado em 3 Etapas

```mermaid
flowchart LR
    E1["Etapa 1: Camadas, Talhões e Croqui (1A–1D)<br/>Ortofoto (Metashape/WebODM) | Sentinel-2 .SAFE/.zip | Índice Pronto<br/>Talhões (padrão) ou Experimento (Quali / Doses + Unid.) + Editor 1D + QA"] --> E2["Etapa 2: Assistente Contextual Assíncrono<br/>02A Espectral | 02B Termal/CWSI<br/>02C Daninhas | 02D Índice Pronto"]
    E2 --> OUT["Saídas Padronizadas (&lt;INDICE&gt;_&lt;DATA&gt;)<br/>Rasters/ (GeoTIFF Tiled + .qml)<br/>Vetores/GEMAP_DDMMAA.gpkg<br/>Relatorios/ (.json + QA + k_std)"]
    OUT --> E3["Etapa 3: Estatística, ML & Relatório Cartográfico<br/>3A Talhões & ML (K-Means++/Gi*/Moran)<br/>3B Séries Temporais & Manchas Persistentes<br/>3C Experimentos (Qualitativo + Regressão Polinomial)<br/>JSON Canônico + PDF Cartográfico 300 DPI (pt-BR)"]
```

| Etapa | Ferramentas (Processing IDs / GUI) | Principais Recursos (v0.50.0) |
| :--- | :--- | :--- |
| **1. Camadas, Talhões e Croqui** | `01A` (`fieldshape_4pts`)<br>`01B` (`fieldshape_dims`)<br>`01C` (`fieldshape_poly`)<br>**`1D` (`PlotLayoutEditorDialog`)** | • 3 fontes de entrada: Ortofoto Multibanda (Agisoft Metashape, WebODM, DJI Termal, etc.), Bandas Separadas/Sentinel-2 (`.SAFE`/`.zip`/pasta) ou Índice Pronto (`02D`).<br>• **Modo Talhões Comerciais como padrão** em todo o complemento, preservando integralmente o **Modo Experimental**.<br>• **Doses Quantitativas e Unidades (`v0.50.0`)**: em `01A–01C` e no **Editor Interativo `1D`**, configure tratamentos ou fatores `Fator_A`/`Fator_B` como **Qualitativo (`T1, T2...`)** ou **Quantitativo (`0; 50; 100; 150; 200` + unidade `kg/ha`, `L/ha`, `t/ha`, `g/L`, `DAS`, etc., ou unidade livre)**, gravando `Trat_Tipo`, `Dose_Val`, `Dose_Unid` (`FatorA_*`/`FatorB_*`) e rótulos limpos (`50 kg/ha`) com colagem do Excel (`Ctrl+V`) e `Area_ha` geodésica.<br>• **Inspetor Pré-Voo (`< 50 ms`)**: valida SRC, interseção, densidade (`px/talhão` ou `px/parcela`), radiometria, saturação, offset `BOA -1000` e nuvens `SCL`. |
| **2. Extração Contextual e Classificação** | `02A` (`unified_pipeline`)<br>`02B` (`dji_thermal_pipeline`)<br>`02C` (`weeds_pipeline`)<br>`02D` (`precomputed_index_pipeline`) | • **Execução assíncrona** via `QgsProcessingAlgRunnerTask` (sem congelar o QGIS), GeoTIFF otimizado (`TILED=YES`, `LZW`, `BIGTIFF=IF_SAFER`, pirâmides), estatística zonal vetorizada $O(N)$ (`scipy.ndimage.find_objects`) e área geodésica em `EPSG:4326`/`4674`.<br>• **Nomenclatura canônica `<INDICE>_<DATA>`** (`EXGR_261026`, `TempC_150626`, `CWSI_150626`, `Daninhas_200126`), atualização *in-place* na árvore do QGIS sem duplicações e pareamento exato vetor↔raster sem colisão de prefixos (`NDVI` ≠ `GNDVI`, `EXG` ≠ `EXGR`).<br>• 13 índices espectrais, perfis culturais (`1–6`), plantas daninhas (`02C`), termal DJI/CWSI (`02B`) e índices prontos (`02D`).<br>• Grava manifesto `Relatorio_Extracao_*.json` contendo `raster_source`, `qa_summary` e `k_std`; `.xlsx` opcional (desativado por padrão). |
| **3. Estatística, ML e Relatório Cartográfico** | **3A:** `03C` (`field_plot_stats_pipeline`)<br>**3B:** `03D` (`time_series_pipeline`)<br>**3C:** `03B` (`stats_graphics_pipeline`) | • **3A — Talhões Comerciais & Machine Learning Nativo (`03C`)**: descritiva intra-talhão (`IQR`, `IUD%`, zonas, gradiente X/Y), sub-blocos espaciais intra-talhão viabilizando inferência mesmo com `N = 1` polígono/talhão, tamanhos de efeito ($\varepsilon^2$, Cliff's $\delta$, Hedges' $g$, $V$ de Cramér), gráfico 2×2 300 DPI e **ML nativo em NumPy/SciPy** (**K-Means++** com escolha automática de $k \in [2..5]$ via *Silhouette*, **PCA/SVD**, **Moran Global** e manchas **Getis-Ord $G_i^*$**).<br>• **3B — Séries Temporais & Manchas Persistentes (`03D`)**: seleção guiada por índice e camadas (datas editáveis `DD/MM/AAAA`), malha espacial pareada intra-talhão (*t* pareado, Wilcoxon, Friedman + Holm, correlação espacial $r$), mapa raster `Delta_<INDICE>_<D1>_a_<D2>.tif`, **AACVV**, classificação de **Manchas Persistentes Espaço-Temporais** (Crônica Baixa, Queda, Instável, Estável, Ganho, Alto Persistente) e agrupamento de trajetórias.<br>• **3C — Experimentos Qualitativos + Regressão Polinomial (`03B`)**: motor nativo Python para **DIC**, **DBC** (balanceado & MQO Tipo II), **Quadrado Latino (`DQL`)**, **Fatorial Duplo (`A × B`)** e **Split-Plot (Satterthwaite, 1946)**; pressupostos (**Shapiro-Wilk**, **Bartlett**, **Levene**), **Tukey-Kramer** (`α = 5%` ou `1%`) com letras exatas (**Piepho, 2004**) para fatores qualitativos e **Regressão Polinomial (1º, 2º e 3º graus)** para fatores quantitativos (unifatorial, fatorial e split-plot) com decomposição sequencial/ortogonal da SQ, **Desvio da Regressão (Lack of Fit)**, $R^2$, $R^2_{\text{aj}}$, RMSE, **Dose Ótima ($x^*$, Máximo/Mínimo)**, gráficos 300 DPI de curva ajustada e selos visuais **`⚠ Atenção:`** (`assumption_alerts`).<br>• **Produto Único de Relatório**: **JSON canônico (Schema 1.0)** + **PDF Cartográfico Multipáginas 300 DPI** via `QgsPrintLayout` nativo com **vírgula decimal `pt-BR` exclusiva no PDF/HTML/gráficos** (mantendo ponto decimal em `.csv`, `.xlsx`, `.gpkg`, `.json` e `.R`), datas **`DD/MM/AAAA`**, 6 blocos balanceados na Prancha Pág. 1 (incluindo **Fonte do Raster**, **Qualidade da Imagem — QA**, ficha técnica dinâmica do índice e quadro **`COMO LER OS RÓTULOS NO MAPA`** com `k` real e `Solo % Otsu`), botão **"Abrir no Compositor de Impressão do QGIS"** e `.xlsx`/`.R` (`ExpDes.pt` com `quali = FALSE` em doses) como **exportações opcionais** (`False` por padrão). |

---

## Estudo de Caso em Destaque

> 🛸 **Novo Tutorial Passo a Passo (`v0.50.0`):** [**Caso 1 — Do Ortomosaico no Agisoft Metashape à Regressão Polinomial de Doses e Relatório Cartográfico**](docs/exemplos/caso_01_agisoft_metashape.md)  
> Fluxo completo desde a exportação correta do ortomosaico no **Agisoft Metashape** (`GeoTIFF/BigTIFF`, `SIRGAS 2000 / UTM`, calibração radiométrica e bandas) até a criação de parcelas com **Doses de Nitrogênio (`0; 50; 100; 150; 200 kg/ha`)**, extração de índices (`02A`), ajuste de **Regressão Polinomial com Dose Ótima ($x^*$)** (`3C / 03B`) e leitura da Prancha Cartográfica 300 DPI.

---

## Requisitos e Instalação

### Requisitos
- **QGIS 3.34 LTR** ou superior — validado em **QGIS 4.2.3 (PyQt6 / GDAL 4 / Python 3.12–3.14)**.
- Nenhuma dependência externa extra além do ambiente Python padrão do QGIS (`PyQt`, `GDAL/OGR`, `NumPy`, `SciPy`, `Matplotlib`).

### Instalação a partir do pacote `.zip`
1. Baixe o arquivo `gemap_sr1_v0.50.0.zip` na aba [**Releases**](https://github.com/afcorreia/gemap/releases).
2. No QGIS, acesse **Complementos → Gerenciar e Instalar Complementos… → Instalar a partir do ZIP**.
3. Selecione o arquivo `.zip` baixado e clique em **Instalar Complemento**.
4. O painel lateral é aberto pelo botão **GEMAP SR1** na barra de ferramentas ou em **Complementos → GEMAP SR1**, e todas as 10 ferramentas ficam registradas na **Caixa de Ferramentas de Processamento**.

---

## Documentação Detalhada

- [**Manual do Usuário e Dicionário de Dados**](docs/manual_usuario.md) — guia passo a passo das Etapas 1 (`1A–1D`), 2 e 3 (`3A Talhões & ML`, `3B Séries & Manchas Persistentes`, `3C Experimentos Qualitativo + Regressão Polinomial`), convenções `DD/MM/AAAA` e vírgula `pt-BR`, guia de rótulos na prancha, alertas `⚠ Atenção:` e dicionário completo de colunas.
- [**Fundamentação Metodológica e Equações**](docs/fundamentacao_metodologica.md) — equações espectrais (13 índices), normalização radiométrica (`BOA -1000` e `SCL`), termografia/CWSI, Otsu, plantas daninhas, estatística experimental (`DIC`, `DBC` Tipo II, `DQL`, `Fatorial Duplo`, `Split-Plot` + Satterthwaite 1946, **Regressão Polinomial Ortogonal/Sequencial**, **Desvio da Regressão / Lack of Fit**, **Ponto Ótimo $x^*$**), **K-Means++ / Silhouette / PCA (SVD)**, **Moran's I & Getis-Ord $G_i^*$** e **Persistência Espaço-Temporal** com referências bibliográficas.
- [**Exemplos Práticos e Tutoriais**](docs/exemplos/README.md) — inclui o [**Caso 1 — Agisoft Metashape (Doses Quantitativas, Regressão Polinomial e Zonas ML)**](docs/exemplos/caso_01_agisoft_metashape.md).
- [**Histórico de Versões (Changelog)**](CHANGELOG.md) — registro detalhado das versões (`v0.20.1` → `v0.50.0`).

---

## Estrutura do Repositório

```text
gemap/
├── README.md                          # Apresentação principal
├── LICENSE                            # Licença GNU GPL v3.0
├── CITATION.cff                       # Metadados oficiais de citação acadêmica (11 autores + ORCID)
├── .zenodo.json                       # Integração oficial GitHub ↔ Zenodo (DOI + 11 creators)
├── CHANGELOG.md                       # Histórico de versões
├── docs/
│   ├── manual_usuario.md              # Guia operacional e dicionário de colunas (v0.50.0)
│   ├── fundamentacao_metodologica.md  # Equações espectrais, estatísticas, regressão e ML
│   ├── exemplos/                      # Estudos de caso (incluindo Caso 1 — Agisoft Metashape)
│   └── img/                           # Capturas de tela e figuras 300 DPI dos relatórios
├── tests/
│   └── test_gemap_sr1.py              # Suíte automatizada pytest (QGIS 3.34+ / 4.x)
├── scripts/
│   └── build_zip.py                   # Validador cruzado de versões e empacotador .zip
├── .github/workflows/
│   └── ci_release.yml                 # CI (pytest) e publicação automática de Releases
└── gemap_sr1/                         # Código-fonte do complemento instalável no QGIS
    ├── metadata.txt
    ├── LICENSE
    ├── __init__.py
    ├── main.py
    ├── provider.py
    ├── core/                          # version, qt_compat, locale_br, assumption_alerts, tile_engine, raster_ops, stats_ops, ml_ops, vector_ops, chart_engine, report_bundle, cartographic_layout, exporters, ...
    ├── gui/                           # main_dialog, execution_dialog, stats_execution_dialog, plot_layout_editor_dialog, threshold_dialog, report_dialog, field_report_dialog, ...
    ├── processing/                    # algorithms.py (01A–03D)
    └── resources/                     # icon.png (256x256)
```

---

## Equipe e Créditos Institucionais

**Grupo de Pesquisa:** Grupo de Pesquisa em Geoprocessamento, Meio Ambiente e Agricultura de Precisão (**GEMAP**) — Centro de Ciências Agrárias (**CCA**) — Universidade Estadual do Oeste do Paraná (**Unioeste**), Campus Marechal Cândido Rondon (PR, Brasil).

*(Nomes sincronizados oficialmente com os perfis públicos do [ORCID](https://orcid.org/).)*

| Integrante | Função / Vínculo no GEMAP | Identificador ORCID |
| :--- | :--- | :--- |
| **Prof. Dr. Arlindo Fabrício Corrêia** (`arlindo.correia@unioeste.br`) | **Coordenação / Autor Principal** — GEMAP / CCA / Unioeste | [0000-0001-8020-5425](https://orcid.org/0000-0001-8020-5425) |
| **Thiago Moriyama** | **Líder** — Pós-Graduação em Agronomia (CCA / Unioeste) | [0000-0003-3287-5031](https://orcid.org/0000-0003-3287-5031) |
| **Eron Pansera Cardoso** | **Líder** — Graduação em Agronomia (CCA / Unioeste) | [0009-0006-9870-9203](https://orcid.org/0009-0006-9870-9203) |
| **Rafael Okano** | Equipe — Pós-Graduação em Agronomia (CCA / Unioeste) | [0009-0000-0160-6483](https://orcid.org/0009-0000-0160-6483) |
| **Rafael Lucas Alves Ferreira** | Equipe — Pós-Graduação em Agronomia (CCA / Unioeste) | [0000-0001-7172-2332](https://orcid.org/0000-0001-7172-2332) |
| **Gerson Calto Gulela** | Equipe — Pós-Graduação em Agronomia (CCA / Unioeste) | [0009-0001-3544-7449](https://orcid.org/0009-0001-3544-7449) |
| **Nordino Francisco Maquivatihe** | Equipe — Pós-Graduação em Agronomia (CCA / Unioeste) | [0009-0000-9228-7093](https://orcid.org/0009-0000-9228-7093) |
| **Giovane Moreno** | Equipe — Pós-Graduação em Agronomia (CCA / Unioeste) | [0009-0009-4896-4662](https://orcid.org/0009-0009-4896-4662) |
| **Samuel Luiz Dos Santos Bruch** | Equipe — Pós-Graduação em Agronomia (CCA / Unioeste) | [0009-0004-9533-6507](https://orcid.org/0009-0004-9533-6507) |
| **Caio Plantikow Frank** | Equipe — Graduação em Agronomia (CCA / Unioeste) | [0009-0006-5308-0755](https://orcid.org/0009-0006-5308-0755) |
| **Diogo Wachholz** | Equipe — Graduação em Agronomia (CCA / Unioeste) | [0009-0005-8540-7946](https://orcid.org/0009-0005-8540-7946) |

---

## Como Citar

Você pode utilizar o botão **"Cite this repository"** na barra lateral do GitHub (gerado automaticamente a partir de [CITATION.cff](CITATION.cff)) ou a referência oficial com **DOI Zenodo**:

**APA:**
> Corrêia, A. F., Moriyama, T., Pansera Cardoso, E., Okano, R., Alves Ferreira, R. L., Gulela, G. C., Maquivatihe, N. F., Moreno, G., Dos Santos Bruch, S. L., Plantikow Frank, C., & Wachholz, D. (2026). *GEMAP SR1: Suíte de Fenotipagem Agrícola, Sensoriamento Remoto, Termografia DJI, Machine Learning e Estatística para QGIS* (Versão 0.50.0) [Software]. GEMAP — Grupo de Pesquisa em Geoprocessamento, Meio Ambiente e Agricultura de Precisão / CCA / Unioeste. https://doi.org/10.5281/zenodo.24841165

**BibTeX:**
```bibtex
@software{correia2026gemapsr1,
  author       = {Corr{\^e}ia, Arlindo Fabr{\'i}cio and Moriyama, Thiago and Pansera Cardoso, Eron and Okano, Rafael and Alves Ferreira, Rafael Lucas and Gulela, Gerson Calto and Maquivatihe, Nordino Francisco and Moreno, Giovane and Dos Santos Bruch, Samuel Luiz and Plantikow Frank, Caio and Wachholz, Diogo},
  title        = {{GEMAP SR1: Su{\'i}te de Fenotipagem Agr{\'i}cola, Sensoriamento Remoto, Termografia DJI, Machine Learning e Estat{\'i}stica para QGIS}},
  version      = {0.50.0},
  year         = {2026},
  publisher    = {Zenodo},
  doi          = {10.5281/zenodo.24841165},
  url          = {https://doi.org/10.5281/zenodo.24841165}
}
```

---

## Licença

Este software é distribuído sob a licença **GNU General Public License v3.0 ou posterior (`GPL-3.0-or-later`)** — consulte o arquivo [LICENSE](LICENSE) para detalhes.
