# GEMAP SR1 — Fenotipagem Agrícola, Sensoriamento Remoto e Estatística para QGIS

[![Versão](https://img.shields.io/badge/vers%C3%A3o-0.40.0-157006.svg)](https://github.com/afcorreia/gemap/releases)
[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.24841165.svg)](https://doi.org/10.5281/zenodo.24841165)
[![QGIS](https://img.shields.io/badge/QGIS-3.34%20LTR%2B%20%7C%204.x%20(Qt6)-373A68.svg)](https://qgis.org/)
[![Licença](https://img.shields.io/badge/licen%C3%A7a-GPL--3.0--or--later-B0284B.svg)](LICENSE)
[![ORCID](https://img.shields.io/badge/ORCID-0000--0001--8020--5425-A6CE39.svg)](https://orcid.org/0000-0001-8020-5425)

> **Desenvolvido pelo GEMAP — Grupo de Pesquisa em Geoprocessamento, Meio Ambiente e Agricultura de Precisão**  
> Centro de Ciências Agrárias (CCA) • Universidade Estadual do Oeste do Paraná (**Unioeste**) — Campus Marechal Cândido Rondon (PR, Brasil).

---

### English Overview
**GEMAP SR1 (v0.40.0)** is an open-source Processing & GUI plugin for **QGIS 3.34 LTR+ and QGIS 4.x (PyQt6 / GDAL 4)** designed for precision agriculture, high-throughput field phenotyping, and reproducible agronomic statistics. It integrates plot and commercial field delineation (`1A–1C`), an interactive **1D 2D Plot Layout & Commercial Fields Editor** (treatment renaming, `Factor_A`/`Factor_B`, seeded randomization, Excel clipboard paste, and ellipsoidal `Area_ha`), fast pre-flight QA inspection (`CRS`, `GSD`/pixel density, radiometry, and `SCL` clouds), tiled/BigTIFF asynchronous extraction (`QgsProcessingAlgRunnerTask`) of 13 spectral indices (UAV RGB/multispectral and Copernicus Sentinel-2 `.SAFE`/`.zip` via GDAL `VRT` with `BOA -1000` compensation), isolated weed detection, DJI thermal / `CWSI` processing, pre-computed index ingestion, and native statistical engines for **CRD (`DIC`), RCBD (`DBC`), Latin Square (`DQL`), Two-Way Factorial (`A × B`), and Split-Plot (`Satterthwaite 1946`)** designs, commercial fields without ANOVA, and multi-date time-series / `AACVV`. Results are delivered as a single unified product — **canonical audit `JSON` (Schema 1.0) + 300 DPI multi-page Cartographic `PDF` via native `QgsPrintLayout`** featuring separate Technical Responsible & Research Institution metadata, dynamic index formula & agronomic rationale cards inside the plate legend, transparent halo plot labels auto-aligned via `orientedMinimumBoundingBox`, bottom/right vertical zero-decimal coordinate grids, and direct opening in the QGIS Print Layout Designer — while styled `.xlsx` workbooks and `.R` (`ExpDes.pt`) scripts remain optional exports.

---

## Fluxo de Trabalho Integrado em 3 Etapas

```mermaid
flowchart LR
    E1["Etapa 1: Entrada, Malhas e Croqui (1A–1D)<br/>Ortofoto | Sentinel-2 .SAFE/.zip | Índice Pronto<br/>Malhas 1A/1B/1C + Editor 1D + Bordadura UTM + QA"] --> E2["Etapa 2: Assistente Contextual Assíncrono<br/>02A Espectral | 02B Termal/CWSI<br/>02C Daninhas | 02D Índice Pronto"]
    E2 --> OUT["Saídas Padronizadas<br/>Rasters/ (GeoTIFF Tiled + .qml)<br/>Vetores/GEMAP_DDMMAA.gpkg<br/>Relatorios/ (.json | .xlsx opcional)"]
    OUT --> E3["Etapa 3: Estatística & Relatório Cartográfico<br/>3A DIC/DBC/DQL/Fatorial/Split-Plot<br/>3B Talhões (Sem ANOVA) | 3C Séries + AACVV<br/>JSON Canônico + PDF Cartográfico 300 DPI"]
```

| Etapa | Ferramentas (Processing IDs / GUI) | Principais Recursos (v0.40.0) |
| :--- | :--- | :--- |
| **1. Camadas, Parcelas e Croqui** | `01A` (`fieldshape_4pts`)<br>`01B` (`fieldshape_dims`)<br>`01C` (`fieldshape_poly`)<br>**`1D` (`PlotLayoutEditorDialog`)** | • 3 fontes de entrada: Ortofoto Multibanda, Bandas Separadas/Sentinel-2 (`.SAFE`/`.zip`/pasta) ou Índice Pronto.<br>• Modo dual **Experimento Agronômico** vs. **Talhões Comerciais** (sem `Bloco`/`Tratamento`), semente de casualização reproduzível, `Area_ha` geodésica e correção do `01C` preservando geometria/atributos de polígono único.<br>• **Editor Interativo `1D`**: renomeação de tratamentos (`T01 → nome real`), matriz 2D colorida sincronizada com o mapa, suporte a `Fator_A`/`Fator_B`, sorteios (DIC/DBC/DQL/Split-Plot), colagem direta do Excel (`Ctrl+V`) e gravação transacional preservando colunas `*_Med` já extraídas.<br>• **Inspetor Pré-Voo (`< 50 ms`)**: valida SRC, interseção, densidade (`px/parcela`), radiometria, offset `BOA -1000` e nuvens `SCL`. |
| **2. Extração Contextual e Classificação** | `02A` (`unified_pipeline`)<br>`02B` (`dji_thermal_pipeline`)<br>`02C` (`weeds_pipeline`)<br>`02D` (`precomputed_index_pipeline`) | • **Execução assíncrona** via `QgsProcessingAlgRunnerTask` (sem congelar o QGIS), GeoTIFF otimizado (`TILED=YES`, `LZW`, `BIGTIFF=IF_SAFER`, pirâmides automáticas), estatística zonal vetorizada $O(N)$ (`scipy.ndimage.find_objects`) e área geodésica real em `EPSG:4326`/`4674`.<br>• **Assistente Contextual**: calcula estritamente apenas o que estiver marcado; isolamento total Drone × Sentinel-2.<br>• 13 índices espectrais, perfis culturais (`1–6`), plantas daninhas (`02C`), termal DJI/CWSI (`02B`, histograma convertido para `°C` na ROI das parcelas) e índices prontos (`02D`).<br>• Grava manifesto `JSON` canônico de extração em `Relatorios/`; planilha `.xlsx` opcional (desativada por padrão). |
| **3. Estatística e Relatório Cartográfico** | `03B` (`stats_graphics_pipeline`)<br>`03C` (`field_plot_stats_pipeline`)<br>`03D` (`time_series_pipeline`) | • **3A (Experimentos)**: motor nativo Python para **DIC**, **DBC** (balanceado & MQO Tipo II), **Quadrado Latino (`DQL`)**, **Fatorial Duplo (`A × B` em DIC/DBC)** com desdobramento automático de interação e **Parcelas Subdivididas (`Split-Plot` em DIC/DBC)** com Erro A, Erro B e aproximação de **Satterthwaite (1946)**; pressupostos completos (**Shapiro-Wilk**, **Bartlett** e **Levene**) e **Tukey-Kramer** (`α = 5%` ou `1%`) com letras exatas (**Piepho, 2004**).<br>• **3B (Talhões Comerciais)**: descritiva intra-talhão (`IQR`, `IUD%`, zonas, gradiente X/Y) e comparação entre talhões (Welch *t* / Mann-Whitney U guiados por Shapiro-Wilk e Kruskal-Wallis + **Holm**).<br>• **3C (Séries Temporais)**: múltiplos índices/datas (inclusive GeoPackages multi-tabela), testes pareados/Friedman, taxa diária e **AACVV** (com DBC/DIC automático).<br>• **Produto Único de Relatório**: **JSON canônico (Schema 1.0)** + **PDF Cartográfico Multipáginas 300 DPI** via `QgsPrintLayout` nativo: Prancha A4 Paisagem com grade inferior/direita vertical (`6,5 pt`, sem decimais), rótulos transparentes com halo fino e alinhamento angular automático (`orientedMinimumBoundingBox`) exibindo Tratamento/Bloco ou Talhão + média + classes `A/M/B`, campos separados de **Responsável Técnico** e **Instituição de Pesquisa**, quadro de **Legenda** padronizado em `DejaVu Sans` (sem `Banda 1 (Gray)`, 3 casas decimais) com **ficha técnica dinâmica de fórmula e base lógica de cada índice**, mais páginas analíticas A4 Retrato e botão **"Abrir no Compositor de Impressão do QGIS"**. Planilhas `.xlsx` e scripts `.R` (`ExpDes.pt`) mantidos como **exportações opcionais** (desativadas por padrão). |

---

## Requisitos e Instalação

### Requisitos
- **QGIS 3.34 LTR** ou superior — validado em **QGIS 4.2.3 (PyQt6 / GDAL 4 / Python 3.12–3.14)**.
- Nenhuma dependência externa extra além do ambiente Python padrão do QGIS (`PyQt`, `GDAL/OGR`, `NumPy`, `SciPy`, `Matplotlib`).

### Instalação a partir do pacote `.zip`
1. Baixe o arquivo `gemap_sr1_v0.40.0.zip` na aba [**Releases**](https://github.com/afcorreia/gemap/releases).
2. No QGIS, acesse **Complementos → Gerenciar e Instalar Complementos… → Instalar a partir do ZIP**.
3. Selecione o arquivo `.zip` baixado e clique em **Instalar Complemento**.
4. O painel lateral é aberto pelo botão **GEMAP SR1** na barra de ferramentas ou em **Complementos → GEMAP SR1**, e todas as 10 ferramentas ficam registradas na **Caixa de Ferramentas de Processamento**.

---

## Documentação Detalhada

- [**Manual do Usuário e Dicionário de Dados**](docs/manual_usuario.md) — guia passo a passo das Etapas 1 (`1A–1D`), 2 e 3, produto único `JSON + PDF Cartográfico`, interpretação do Inspetor Pré-Voo e definição de todas as colunas exportadas.
- [**Fundamentação Metodológica e Equações**](docs/fundamentacao_metodologica.md) — equações espectrais (13 índices), normalização radiométrica (`BOA -1000` e `SCL`), termografia/CWSI, Otsu, plantas daninhas e formulação estatística completa (`DIC`, `DBC` Tipo II, `DQL`, `Fatorial Duplo`, `Split-Plot` + Satterthwaite 1946, Bartlett/Levene, Tukey-Kramer, Piepho 2004, Holm, Friedman e AACVV) com referências bibliográficas.
- [**Exemplos Práticos e Tutoriais**](docs/exemplos/README.md) — espaço dedicado aos estudos de caso, dados de exemplo e capturas de tela.
- [**Histórico de Versões (Changelog)**](CHANGELOG.md) — registro detalhado das versões (`v0.20.1` → `v0.40.0`).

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
│   ├── manual_usuario.md              # Guia operacional e dicionário de colunas
│   ├── fundamentacao_metodologica.md  # Equações e métodos estatísticos
│   ├── exemplos/                      # Estudos de caso e dados de exemplo
│   └── img/                           # Capturas de tela da interface
├── tests/
│   └── test_gemap_sr1.py              # Suíte automatizada pytest (42 testes em QGIS 4.x)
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
    ├── core/                          # version, qt_compat, tile_engine, raster_ops, stats_ops, vector_ops, chart_engine, report_bundle, cartographic_layout, exporters, ...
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
> Corrêia, A. F., Moriyama, T., Pansera Cardoso, E., Okano, R., Alves Ferreira, R. L., Gulela, G. C., Maquivatihe, N. F., Moreno, G., Dos Santos Bruch, S. L., Plantikow Frank, C., & Wachholz, D. (2026). *GEMAP SR1: Suíte de Fenotipagem Agrícola, Sensoriamento Remoto, Termografia DJI e Estatística para QGIS* (Versão 0.40.0) [Software]. GEMAP — Grupo de Pesquisa em Geoprocessamento, Meio Ambiente e Agricultura de Precisão / CCA / Unioeste. https://doi.org/10.5281/zenodo.24841165

**BibTeX:**
```bibtex
@software{correia2026gemapsr1,
  author       = {Corr{\^e}ia, Arlindo Fabr{\'i}cio and Moriyama, Thiago and Pansera Cardoso, Eron and Okano, Rafael and Alves Ferreira, Rafael Lucas and Gulela, Gerson Calto and Maquivatihe, Nordino Francisco and Moreno, Giovane and Dos Santos Bruch, Samuel Luiz and Plantikow Frank, Caio and Wachholz, Diogo},
  title        = {{GEMAP SR1: Su{\'i}te de Fenotipagem Agr{\'i}cola, Sensoriamento Remoto, Termografia DJI e Estat{\'i}stica para QGIS}},
  version      = {0.40.0},
  year         = {2026},
  publisher    = {Zenodo},
  doi          = {10.5281/zenodo.24841165},
  url          = {https://doi.org/10.5281/zenodo.24841165}
}
```

---

## Licença

Este software é distribuído sob a licença **GNU General Public License v3.0 ou posterior (`GPL-3.0-or-later`)** — consulte o arquivo [LICENSE](LICENSE) para detalhes.
