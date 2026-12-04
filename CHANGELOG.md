# Changelog — GEMAP SR1

Todas as mudanças relevantes deste complemento são registradas neste arquivo, seguindo o formato [Keep a Changelog](https://keepachangelog.com/pt-BR/1.1.0/) e [Versionamento Semântico](https://semver.org/lang/pt-BR/).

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
