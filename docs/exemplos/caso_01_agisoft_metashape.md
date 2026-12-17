# Caso 1 — Do Ortomosaico no Agisoft Metashape à Regressão Polinomial de Doses e Relatório Cartográfico (GEMAP SR1 v0.50.0)

Este tutorial apresenta o fluxo completo de trabalho no **GEMAP SR1 (v0.50.0)** a partir de um ortomosaico gerado no **Agisoft Metashape** (VANT RGB ou Multiespectral — ex.: DJI Mavic 3M, MicaSense RedEdge/Altum ou câmera RGB), cobrindo desde a exportação radiométrica recomendada até a criação de parcelas com **Doses de Nitrogênio (`0; 50; 100; 150; 200 kg/ha`)**, extração de índices espectrais, ajuste de **Regressão Polinomial com Dose Ótima ($x^*$)** e leitura do **PDF Cartográfico Multipáginas (300 DPI)**.

---

## Cenário Agronômico de Referência

| Parâmetro do Estudo | Especificação |
| :--- | :--- |
| **Sensor / Processamento** | VANT RGB ou Multiespectral (DJI Mavic 3M / MicaSense / RGB) processado no **Agisoft Metashape** |
| **Cultura / Experimento** | Milho (*Zea mays*) — Curva de resposta à adubação nitrogenada em cobertura |
| **Delineamento** | **DBC** (Blocos Casualizados) com **4 blocos (`B01`–`B04`) × 5 doses** (`N = 20` parcelas) |
| **Fator Quantitativo** | **Doses de Nitrogênio:** `0; 50; 100; 150; 200` \| **Unidade:** `kg/ha` |
| **Índices Extraídos** | `EXGR` (RGB) e/ou `NDVI`, `NDRE`, `OSAVI` (Multiespectral) |
| **Produtos Finais** | `Relatorio_*.json` (Schema 1.0) + **PDF Cartográfico 300 DPI** (vírgula `pt-BR`) + gráfico 300 DPI da curva ajustada + script `.R` (`ExpDes.pt`, opcional) |

---

## Passo 0 — Exportação Recomendada no Agisoft Metashape

A qualidade da estatística espectral no QGIS depende diretamente de como o ortomosaico é calibrado e exportado no **Agisoft Metashape**. Siga o checklist abaixo antes de abrir o arquivo no QGIS:

1. **Calibração Radiométrica (câmeras multiespectrais — Mavic 3M, MicaSense, Parrot Sequoia):**
   - Antes de gerar o ortomosaico (`Build Orthomosaic`), acesse **Tools → Calibrate Reflectance…**, marque **Use reflectance panels** (painel de calibração radiométrica fotografado antes/após o voo) e, se disponível, **Use sun sensor** (sensor de irradiância solar DLS/LS).
   - Em *Raster Calculator* ou *Export*, preserve os valores de reflectância sem aplicar estiramento visual ou balanço de branco artificial (evite *Enable color correction* em análises quantitativas multiespectrais).
2. **Projeção Cartográfica Métrica (`SIRGAS 2000 / UTM`):**
   - Em **File → Export → Export Orthomosaic → Export JPEG/TIFF/PNG…**, defina **Coordinate System** para o fuso métrico local **SIRGAS 2000 / UTM** (ex.: `EPSG:31981` — Fuso 21S para o Oeste do Paraná; `EPSG:31982` — Fuso 22S). Isso garante medições exatas de GSD, bordadura e área sem reprojeções desnecessárias.
3. **Formato GeoTIFF, BigTIFF e Compressão Sem Perdas:**
   - **File type:** `TIFF/GeoTIFF (*.tif)`
   - **TIFF compression:** **`LZW`** (sem perdas — **nunca** use `JPEG` em ortomosaicos analíticos, pois gera artefatos de compressão que distorcem índices espectrais!).
   - **Write BigTIFF file:** marque **`Yes`** (ou *Auto*) para ortomosaicos acima de `4 GB`.
   - **Write tiled TIFF:** marque **`Yes`** (acelera significativamente a leitura por blocos no `tile_engine.py` do GEMAP SR1).
4. **Tratamento do Canal Alpha e `NoData`:**
   - Marque **Write alpha channel** (recomendado) ou defina explicitamente o valor `NoData` de fundo (ex.: `0` ou `-9999`), evitando que as bordas pretas/brancas fora da área voada contaminem o histograma de Otsu. O GEMAP SR1 reconhece nativamente `gdal.GCI_AlphaBand` e descarta pixels de borda antes do cálculo dos índices.
5. **Conferência da Ordem das Bandas e GSD Alvo:**
   - **RGB (3 bandas + Alpha):** `B1 = Red`, `B2 = Green`, `B3 = Blue` (tipo `Byte` 8-bit).
   - **Multiespectral (MicaSense 5 bandas / Mavic 3M 4 bandas / Metashape 8 bandas):** confira no QGIS (*Propriedades da Camada → Informação*) a ordem exata das bandas (`Blue`, `Green`, `Red`, `RedEdge`, `NIR`) e o tipo de dado (`UInt16` escalado em `10000` ou `Float32` em `[0, 1]`).
   - **GSD alvo recomendado:** entre **`1,5 cm/px` e `5,0 cm/px`** para parcelas experimentais (garantindo centenas ou milhares de pixels válidos por parcela, inclusive com máscara de solo de Otsu).

---

## Passo 1 — Definição de Parcelas com Doses Quantitativas (`01A`/`01B` + Editor `1D`)

Carregue o ortomosaico exportado do Metashape no QGIS, abra o painel lateral **GEMAP SR1** e na **Etapa 1**:

1. Selecione a fonte **Ortofoto / Raster Multibanda (Projeto)** e aponte o ortomosaico do Metashape.
2. Informe a **Data da Imagem** no formato brasileiro `DD/MM/AA` (ex.: `26/10/26` → exibida como `26/10/2026` no relatório e salva como tag `261026` nos arquivos).
3. Crie a malha de parcelas usando **`1A` (4 Cantos)** clicando nos 4 vértices do experimento no mapa (ou **`1B` Dimensões**):
   - **Modo da Camada:** mude de *Talhões Comerciais* (padrão) para **`Experimento Agronômico`** (`AREA_MODE = Experimento`).
   - **Nº de Blocos (Linhas):** `4` | **Nº de Colunas (Parcelas/Bloco):** `5` | **Semente (`RANDOM_SEED`):** `42`.
   - **Natureza dos Tratamentos (`TRAT_NATURE`):** selecione **`Quantitativo (Doses + Unidade)`**.
   - **Valores das Doses (`DOSE_VALUES`):** digite **`0; 50; 100; 150; 200`**.
   - **Unidade da Dose (`DOSE_UNIT`):** selecione **`kg/ha`** (ou qualquer outra das 18 unidades pré-configuradas / unidade livre).
4. **Confira ou ajuste o croqui real de campo no Editor Interativo `1D`:**
   - Clique em **`1D — Editor de Croqui / Talhões`**: a matriz 2D colorida exibirá cada parcela com seu rótulo limpo **`0 kg/ha`**, **`50 kg/ha`**, **`100 kg/ha`**, **`150 kg/ha`** e **`200 kg/ha`** (sem o prefixo genérico `T1, T2...`).
   - Caso o sorteio de campo seja diferente, cole diretamente do Excel (`Ctrl+V`) ou ajuste as células clicando na matriz; ao salvar, o GEMAP grava automaticamente:
     - `Tratamento` (`"0 kg/ha"` .. `"200 kg/ha"`)
     - `Trat_Tipo` (`"Quantitativo"`)
     - `Dose_Val` (`0.0`, `50.0`, `100.0`, `150.0`, `200.0` em `Double`)
     - `Dose_Unid` (`"kg/ha"`)
     - `Area_ha` (área geodésica real em hectares).
5. Defina o **Recuo de Bordadura (m)** na Etapa 1 (ex.: **`0,30 m`**) para descartar o efeito de borda das linhas externas da parcela — o recuo é sempre aplicado em projeção métrica UTM sem alterar o vetor original.

---

## Passo 2 — Inspetor Pré-Voo (QA) e Extração de Índices (`02A`)

1. **Verifique o Diagnóstico Pré-Voo (QA)** na Etapa 1 (executado em `< 50 ms`):
   - Confirme o status **`OK`** (verde): SRC métrico válido (`EPSG:31981`), interseção 100% entre parcelas e ortomosaico, **GSD** (ex.: `2,45 cm/px`), densidade amostral elevada (ex.: `~18 500 px/parcela`), **`NoData: 0,0%`** e **Saturação Radiométrica `< 5,0%`**.
   - Esse diagnóstico (`raster_source` + `qa_summary`) é gravado automaticamente no manifesto `Relatorio_Extracao_*.json` e propagado para a Prancha Cartográfica.
2. **Na Etapa 2 — Sensor, Perfil e Classificação:**
   - Escolha o preset compatível com o seu ortomosaico do Metashape (ex.: **Drone RGB** para `EXGR`/`GLI`/`VARI` ou **Drone Multiespectral — Metashape / MicaSense / Mavic 3M** para `NDVI`/`NDRE`/`OSAVI`/`CIRE`).
   - *(Opcional)* Clique em **Definir Limiares (Histograma)** para confirmar o corte simétrico **`Média ± k·DP`** (padrão `k = 0,5`) ou ajustar limiares manuais.
   - Clique no botão principal da Etapa 2 para abrir o **Assistente de Execução Contextual**, marque apenas os índices desejados (ex.: **`EXGR`** ou **`NDVI`** + **`NDRE`**), mantenha **Remover Solo (Otsu)** marcado para ortomosaicos de alta resolução e execute.
3. **Saídas geradas automaticamente (padrão `<INDICE>_<DATA>`):**
   - `Rasters/EXGR_261026.tif` (GeoTIFF Float32 *tiled* LZW + `.qml`)
   - `Vetores/GEMAP_261026.gpkg` (tabela `EXGR_261026` com `EXGR_Med`, `EXGR_DP`, `EXGR_IUD`, `FCV_Pct`, `Solo_Sup_Pct`, `EXGR_P_Baixo/Medio/Alto`, preservando `Trat_Tipo`, `Dose_Val` e `Dose_Unid`)
   - `Relatorios/Relatorio_Extracao_Indices_261026.json` (com `qa_summary`, `raster_source` e `k_std`).

---

## Passo 3 — Análise de Regressão Polinomial (`3C` / `03B`) e Interpretação do Relatório

1. Na **Etapa 3**, clique em **`3C — Parcelas Experimentais (ANOVA / Regressão)`** (`03B`):
   - Selecione a camada extraída `EXGR_261026` (ou `NDVI_261026`).
   - O assistente detectará automaticamente os metadados da Etapa 1 e exibirá o selo:  
     **`Detectado: Quantitativo — 5 doses (kg/ha)`**.
   - Selecione o delineamento **`DBC`** (colunas `Tratamento` e `Bloco`), mantenha **Natureza da Análise** em **`Automático (detectar camada)`** e **Grau Máximo** em **`Automático (até 3º grau)`**.
   - Preencha **Responsável Técnico**, **Instituição de Pesquisa** e metadados do projeto.
   - *(Opcional)* Marque **Exportar Script R (`ExpDes.pt`)** e/ou **Exportar Planilha Excel (`.xlsx`)** caso deseje replicar a regressão no R ou inspecionar as abas `Regressao_Polinomial` e `Desdobr_Quantitativo` (ambas com **ponto decimal** preservado).
   - Clique em **Executar**.

2. **Interpretação dos Resultados Gerados:**
   - **Página 1 — Prancha Cartográfica A4 Paisagem (300 DPI):**
     - Exibe o mapa temático do índice sob contorno vetorial transparente, rótulos legíveis com halo fino (`0 kg/ha • B01 (0,421)` / `A:12% M:44% B:44%`), grade inferior/direita sem decimais, legenda em vírgula decimal `pt-BR`, bloco **Descrição do Estudo** (Data `DD/MM/AAAA` + Fonte do Raster), bloco **Qualidade da Imagem Raster (QA)**, **Ficha Técnica Dinâmica do Índice**, quadro **`COMO LER OS RÓTULOS NO MAPA`** (`Baixo: < Média−0,5·DP | Médio: ±0,5·DP | Alto: > Média+0,5·DP` e `Solo (%)` pela máscara de Otsu) e carimbo **DOI / SHA-256**.
   - **Páginas 2..N — Laudo Técnico-Estatístico de Regressão Polinomial (vírgula `pt-BR`):**
     - **Pressupostos & Alertas (`⚠ Atenção:`):** checa **Shapiro-Wilk**, **Bartlett** e **Levene**; se houver violação, Desvio da Regressão significativo (`p < 0,05`), $R^2 < 0,70$ ou Dose Ótima fora da faixa testada, exibe automaticamente quadros de destaque âmbar/vermelho.
     - **Quadro da ANOVA (DBC)** seguido do **Cartão da Equação Ajustada** (ex.: `ŷ = 0,4250 + 0,00547·x − 0,0000192·x²`, `R² = 0,9955`, `R²_aj = 0,9912`, **`Dose Ótima (Máximo): x* = 142,45 kg/ha → ŷ* = 0,8146 (dentro da faixa testada)`**).
     - **Quadro de Desdobramento da Regressão Polinomial:** apresenta `Reg. Linear (1º grau)`, `Reg. Quadrático (2º grau) ★`, `Reg. Cúbico (3º grau)` e **`Desvio da Regressão`** (com selo `⚠` se `p < 0,05`), mais a tabela de **Médias Observadas vs. Preditas ($\hat{y}$)** por dose.
   - **Script `.R` Opcional (`ExpDes.pt`):** gerado com coluna numérica `Dose` em ponto decimal (`0`, `50`, `100`, `150`, `200`) e chamada `dbc(dados$Dose, dados$Bloco, dados$EXGR_Med, quali = FALSE, sigT = 0.05, sigF = 0.05)`, pronto para auditoria no RStudio.

---

## Figuras Ilustrativas Geradas pelo GEMAP SR1 v0.50.0

### 1. Prancha Cartográfica A4 Paisagem (Página 1 — 300 DPI)
![Prancha Cartográfica A4 Paisagem v0.50.0 — QA, Legenda pt-BR e Guia de Rótulos](../img/caso01_prancha_metashape.png)

### 2. Curva de Regressão Polinomial com Dose Ótima ($x^*$, 300 DPI)
![Curva de Regressão Polinomial 300 DPI — Doses de Nitrogênio e Dose Ótima](../img/caso01_regressao_doses.png)

### 3. Análise Complementar de Talhões (2×2) e Zonas de Manejo ML (K-Means++)
![Comparação de Talhões 2×2 e Zonas de Manejo ML K-Means++](../img/caso01_talhoes_ml.png)

---

## Como Reproduzir com Seu Próprio Ortomosaico do Metashape

1. Exporte seu ortomosaico no **Agisoft Metashape** seguindo o **Passo 0** (`GeoTIFF/BigTIFF`, compressão `LZW`, `SIRGAS 2000 / UTM`, canal Alpha ativo e calibração radiométrica para sensores multiespectrais).
2. Carregue o `.tif` no QGIS e execute as **Etapas 1, 2 e 3** descritas acima (substituindo as doses `0; 50; 100; 150; 200` e a unidade `kg/ha` pelos níveis reais do seu ensaio — ou utilizando o modo **Talhões Comerciais + ML (`3A`)** para áreas de produção).
3. Para substituir ou adicionar capturas reais da sua equipe neste repositório, basta salvar novos arquivos `.png` (`900–1600 px`) na pasta `docs/img/` mantendo os nomes `caso01_prancha_metashape.png`, `caso01_regressao_doses.png` e `caso01_talhoes_ml.png` (ou criando um novo estudo de caso em `docs/exemplos/`).
