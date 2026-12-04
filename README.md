# GEMAP SR1 — Fenotipagem Agrícola, Sensoriamento Remoto e Estatística para QGIS

[![Versão](https://img.shields.io/badge/vers%C3%A3o-0.24.0-157006.svg)](https://github.com/afcorreia/gemap/releases)
[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.24841165.svg)](https://doi.org/10.5281/zenodo.24841165)
[![QGIS](https://img.shields.io/badge/QGIS-3.34%20LTR%2B%20%7C%204.x%20(Qt6)-373A68.svg)](https://qgis.org/)
[![Licença](https://img.shields.io/badge/licen%C3%A7a-GPL--3.0--or--later-B0284B.svg)](LICENSE)
[![ORCID](https://img.shields.io/badge/ORCID-0000--0001--8020--5425-A6CE39.svg)](https://orcid.org/0000-0001-8020-5425)

> **Desenvolvido pelo GEMAP — Grupo de Pesquisa em Geoprocessamento, Meio Ambiente e Agricultura de Precisão**  
> Centro de Ciências Agrárias (CCA) • Universidade Estadual do Oeste do Paraná (**Unioeste**) — Campus Marechal Cândido Rondon (PR, Brasil).

---

### English Overview
**GEMAP SR1** is an open-source Processing & GUI plugin for **QGIS 3.34 LTR+ and QGIS 4.x (PyQt6 / GDAL 4)** designed for precision agriculture, high-throughput field phenotyping, and reproducible agronomic statistics. It integrates plot/field grid delineation, fast pre-flight QA inspection (`CRS`, `GSD`/pixel density, radiometry, and `SCL` clouds), contextual extraction of 13 spectral indices (UAV RGB/multispectral and Copernicus Sentinel-2 `.SAFE`/`.zip` via GDAL `VRT` with `BOA -1000` compensation), isolated weed detection, DJI thermal / `CWSI` processing, pre-computed index ingestion, and end-to-end statistical analysis (CRD/RCBD ANOVA + Tukey/Piepho letters, commercial field statistics without ANOVA, and multi-date time-series / `AACVV`), exporting publication-ready `.PDF`, `.xlsx`, 300 DPI figures, and `.R` (`ExpDes.pt`) scripts.

---

## Fluxo de Trabalho Integrado em 3 Etapas

```mermaid
flowchart LR
    E1["Etapa 1: Entrada, Parcelas e Pré-Voo<br/>Ortofoto | Sentinel-2 .SAFE/.zip | Índice Pronto<br/>Malhas 1A/1B/1C + Bordadura UTM + QA"] --> E2["Etapa 2: Assistente Contextual<br/>02A Espectral | 02B Termal/CWSI<br/>02C Daninhas | 02D Índice Pronto"]
    E2 --> OUT["Saídas Padronizadas (Opção B)<br/>Rasters/ (.tif + .qml)<br/>Vetores/GEMAP_DDMMAA.gpkg<br/>Relatorios/ (.xlsx)"]
    OUT --> E3["Etapa 3: Estatística e Relatórios<br/>3A ANOVA DIC/DBC + Tukey + .R<br/>3B Talhões (Sem ANOVA)<br/>3C Séries Temporais + AACVV + .PDF"]
```

| Etapa | Ferramentas (Processing IDs) | Principais Recursos |
| :--- | :--- | :--- |
| **1. Camadas, Parcelas e Pré-Voo** | `01A` (`fieldshape_4pts`)<br>`01B` (`fieldshape_dims`)<br>`01C` (`fieldshape_poly`) | • 3 fontes de entrada: Ortofoto Multibanda, Bandas Separadas/Sentinel-2 (`.SAFE`/`.zip`/pasta) ou Índice Pronto.<br>• Criação de malhas experimentais e recuo interno de bordadura sempre em projeção métrica UTM.<br>• **Inspetor Pré-Voo (`< 50 ms`)**: valida SRC, sobreposição `Raster ∩ Parcelas`, densidade (`px/parcela`), radiometria (bloqueia falsos índices RGB 8-bit e termal 8-bit), offset `BOA -1000` e cobertura de nuvens `SCL`. |
| **2. Extração Contextual e Classificação** | `02A` (`unified_pipeline`)<br>`02B` (`dji_thermal_pipeline`)<br>`02C` (`weeds_pipeline`)<br>`02D` (`precomputed_index_pipeline`) | • **Assistente de Execução Contextual**: exibe somente opções fisicamente compatíveis com a fonte, bandas reais e perfil agronômico; **calcula estritamente apenas o que estiver marcado**.<br>• 13 índices espectrais (`EXGR`, `GLI`, `VARI`, `NGRDI`, `EXG`, `BI`, `OSAVI`, `NDVI`, `GNDVI`, `NDRE`, `SAVI`, `MSAVI`, `CIRE`), perfis de cultura (`1–6`), plantas daninhas (`02C`), termal DJI/CWSI (`02B`) e índices prontos (`02D`).<br>• Ajuste de limiares via histograma (`±k·DP` ou cortes manuais assimétricos).<br>• Organização automática em `Rasters/`, `Vetores/GEMAP_<DDMMAA>.gpkg` e `Relatorios/`, com agrupamento no topo do QGIS sem conflito de camadas. |
| **3. Estatística e Relatórios** | `03B` (`stats_graphics_pipeline`)<br>`03C` (`field_plot_stats_pipeline`)<br>`03D` (`time_series_pipeline`) | • **3A (Experimentos)**: ANOVA DIC e DBC (balanceada ou desbalanceada Tipo II), Shapiro-Wilk, Tukey 5% com agrupamento exato de letras (**Piepho, 2004**), gráficos 300 DPI, `.xlsx`, `.PDF` e script `.R` (`ExpDes.pt`).<br>• **3B (Talhões Comerciais)**: estatística dentro de cada talhão (descritiva, percentis, IQR, IUD%, zonas e gradiente espacial X/Y) e comparação entre talhões (Welch *t*, Mann-Whitney U e Kruskal-Wallis com ajuste de **Holm**).<br>• **3C (Séries Temporais)**: leitura automática de múltiplos índices/datas (incluindo GeoPackages multi-tabela), testes pareados/Friedman, taxa diária e integração trapezoidal **AACVV**. |

---

## Requisitos e Instalação

### Requisitos
- **QGIS 3.34 LTR** ou superior — totalmente compatível com **QGIS 4.x (PyQt6 / GDAL 4 / Python 3.12–3.14)**.
- Nenhuma dependência externa extra além do ambiente Python padrão do QGIS (`PyQt`, `GDAL/OGR`, `NumPy`, `SciPy`, `Matplotlib`).

### Instalação a partir do pacote `.zip`
1. Baixe o arquivo `gemap_sr1_v0.24.0.zip` na aba [**Releases**](https://github.com/afcorreia/gemap/releases).
2. No QGIS, acesse **Complementos → Gerenciar e Instalar Complementos… → Instalar a partir do ZIP**.
3. Selecione o arquivo `.zip` baixado e clique em **Instalar Complemento**.
4. O painel lateral é aberto pelo botão **GEMAP SR1** na barra de ferramentas ou em **Complementos → GEMAP SR1**, e todas as 10 ferramentas ficam registradas na **Caixa de Ferramentas de Processamento**.

---

## Documentação Detalhada

- [**Manual do Usuário e Dicionário de Dados**](docs/manual_usuario.md) — guia passo a passo das Etapas 1, 2 e 3, interpretação do Inspetor Pré-Voo e definição de todas as colunas exportadas.
- [**Fundamentação Metodológica e Equações**](docs/fundamentacao_metodologica.md) — equações espectrais (13 índices), normalização radiométrica (`BOA -1000` e `SCL`), termografia/CWSI, Otsu, plantas daninhas e formulação estatística (ANOVA Tipo II, Piepho 2004, Holm, Friedman e AACVV) com referências bibliográficas.
- [**Exemplos Práticos e Tutoriais**](docs/exemplos/README.md) — espaço dedicado aos estudos de caso, dados de exemplo e capturas de tela (em expansão contínua).
- [**Histórico de Versões (Changelog)**](CHANGELOG.md) — registro detalhado das versões.

---

## Estrutura do Repositório

```text
gemap/
├── README.md                          # Apresentação principal
├── LICENSE                            # Licença GNU GPL v3.0
├── CITATION.cff                       # Metadados oficiais de citação acadêmica
├── .zenodo.json                       # Integração oficial GitHub ↔ Zenodo (DOI)
├── CHANGELOG.md                       # Histórico de versões
├── docs/
│   ├── manual_usuario.md              # Guia operacional e dicionário de colunas
│   ├── fundamentacao_metodologica.md  # Equações e métodos estatísticos
│   ├── exemplos/                      # Estudos de caso e dados de exemplo (futuros)
│   └── img/                           # Capturas de tela da interface
├── tests/
│   └── test_gemap_sr1.py              # Suíte automatizada pytest (16 testes)
├── scripts/
│   └── build_zip.py                   # Validador de metadata e empacotador .zip
├── .github/workflows/
│   └── ci_release.yml                 # CI (pytest) e publicação automática de Releases
└── gemap_sr1/                         # Código-fonte do complemento instalável no QGIS
    ├── metadata.txt
    ├── LICENSE
    ├── __init__.py
    ├── main.py
    ├── provider.py
    ├── core/
    ├── gui/
    ├── processing/
    └── resources/
```

---

## Equipe e Créditos Institucionais

**Grupo de Pesquisa:** Grupo de Pesquisa em Geoprocessamento, Meio Ambiente e Agricultura de Precisão (**GEMAP**) — Centro de Ciências Agrárias (**CCA**) — Universidade Estadual do Oeste do Paraná (**Unioeste**), Campus Marechal Cândido Rondon (PR, Brasil).

| Função no GEMAP | Identificador ORCID |
| :--- | :--- |
| **Coordenação / Autor Principal** — Prof. Dr. Arlindo Fabrício Correia (`arlindo.correia@unioeste.br`) | [0000-0001-8020-5425](https://orcid.org/0000-0001-8020-5425) |
| **Líder — Pós-Graduação em Agronomia** | [0000-0003-3287-5031](https://orcid.org/0000-0003-3287-5031) |
| **Líder — Graduação em Agronomia** | [0009-0006-9870-9203](https://orcid.org/0009-0006-9870-9203) |
| **Equipe — Pós-Graduação em Agronomia** | [0009-0000-0160-6483](https://orcid.org/0009-0000-0160-6483) · [0000-0001-7172-2332](https://orcid.org/0000-0001-7172-2332) · [0009-0001-3544-7449](https://orcid.org/0009-0001-3544-7449) · [0009-0000-9228-7093](https://orcid.org/0009-0000-9228-7093) · [0009-0009-4896-4662](https://orcid.org/0009-0009-4896-4662) · [0009-0004-9533-6507](https://orcid.org/0009-0004-9533-6507) |
| **Equipe — Graduação em Agronomia** | [0009-0006-5308-0755](https://orcid.org/0009-0006-5308-0755) · [0009-0005-8540-7946](https://orcid.org/0009-0005-8540-7946) |

*(Nota: os nomes nominais dos perfis ORCID da equipe estão em atualização direta pelos integrantes no registro ORCID e serão consolidados formalmente nos metadados `CITATION.cff` e `.zenodo.json` na versão `0.5.0`.)*

---

## Como Citar

Você pode utilizar o botão **"Cite this repository"** na barra lateral do GitHub (gerado automaticamente a partir de [CITATION.cff](CITATION.cff)) ou a referência oficial com **DOI Zenodo**:

**APA:**
> Correia, A. F. (2026). *GEMAP SR1: Suíte de Fenotipagem Agrícola, Sensoriamento Remoto, Termografia DJI e Estatística para QGIS* (Versão 0.24.0) [Software]. GEMAP — Grupo de Pesquisa em Geoprocessamento, Meio Ambiente e Agricultura de Precisão / CCA / Unioeste. https://doi.org/10.5281/zenodo.24841165

**BibTeX:**
```bibtex
@software{correia2026gemapsr1,
  author       = {Correia, Arlindo Fabr{\'i}cio},
  title        = {{GEMAP SR1: Su{\'i}te de Fenotipagem Agr{\'i}cola, Sensoriamento Remoto, Termografia DJI e Estat{\'i}stica para QGIS}},
  version      = {0.24.0},
  year         = {2026},
  publisher    = {Zenodo},
  doi          = {10.5281/zenodo.24841165},
  url          = {https://doi.org/10.5281/zenodo.24841165}
}
```

---

## Licença

Este software é distribuído sob a licença **GNU General Public License v3.0 ou posterior (`GPL-3.0-or-later`)** — consulte o arquivo [LICENSE](LICENSE) para detalhes.
