# Exemplos Práticos e Estudos de Caso — GEMAP SR1 (v0.50.0)

Este diretório reúne tutoriais ilustrados e roteiros passo a passo para apoiar o treinamento de estudantes, técnicos e pesquisadores no uso do **GEMAP SR1** no QGIS 3.34 LTR+ e QGIS 4.x.

---

## Estudos de Caso Disponíveis

1. ✅ [**Caso 1 — Do Ortomosaico no Agisoft Metashape à Regressão Polinomial de Doses e Relatório Cartográfico**](caso_01_agisoft_metashape.md)
   - Exportação recomendada no **Agisoft Metashape** (`GeoTIFF/BigTIFF`, `LZW`, `SIRGAS 2000 / UTM`, calibração radiométrica e bandas), criação de parcelas com **Doses de Nitrogênio (`0; 50; 100; 150; 200 kg/ha`)** em `01A/01B` e Editor `1D`, extração contextual (`02A`), **Regressão Polinomial com Dose Ótima ($x^*$)** (`3C / 03B`), interpretação da Prancha 300 DPI (`QA`, `COMO LER OS RÓTULOS NO MAPA`, alertas `⚠ Atenção:`) e visão complementar de Talhões/ML (`3A`).

---

## Próximos Estudos de Caso Planejados

2. **Caso 2 — Monitoramento de Talhões Comerciais com Sentinel-2 (Copernicus Browser) & Zonas ML (`3A`)**
   - Importação direta do arquivo `.zip` ou `.SAFE`, compensação `BOA -1000` e máscara `SCL`, extração de `OSAVI`/`NDRE`, comparação entre talhões com tamanhos de efeito, gráfico 2×2, **K-Means++ (Silhouette)** e **Hotspots Getis-Ord $G_i^*$**.
3. **Caso 3 — Estresse Hídrico por Termografia Infravermelha (DJI Mavic 3T / CWSI)**
   - Detecção automática da unidade radiométrica (Centikelvin → `°C`), calibração de $T_{\text{wet}}/T_{\text{dry}}$ e mapas `TempC_<DATA>` e `CWSI_<DATA>` (`02B`).
4. **Caso 4 — Séries Temporais Multi-Datas, Mapa `Δ` e Manchas Persistentes (`3B`)**
   - Seleção guiada de camadas por índice (`Vetores/GEMAP_<DDMMAA>.gpkg`), datas editáveis `DD/MM/AAAA`, malha pareada intra-talhão, raster `Delta_<INDICE>_<D1>_a_<D2>.tif`, **AACVV** e mapa de **Manchas Persistentes Espaço-Temporais**.

---

## Como Adicionar ou Atualizar Exemplos

1. Salve as figuras geradas pelo plugin ou capturas de tela (`.png`, largura recomendada `900–1600 px`) em `docs/img/`.
2. Crie ou edite o arquivo Markdown correspondente nesta pasta (ex.: `docs/exemplos/caso_02_sentinel2_talhoes_ml.md`).
3. Caso inclua rasters ou GeoPackages de demonstração, mantenha-os recortados para a área de teste (`< 5 MB` por arquivo) para preservar o repositório ágil no GitHub.
4. Envie as alterações normalmente via Git após revisão pela equipe GEMAP.
