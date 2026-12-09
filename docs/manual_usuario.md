# Manual do Usuário — GEMAP SR1 (v0.40.0)

Este manual descreve o fluxo operacional completo do complemento **GEMAP SR1** no QGIS 3.34 LTR+ e QGIS 4.x, desde a preparação das imagens e edição do croqui/talhões (`1A–1D`) até a geração do produto único **JSON canônico + PDF Cartográfico Multipáginas (300 DPI)** (com exportações `.xlsx` e `.R` opcionais).

---

## 1. Visão Geral das 3 Etapas

O painel lateral encaixável (**GEMAP SR1 — Fluxo de Trabalho**) organiza toda a rotina em três blocos sequenciais:

1. **Etapa 1 — Camadas, Parcelas e Croqui (`1A–1D`):** escolha do tipo de fonte de entrada, delimitação ou importação das parcelas/talhões (`1A–1C`), **Editor Interativo `1D` de Croqui/Talhões**, data da imagem, recuo de bordadura métrico, Diagnóstico Pré-Voo e agrupamento de saídas.
2. **Etapa 2 — Sensor, Perfil e Classificação:** seleção contextual de sensor/perfil, calibração interativa de limiares no histograma (incluindo conversão térmica para `°C` na ROI das parcelas) e abertura do **Assistente de Execução Contextual Assíncrono**.
3. **Etapa 3 — Estatística Experimental e Relatórios:** análises `3A` (**DIC, DBC, DQL, Fatorial Duplo e Parcelas Subdivididas / Split-Plot** + Bartlett/Levene + Tukey-Kramer), `3B` (Talhões sem ANOVA) e `3C` (Séries Temporais Multi-Datas + AACVV), entregando **JSON canônico + PDF Cartográfico 300 DPI** (e `.xlsx`/`.R` opcionais).

---

## 2. Etapa 1 — Fontes de Entrada, Parcelas e Diagnóstico Pré-Voo

### 2.1 Tipos de Fonte de Entrada

| Modo na Etapa 1 | O que aceita | Comportamento Automático |
| :--- | :--- | :--- |
| **Ortofoto / Raster Multibanda (Projeto)** | Ortomosaicos GeoTIFF já carregados no QGIS (WebODM RGB/RGN, Agisoft Metashape 8 bandas, DJI Termal, stacks orbitais). | Filtra automaticamente os sensores compatíveis com o número de bandas reais e detecta ortomosaicos termais de 1 banda (`Float32`/`UInt16`). |
| **Bandas Separadas / Sentinel-2 (`.SAFE`, `.zip` ou pasta)** | Pasta `.SAFE` descompactada, arquivo `.zip` direto do **Copernicus Browser** (lido via `/vsizip/` sem descompactar!) ou pasta com bandas soltas (Sentinel-2 `B02/B03/B04/B05/B08/B8A/SCL` ou drones Mavic 3M / MicaSense `MS_G/MS_R/MS_RE/MS_NIR`). | Descobre bandas pelo nome, extrai a data `DD/MM/AA` automaticamente, lê `<BOA_ADD_OFFSET>` em `MTD_MSIL2A.xml`, trava o sensor correto e monta um **Raster Virtual (`GDAL VRT`)** instantâneo sem duplicar dados em disco. |
| **Índice / Raster Já Processado (`02D`)** | 1 ou múltiplos rasters analíticos contínuos já calculados externamente (`NDVI`, `NDRE`, `OSAVI`, `CHM`, `LAI`, etc.). | Infere o nome curto da variável pelo nome da camada, bloqueia imagens visuais RGB 8-bit usadas por engano, pula o recálculo de índice e classifica diretamente em 3 zonas compatíveis com a Etapa 3. |

### 2.2 Delimitação de Parcelas, Talhões Comerciais e Editor `1D`
- **Modo Dual (`Experimento` vs. `Talhões Comerciais`):** em `1A`, `1B` e `1C`, escolha se deseja criar uma malha experimental (`Plot_ID`, `Linha`, `Coluna`, `Bloco`, `Tratamento`, `Trat_Cod`, `Codigo`, `Area_ha`) ou uma camada de **Talhões Comerciais** (`Plot_ID`, `Talhao`, `Cultivar`, `Safra`, `Zona_Manejo`, `Area_ha`, `Codigo` — sem `Bloco`/`Tratamento`).
- **1A — 4 Cantos:** clique diretamente nos 4 vértices externos da área experimental no mapa (ordem sequencial `1 → 2 → 3 → 4`; `ESC` ou botão direito cancela) e informe nº de linhas (blocos), colunas, tratamentos e semente reproduzível (`RANDOM_SEED`).
- **1B — Dimensões:** gera a malha a partir de largura, comprimento, corredor/espaçamento, ângulo azimutal e ponto de origem.
- **1C — Polígono:** importa ou subdivide uma camada poligonal existente. Quando **Subdividir** estiver desmarcado (inclusive para 1 único talhão comercial), preserva integralmente geometrias e atributos originais do usuário, adicionando apenas os campos padronizados ausentes e `Area_ha` geodésica.
- **1D — Editor Interativo de Croqui / Talhões:** abra diretamente pela Etapa 1 para:
  - Renomear códigos genéricos (`T01 → Dose_100kgN`) em lote ou célula a célula na **Matriz 2D colorida (`Linha × Coluna`)**, sincronizada com a seleção no mapa do QGIS;
  - Ativar colunas `Fator_A` e `Fator_B` para experimentos **Fatoriais Duplos** ou **Parcelas Subdivididas (*Split-Plot*)**;
  - Sortear croquis com semente reproduzível (DIC, DBC por linha/coluna, Quadrado Latino `DQL` ou Split-Plot) ou **colar diretamente do Excel (`Ctrl+V`)**;
  - Alternar para o modo **Talhões Comerciais** e cadastrar `Talhao`, `Cultivar`, `Safra`, `Zona_Manejo` e `Area_ha`;
  - Gravar de forma transacional preservando todas as colunas espectrais (`*_Med`, `*_IUD`, `FCV_Pct`, etc.) já extraídas!
- **Data da Imagem (`DD/MM/AA`):** exibida em formato brasileiro no painel e gravada automaticamente como `DDMMAA` nos nomes de arquivos e tabelas (ex.: `08/12/26` → `OSAVI_081226`).
- **Recuo de bordadura (m):** aplica um buffer negativo interno (ex.: `0,20 m` ou `0,50 m`) sem alterar o arquivo vetorial original. Mesmo quando o raster estiver em coordenadas geográficas (`EPSG:4326`/`4674`), o GEMAP reprojeta temporariamente as parcelas para a zona UTM métrica correspondente, aplica o recuo em metros e realinha ao raster.

### 2.3 Guia do Diagnóstico Pré-Voo (Pre-Flight QA)

A barra de diagnóstico na Etapa 1 verifica a qualidade da entrada em menos de 50 ms. Clique em **Detalhes** para abrir o relatório completo.

| Nível | Categoria | O que detecta | Ação recomendada / automática |
| :---: | :--- | :--- | :--- |
| 🔴 **BLOQUEIO** | **SRC** | Imagem sem georreferenciamento (ex.: foto bruta `DJI_0001.JPG`). | Importar um ortomosaico georreferenciado. |
| 🔴 **BLOQUEIO** | **SRC** | Camada de parcelas não intercepta o raster. | Conferir o SRC / fuso UTM das parcelas e da imagem. |
| 🔴 **BLOQUEIO** | **Radiometria** | Imagem visual RGB/RGBA 8-bit informada como *Índice Pronto* (`02D`) ou imagem 8-bit informada como *Termal* (`02B`). | Utilizar o GeoTIFF analítico em `Float32`/`Int16`/`UInt16` (não o mapa colorido para visualização). |
| 🔴 **BLOQUEIO** | **Densidade** | Área útil da parcela (pós-bordadura) menor que 1 pixel da imagem (`< 0,8 px/parcela`) ou `GSD ≥ 0,50 m` na ferramenta de Plantas Daninhas (`02C`). | Usar imagem VANT de maior resolução ou talhões compatíveis com o GSD. |
| 🟡 **ALERTA** | **Densidade** | Baixa densidade amostral (`< 15 px/parcela`) ou cena orbital (`GSD ≥ 1 m`). | Desativa automaticamente filtros espaciais (`Mediana`/`Sieve`) e ativa rasterização `all_touched` (`< 9 px/parcela`). |
| 🟡 **ALERTA** | **Nuvens (SCL)** | Cobertura de nuvens/sombras detectada na banda `SCL` do Sentinel-2. | Ativa automaticamente a máscara de nuvens `SCL` no Assistente Contextual. |
| 🟡 **ALERTA** | **Radiometria** | Saturação de pixels (`> 5%` no teto do sensor) ou `NoData` elevado na área de interesse. | Verificar exposição da câmera/nuvens na cena. |

---

## 3. Etapa 2 — Assistente de Execução Contextual e Limiares

### 3.1 Ajuste de Limiares via Histograma
Clique em **Definir Limiares (Histograma)** para visualizar a distribuição real da imagem (amostra decimada de até `1024×1024` pixels, suportando ortofoto multibanda, stack VRT de bandas separadas e índices prontos):
- **Corte Simétrico (`±k·DP`):** classe *Baixo* `< μ − k·σ`, *Médio* entre `μ − k·σ` e `μ + k·σ`, e *Alto* `> μ + k·σ`.
- **Corte Manual Assimétrico:** arraste as barras vermelha e verde diretamente no histograma ou digite os valores nos campos numéricos.

### 3.2 Opções Exibidas por Contexto (v0.23.0)
Ao clicar no botão principal da Etapa 2, o **Assistente de Execução Contextual** exibe **apenas** os parâmetros compatíveis com sua entrada e calcula **estritamente apenas as opções marcadas**:

- **Drone WebODM RGB (3 bandas):** exibe somente os índices RGB compatíveis; oculta índices `NIR`/`RedEdge`, oculta `BOA`/`SCL` do Sentinel-2 e oculta mapeamento manual de bandas.
- **Drone Multiespectral (RGN / Mavic 3M / Metashape):** exibe apenas índices cujas bandas existem fisicamente no raster (ex.: sem banda Azul `B`, índices como `EXGR` e `GLI` são ocultados automaticamente; sem `RedEdge`, `NDRE` e `CIRE` são ocultados). O mapeamento `Banda R/G/B/NIR/RE` só aparece no modo **Customizado**.
- **Sentinel-2 Copernicus (`.SAFE` / `.zip`):** exibe índices orbitais, compensação **BOA `-1000`** (auto-detectada do XML) e máscara de nuvens **SCL** (somente se a banda `SCL` existir); oculta filtros espaciais de drone e inicia **Remover Solo (Otsu)** desmarcado por padrão para não eliminar pixels mistos de `100 m²`.
- **Plantas Daninhas (`02C`):** exibe índice vegetativo compatível com a fonte, área mínima (`cm²`, com referência da área de 1 pixel da imagem), área máxima (`m²`) e opção de incluir ou não `FCV_Pct`.
- **Termal DJI / CWSI (`02B`):** permite marcar independentemente **Temperatura (°C)** e/ou **CWSI**; pré-seleciona automaticamente a conversão (°C direto vs Centikelvin); exibe `Ganho/Offset` somente em modo *Linear* e `T_wet/T_dry` somente em calibração *Manual*.
- **Índices Prontos (`02D`):** permite incluir outros rasters contínuos de 1 banda do projeto no mesmo lote, inverter paleta de cores (ex.: CWSI/estresse) e aplicar Otsu opcional.
- **Modo Avançado (Processing):** botão no rodapé do assistente que abre a janela clássica nativa do QGIS Processing a qualquer momento (útil para execução em lote ou automação).

---

## 4. Organização das Saídas e Dicionário de Dados

### 4.1 Estrutura de Pastas e Agrupamento no QGIS (Opção B)
Quando **Agrupar saídas no topo do projeto** estiver marcado (padrão), o GEMAP cria dentro da Pasta de Resultados escolhida:

```text
Pasta_de_Resultados/
├── Rasters/
│   ├── OSAVI_081226.tif        # GeoTIFF Float32 Tiled (LZW, BIGTIFF=IF_SAFER, NoData = -9999)
│   └── OSAVI_081226.qml        # Estilo RdYlGn (ou invertido para Termal/CWSI)
├── Vetores/
│   └── GEMAP_081226.gpkg       # GeoPackage único multi-tabela (com fallback _r2 se aberto no QGIS)
│       ├── OSAVI_081226        # Tabela vetorial com atributos e rótulos formatados
│       ├── GNDVI_081226
│       └── Focos_Daninhas_081226 (quando 02C)
└── Relatorios/
    ├── Relatorio_*.json        # Manifesto canônico estruturado (Schema 1.0 + SHA-256)
    ├── Relatorio_*.pdf         # PDF Cartográfico Multipáginas 300 DPI (via QgsPrintLayout)
    ├── *.png                   # Gráficos 300 DPI (motor thread-safe Figure/Agg)
    ├── *.xlsx                  # [Opcional — desativado por padrão] Planilha estilizada OpenXML
    └── *.R / *.csv             # [Opcional — desativado por padrão] Script R (ExpDes.pt)
```

Na Árvore de Camadas do QGIS, um grupo exclusivo **`GEMAP SR1 — DD/MM/AA (...)`** é inserido no topo contendo os subgrupos **Vetores e Parcelas** e **Mapas Raster** (apenas a 1ª variável visível inicialmente para manter o mapa limpo e rápido).

### 4.2 Dicionário Completo de Colunas (GeoPackage e `.xlsx`)

| Coluna | Tipo | Descrição |
| :--- | :--- | :--- |
| `Plot_ID` | Inteiro | Identificador único sequencial da parcela ou talhão. |
| `Bloco` | Texto | Identificador do bloco experimental (`B01`, `B02`, …) — presente no modo Experimento. |
| `Tratamento` / `Trat_Cod` | Texto | Nome real e código curto do tratamento (`T01`, `Dose_100kgN`, …) — modo Experimento. |
| `Fator_A` / `Fator_B` | Texto | Níveis dos fatores A e B (Fatorial Duplo / Parcelas Subdivididas — configuráveis no Editor `1D`). |
| `Talhao` / `Cultivar` / `Safra` / `Zona_Manejo` | Texto | Identificação comercial do talhão (presentes no modo Talhões Comerciais, sem `Bloco`/`Tratamento`). |
| `Area_ha` | Real (ha) | Área geodésica/elipsoidal real da parcela ou talhão em hectares (`QgsDistanceArea`). |
| `Codigo` | Texto | Código composto `P001_B01_T01` (Experimento) ou `TAL_001` (Talhão). |
| `FCV_Pct` | Real (%) | Fração de Cobertura Vegetal dentro da parcela (presente quando a máscara de solo Otsu ou `CALC_FCV` está ativa). |
| `Solo_Sup_Pct` | Real (%) | Percentual de solo exposto suprimido (`100 - FCV_Pct`). |
| `<IDX>_Med` | Real | Média aritmética dos pixels válidos do índice/variável `<IDX>` na parcela. |
| `<IDX>_Mdn` | Real | Mediana dos pixels válidos na parcela (robusta a outliers). |
| `<IDX>_DP` | Real | Desvio-padrão intra-parcela. |
| `<IDX>_Min` / `<IDX>_Max` | Real | Valores mínimo e máximo na parcela. |
| `<IDX>_P10` / `<IDX>_P90` | Real | Percentis 10% (base) e 90% (topo) — gerados quando *Métricas Avançadas* está marcado. |
| `<IDX>_IUD` | Real (%) | Índice de Uniformidade de Dossel ponderado pela FCV (`0%` a `100%`). |
| `<IDX>_P_Baixo` | Real (%) | Percentual de área da parcela classificada na zona **Baixo**. |
| `<IDX>_P_Medio` | Real (%) | Percentual de área da parcela classificada na zona **Médio**. |
| `<IDX>_P_Alto` | Real (%) | Percentual de área da parcela classificada na zona **Alto**. |
| `Dan_Cont` | Inteiro | Contagem de focos/manchas isoladas de plantas daninhas na parcela (`02C`). |
| `Dan_Area_m2` | Real (m²) | Área total infestada por plantas daninhas na parcela (`02C`). |
| `Dan_Pct` | Real (%) | Percentual da área da parcela ocupada por plantas daninhas (`02C`). |
| `Label_X`, `Label_Y` | Real | Coordenadas do centroide interno (`pointOnSurface`) usadas para posicionamento limpo do rótulo. |
| `Rotulo` | Texto | Rótulo compacto com identificação contextual (`Tratamento • Bloco` ou `Talhão`), média e classes `A/M/B` (com vírgula decimal PT-BR). |

---

## 5. Etapa 3 — Estatística Experimental, Talhões, Séries e Produto Único (`JSON + PDF Cartográfico`)

- **3A — Parcelas Experimentais (`03B`):** assistente contextual que exibe somente os campos exigidos pelo delineamento escolhido:
  - **DIC**, **DBC** (balanceado e desbalanceado MQO Tipo II), **Quadrado Latino (`DQL`)**, **Fatorial Duplo (`A × B` em DIC/DBC)** com desdobramento automático da interação e **Parcelas Subdivididas (*Split-Plot* em DIC/DBC)** com Erro A, Erro B e aproximação de Satterthwaite (1946).
  - Calcula pressupostos completos (**Shapiro-Wilk**, **Bartlett** e **Levene pela mediana**) e **Tukey-Kramer** (`α = 5%` ou `1%`) com agrupamento exato de letras (**Piepho, 2004**).
- **3B — Análise de Talhões Sem ANOVA (`03C`):**
  - *Modo Dentro de Cada Talhão:* estatística descritiva completa, IQR, IUD%, distribuição nas 3 zonas e correlação de tendência espacial ($r_X$, $r_Y$) para `N = 1` ou `N ≥ 2` talhões (prioriza automaticamente a coluna `Talhao` quando existente).
  - *Modo Entre Talhões:* compara 2 talhões via Teste *t* de Welch ou Mann-Whitney U (escolha guiada por Shapiro-Wilk), ou 3+ talhões via Kruskal-Wallis com pós-teste par-a-par ajustado por Holm e letras.
- **3C — Séries Temporais Multi-Datas (`03D`):** aponte para a pasta ou selecione os arquivos `.gpkg` de 2 ou mais datas (lê automaticamente tanto `.gpkg` individuais antigos quanto os GeoPackages multi-tabela `Vetores/GEMAP_<DDMMAA>.gpkg`). Calcula evolução por data, taxa diária ($\Delta/\text{dia}$), testes pareados (*t*/Wilcoxon) ou Friedman e **AACVV** (com ANOVA DIC/DBC da AACVV quando houver coluna `Tratamento` válida).
- **Produto Único de Relatório (`JSON + PDF Cartográfico 300 DPI`):**
  - Toda execução grava o manifesto **`Relatorio_*.json` (Schema 1.0)** com proveniência `SHA-256` e resultados auditáveis.
  - Nas opções do relatório (Assistente `3A/3B/3C`, algoritmos `03B/03C/03D`, painéis interativos e diálogo PDF), preencha separadamente o **Responsável Técnico** e a **Instituição de Pesquisa** (salvos automaticamente no projeto `.qgz` e no manifesto `.json`).
  - No painel interativo (ou automaticamente marcando a opção), clique em **"Exportar PDF Cartográfico (300 DPI)"** para gerar um laudo multipáginas nativo via `QgsPrintLayout`: **Página 1 A4 Paisagem** com mapa temático, rótulos transparentes com halo fino e rotação automática em parcelas inclinadas (`Tratamento • Bloco` ou `Talhão` + média + classes `A/M/B`), grade inferior/direita vertical (`6,5 pt`, sem decimais), seta norte, escala métrica, legenda limpa (`DejaVu Sans`, sem `Banda 1 (Gray)`, 3 casas decimais) acompanhada de **ficha técnica explicando a fórmula e a base lógica do índice da prancha**, descrição do estudo e selo DOI/SHA-256; **Páginas 2..N A4 Retrato** com identificação técnica completa, tabelas vetoriais e gráficos 300 DPI — ou clique em **"Abrir no Compositor de Impressão do QGIS"** para edição livre.
  - **Planilha `.xlsx` e Script `.R` (`ExpDes.pt`):** mantidos como **exportações opcionais (desativadas por padrão)** — podem ser ativadas antes da execução ou geradas sob demanda diretamente pelos botões opcionais do painel de relatório.
