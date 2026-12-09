# Fundamentação Metodológica e Equações — GEMAP SR1

Este documento consolida as formulações matemáticas, procedimentos radiométricos e métodos estatísticos implementados no **GEMAP SR1 (v0.40.0)**, servindo de referência técnica para artigos científicos, dissertações, teses e relatórios agronômicos.

---

## 1. Pré-Processamento e Normalização Radiométrica

### 1.1 Escala Uniforme por Sensor
Para preservar a relação física entre bandas espectrais (evitando distorções causadas por normalizações independentes por banda), todas as bandas inteiras carregadas em uma cena compartilham um **único fator de escala** $S$:

$$R_{\text{norm}} = \frac{DN}{S}$$

onde:
- **Sensores RGB 8-bit (`Byte`):** $S = 255$.
- **Reflectância 16-bit (`UInt16`, ex.: Sentinel-2 L2A e câmeras calibradas):** $S = 10\,000$.
- **DN bruto 16-bit (`UInt16` com $P_{99{,}9} > 10\,500$ ou $\max > 15\,000$):** $S = 65\,535$.
- **Dados já em ponto flutuante (`Float32`/`Float64`):** $S = 1$.

Quando não existe banda alfa explícita, apenas pixels em que **todas** as bandas carregadas são simultaneamente iguais a zero ($DN_k = 0\ \forall k$) são mascarados como `NoData` (`NaN`), preservando pixels escuros válidos com zero em apenas um canal.

### 1.2 Compensação de Offset Sentinel-2 (`BOA_ADD_OFFSET`) e Máscara `SCL`
A partir da *Processing Baseline 04.00* da ESA (janeiro de 2022), produtos Sentinel-2 L2A aplicam um deslocamento radiométrico aditivo de $+1\,000\ \text{DN}$ (registrado como `BOA_ADD_OFFSET = -1000` em `MTD_MSIL2A.xml`). O GEMAP SR1 lê o XML automaticamente (incluindo diretamente de arquivos `.zip` via `/vsizip/`) e aplica a compensação somente após mascarar o `NoData` de borda ($DN = 0$):

$$\rho_k = \frac{\max\left(1,\ DN_k + \text{BOA\_ADD\_OFFSET}\right)}{10\,000}, \quad \text{para } DN_k > 0$$

O piso mínimo de $1\ \text{DN}$ ($\rho = 0{,}0001$) impede valores negativos e instabilidades numéricas próximas a zero no denominador de razões espectrais como `NDVI` e `CIRE`. Em sensores de drone (`WebODM`, `Mavic 3M`, `Metashape`), essa compensação permanece rigorosamente desativada.

Quando a banda **Scene Classification Layer (`SCL`)** do Sentinel-2 L2A está presente, o empilhamento virtual (`GDAL BuildVRT` em maior resolução com reamostragem *Nearest Neighbour*) alinha a `SCL` à grade final e descarta automaticamente as classes inválidas:
- `0` (*NoData*), `1` (*Saturado/Defeituoso*), `3` (*Sombra de nuvem*), `8` (*Nuvem média probabilidade*), `9` (*Nuvem alta probabilidade*), `10` (*Cirrus*) e `11` (*Neve/Gelo*).

---

## 2. Índices Espectrais Implementados

Adotando $\varepsilon = 10^{-7}$ para proteção contra divisão por zero, os 13 índices disponíveis em `core/raster_ops.py` são definidos conforme a tabela abaixo:

| Índice | Bandas Requeridas | Equação Matemática | Referência |
| :--- | :---: | :--- | :--- |
| **NGRDI** | $R, G$ | $\dfrac{G - R}{G + R + \varepsilon}$ | Tucker (1979) |
| **VARI** | $R, G, B$ | $\dfrac{G - R}{G + R - B + \varepsilon}$ | Gitelson et al. (2002) |
| **GLI** | $R, G, B$ | $\dfrac{2G - R - B}{2G + R + B + \varepsilon}$ | Louhaichi et al. (2001) |
| **EXG** | $R, G, B$ | $\dfrac{2G - R - B}{R + G + B + \varepsilon}$ | Woebbecke et al. (1995) |
| **EXGR** | $R, G, B$ | $\dfrac{2G - R - B}{R + G + B + \varepsilon} - \dfrac{1{,}4R - G}{R + G + B + \varepsilon}$ | Meyer & Neto (2008) |
| **BI** | $R, G, B$ | $\sqrt{\dfrac{R^2 + G^2 + B^2}{3}}$ | Escadafal (1989) |
| **NDVI** | $R, \text{NIR}$ | $\dfrac{\text{NIR} - R}{\text{NIR} + R + \varepsilon}$ | Rouse et al. (1974) |
| **GNDVI** | $G, \text{NIR}$ | $\dfrac{\text{NIR} - G}{\text{NIR} + G + \varepsilon}$ | Gitelson et al. (1996) |
| **OSAVI** | $R, \text{NIR}$ | $\dfrac{1{,}16\,(\text{NIR} - R)}{\text{NIR} + R + 0{,}16 + \varepsilon}$ | Rondeaux et al. (1996) |
| **SAVI** | $R, \text{NIR}$ | $1{,}5 \cdot \dfrac{\text{NIR} - R}{\text{NIR} + R + 0{,}5 + \varepsilon}$ | Huete (1988) |
| **MSAVI** | $R, \text{NIR}$ | $\dfrac{2\,\text{NIR} + 1 - \sqrt{(2\,\text{NIR} + 1)^2 - 8(\text{NIR} - R)}}{2}$ | Qi et al. (1994) |
| **NDRE** | $\text{RE}, \text{NIR}$ | $\dfrac{\text{NIR} - \text{RE}}{\text{NIR} + \text{RE} + \varepsilon}$ | Barnes et al. (2000) |
| **CIRE** | $\text{RE}, \text{NIR}$ | $\dfrac{\text{NIR}}{\text{RE} + \varepsilon} - 1$ | Gitelson et al. (2003) |

---

## 3. Termografia Infravermelha e Índice de Estresse Hídrico (CWSI)

### 3.1 Conversão Radiométrica para Graus Celsius ($T_c$)
- **Celsius Direto:** $T_c = DN$
- **Centikelvin (padrão DJI Mavic 3T / Zenmuse H20T):** $T_c = \dfrac{DN}{100} - 273{,}15$
- **Decikelvin:** $T_c = \dfrac{DN}{10} - 273{,}15$
- **Linear:** $T_c = DN \cdot a + b$

Valores fisicamente espúrios fora do intervalo $[-40\,^\circ\text{C},\ 120\,^\circ\text{C}]$ são descartados como `NaN`.

### 3.2 Formulação Empírica do CWSI
Seguindo Idso et al. (1981) e Jackson et al. (1981), o *Crop Water Stress Index* normaliza a temperatura do dossel entre a linha de base bem hidratada ($T_{\text{wet}}$) e a linha de base sob estresse máximo ($T_{\text{dry}}$):

$$\text{CWSI} = \text{clip}\!\left(\frac{T_c - T_{\text{wet}}}{\max(\varepsilon,\ T_{\text{dry}} - T_{\text{wet}})},\ 0,\ 1\right)$$

No modo automático, $T_{\text{wet}} = P_5(T_c)$ e $T_{\text{dry}} = P_{95}(T_c)$ sobre os pixels válidos da área analisada; no modo manual, ambos são informados pelo usuário. A paleta temática é invertida (verde = dossel frio / baixo estresse; vermelho = aquecimento / estresse hídrico).

---

## 4. Segmentação de Solo, Classificação em Zonas, Daninhas e IUD%

1. **Remoção de Solo Exposto (Otsu, 1979):** maximiza a variância entre classes $\sigma_B^2(t) = \omega_0(t)\omega_1(t)[\mu_0(t) - \mu_1(t)]^2$ em histograma de 256 níveis sobre o índice-base vegetativo (`EXGR` para RGB ou `OSAVI` para multiespectral). A fração de cobertura vegetal intra-parcela é dada por:
   $$\text{FCV}\% = 100 \cdot \frac{n_{\text{veg}}}{n_{\text{total}}}, \qquad \text{Solo\_Sup}\% = 100 - \text{FCV}\%$$
   Em imagens orbitais (`GSD ≥ 1 m`), o corte binário de Otsu inicia desativado por padrão devido ao efeito de pixel misto.

2. **Classificação em 3 Zonas e Filtragem Espacial:**
   - **Simétrica:** corte inferior $L_1 = \mu - k\sigma$ e superior $L_2 = \mu + k\sigma$ (padrão $k = 0{,}5$).
   - **Manual Assimétrica:** limiares $L_1 < L_2$ ajustados diretamente pelo usuário no histograma.
   - **Filtragem (alta resolução / VANT):** filtro de Mediana ($m \times m$) seguido de *GDAL SieveFilter* em memória (8-conectividade) para eliminação de ruídos isolados; automaticamente desativada em `GSD ≥ 1 m` ou `< 15 px/parcela`.

3. **Detecção Isolada de Plantas Daninhas (`02C`):** sobre a máscara vegetativa, estima-se um limiar robusto contra assimetria via desvio absoluto mediano normalizado ($\text{MAD}_n = 1{,}4826 \cdot \text{mediana}(|x - \tilde{x}|)$):
   $$t_{\text{dan}} = \tilde{x} + \max(0{,}03,\ 1{,}5 \cdot \text{MAD}_n)$$
   Os pixels acima de $t_{\text{dan}}$ são rotulados por componentes conexos (`scipy.ndimage.label`) e filtrados pelos limites físicos de área mínima ($\text{cm}^2$) e máxima ($\text{m}^2$).

4. **Índice de Uniformidade de Dossel ($\text{IUD}\%$):** combina a homogeneidade interna da parcela com a sua fração de cobertura vegetal ($f_{\text{FCV}} = \text{FCV}\%/100$, ou $1{,}0$ quando sem máscara de solo):
   $$\text{CV}_{\text{intra}} = \frac{|\sigma_{\text{parcela}}|}{\max(|\mu_{\text{parcela}}|,\ 0{,}05)}, \qquad \text{IUD}\% = 100 \cdot \left(1 - \min(1,\ \text{CV}_{\text{intra}})\right) \cdot f_{\text{FCV}}$$

---

## 5. Métodos Estatísticos Implementados (`core/stats_ops.py`)

### 5.1 Experimentos em Parcelas (`3A` — DIC, DBC, DQL, Fatorial Duplo e Parcelas Subdivididas)
- **DIC (Delineamento Inteiramente Casualizado):** ANOVA de um fator clássico.
- **DBC (Delineamento em Blocos Casualizados — Balanceado ou Desbalanceado):** utiliza ajuste por Mínimos Quadrados Ordinários (**Soma de Quadrados Parcial Tipo II** via decomposição matricial `np.linalg.lstsq`), garantindo decomposição ortogonal exata no caso balanceado e somas de quadrados sempre não-negativas e válidas quando há perda de parcelas.
- **DQL (Delineamento em Quadrado Latino — Balanceado ou Desbalanceado):** decompõe a variação total em *Tratamentos*, *Linhas*, *Colunas* e *Resíduo* (fórmulas fechadas ortogonais no caso $k \times k$ balanceado; MQO Parcial Tipo II quando há parcelas perdidas).
- **Fatorial Duplo ($A \times B$ em DIC ou DBC):** estima $SQ_A$, $SQ_B$, $SQ_{A \times B}$ (além de $SQ_{\text{Blocos}}$ em DBC) e $SQ_{\text{Res}}$ (Tipo II para casos desbalanceados). Quando a interação $A \times B$ é significativa ($p_{A \times B} < \alpha$), executa-se automaticamente o **desdobramento completo** dos efeitos simples ($A$ dentro de cada nível $B_j$ com letras minúsculas na coluna; $B$ dentro de cada nível $A_i$ com letras MAIÚSCULAS na linha).
- **Parcelas Subdivididas (*Split-Plot* em DIC ou DBC):** separa rigorosamente o erro da parcela principal (**Erro A**, testando o Fator A com $\text{CV}_a$) e o erro da subparcela (**Erro B**, testando o Fator B e a interação $A \times B$ com $\text{CV}_b$). No desdobramento de $A$ dentro de cada nível de $B_j$ sob interação significativa, aplica-se o erro composto e os graus de liberdade efetivos pela **aproximação de Satterthwaite (1946)**:
  $$\text{QM}_{\text{comp}} = \frac{\text{QM}_{\text{Erro A}} + (b - 1)\,\text{QM}_{\text{Erro B}}}{b}, \qquad \nu_{\text{eff}} = \frac{\left(\text{QM}_{\text{Erro A}} + (b - 1)\,\text{QM}_{\text{Erro B}}\right)^2}{\dfrac{\text{QM}_{\text{Erro A}}^2}{\nu_A} + \dfrac{\left((b - 1)\,\text{QM}_{\text{Erro B}}\right)^2}{\nu_B}}$$
- **Pressupostos da ANOVA:** normalidade dos resíduos pelo teste de **Shapiro-Wilk** e homogeneidade das variâncias pelos testes de **Bartlett** e **Levene (centrado na mediana / Brown-Forsythe)**; todos os $p$-valores da distribuição $F$ usam a função de sobrevivência exata `scipy.stats.f.sf`.
- **Comparação Múltipla — Teste de Tukey-Kramer ($\alpha = 0{,}05$ ou $0{,}01$):** amplitude estudentizada $q_{\alpha;\,k,\,\nu}$ via `scipy.stats.studentized_range.ppf`, com diferença mínima significativa exata para cada par $(i, j)$ (inclusive para $n_i \ne n_j$ e $\nu_{\text{eff}}$ fracionário):
  $$\text{DMS}_{ij} = q_{\alpha;\,k,\,\nu}\sqrt{\frac{\text{QM}_{\text{Res}}}{2}\left(\frac{1}{n_i} + \frac{1}{n_j}\right)}$$
- **Atribuição Exata de Letras (Piepho, 2004):** implementa o algoritmo de inserção e absorção de **cliques maximais** sobre o grafo de não-significância par-a-par, garantindo representação exata mesmo em matrizes de comparações não-contíguas.

### 5.2 Análise de Talhões Comerciais Sem ANOVA (`3B`)
- **Dentro de Cada Talhão:** média, mediana, DP, CV%, amplitude interquartil ($\text{IQR} = Q_3 - Q_1$), IUD%, percentuais por zona e correlação linear de Pearson com as coordenadas espaciais ($r_X$, $r_Y$) para detecção de gradientes de fertilidade/relevo.
- **Comparação Entre Talhões:**
  - $k = 2$ talhões: seleção entre **Teste *t* de Welch** (quando ambos os grupos atendem normalidade por Shapiro-Wilk, $p \ge 0{,}05$) e **Mann-Whitney U** bilateral (caso contrário), evitando inflação do Erro Tipo I.
  - $k \ge 3$ talhões: **Kruskal-Wallis** global seguido de comparações múltiplas par-a-par (Mann-Whitney U) com correção de multiplicidade sequencial de **Holm-Bonferroni (1979)** e letras via Piepho (2004).

### 5.3 Séries Temporais Multi-Datas e AACVV (`3C`)
- Pareamento longitudinal por unidade (`Plot_ID`) entre $m \ge 2$ datas ordenadas cronologicamente $t_1 < t_2 < \dots < t_m$ (em dias).
- **Testes longitudinais:** Teste *t* pareado e Wilcoxon pareado ($m = 2$) ou **Teste de Friedman** seguido de Wilcoxon par-a-par com correção de Holm ($m \ge 3$).
- **Taxa de Evolução Diária:** $\dfrac{y_{t_m} - y_{t_1}}{t_m - t_1}$.
- **Área Abaixo da Curva de Vigor Vegetativo ($\text{AACVV}$):** integração numérica trapezoidal adaptada do conceito de AUDPC (Shaner & Finney, 1977):
  $$\text{AACVV} = \sum_{j=1}^{m-1} \frac{y_{t_j} + y_{t_{j+1}}}{2}\,(t_{j+1} - t_j)$$
  Quando a camada contém colunas de delineamento (`Tratamento` e opcionalmente `Bloco`), executa-se também a ANOVA + Teste de Tukey diretamente sobre a $\text{AACVV}$ de cada parcela.

---

## 6. Referências Bibliográficas Principais

- Barnes, E. M., et al. (2000). Coincident detection of crop water stress, nitrogen status and canopy density using ground-based multispectral data. *Proc. 5th International Conference on Precision Agriculture*.
- Gitelson, A. A., Kaufman, Y. J., & Merzlyak, M. N. (1996). Use of a green channel in remote sensing of global vegetation from EOS-MODIS. *Remote Sensing of Environment*, 58(3), 289–298.
- Gitelson, A. A., et al. (2002). Novel algorithms for remote estimation of vegetation fraction. *Remote Sensing of Environment*, 80(1), 76–87.
- Gitelson, A. A., Gritz, Y., & Merzlyak, M. N. (2003). Relationships between leaf chlorophyll content and spectral reflectance and algorithms for non-destructive chlorophyll assessment in higher plant leaves. *Journal of Plant Physiology*, 160(3), 271–282.
- Holm, S. (1979). A simple sequentially rejective multiple test procedure. *Scandinavian Journal of Statistics*, 6(2), 65–70.
- Huete, A. R. (1988). A soil-adjusted vegetation index (SAVI). *Remote Sensing of Environment*, 25(3), 295–309.
- Idso, S. B., et al. (1981). Normalizing the stress-degree-day parameter for environmental variability. *Agricultural Meteorology*, 24, 45–55.
- Jackson, R. D., et al. (1981). Canopy temperature as a crop water stress indicator. *Water Resources Research*, 17(4), 1133–1138.
- Louhaichi, M., Borman, M. M., & Johnson, D. E. (2001). Spatially located platform and aerial photography for documentation of grazing impacts on wheat. *Geocarto International*, 16(1), 65–70.
- Meyer, G. E., & Neto, J. C. (2008). Verification of color vegetation indices for automated crop imaging applications. *Computers and Electronics in Agriculture*, 63(2), 282–293.
- Otsu, N. (1979). A threshold selection method from gray-level histograms. *IEEE Transactions on Systems, Man, and Cybernetics*, 9(1), 62–66.
- Piepho, H.-P. (2004). An algorithm for a letter-based representation of all-pairwise comparisons. *Journal of Computational and Graphical Statistics*, 13(2), 456–466.
- Qi, J., et al. (1994). A modified soil adjusted vegetation index. *Remote Sensing of Environment*, 48(2), 119–126.
- Rondeaux, G., Steven, M., & Baret, F. (1996). Optimization of soil-adjusted vegetation indices. *Remote Sensing of Environment*, 55(2), 95–107.
- Rouse, J. W., et al. (1974). Monitoring vegetation systems in the Great Plains with ERTS. *NASA SP-351*, 309–317.
- Satterthwaite, F. E. (1946). An approximate distribution of estimates of variance components. *Biometrics Bulletin*, 2(6), 110–114.
- Shaner, G., & Finney, R. E. (1977). The effect of nitrogen fertilization on the expression of slow-mildewing resistance in Knox wheat. *Phytopathology*, 67(8), 1051–1056.
- Woebbecke, D. M., et al. (1995). Color indices for weed identification under various soil, residue, and lighting conditions. *Transactions of the ASAE*, 38(1), 259–269.
