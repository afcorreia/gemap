# Fundamentação Metodológica e Equações — GEMAP SR1

Este documento consolida as formulações matemáticas, procedimentos radiométricos, métodos de Machine Learning espacial e modelos estatísticos implementados no **GEMAP SR1 (v0.50.0)**, servindo de referência técnica para artigos científicos, dissertações, teses e relatórios agronômicos.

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

Quando não existe banda alfa explícita (`gdal.GCI_AlphaBand`), apenas pixels em que **todas** as bandas carregadas são simultaneamente iguais a zero ($DN_k = 0\ \forall k$) são mascarados como `NoData` (`NaN`), preservando pixels escuros válidos com zero em apenas um canal.

### 1.2 Compensação de Offset Sentinel-2 (`BOA_ADD_OFFSET`) e Máscara `SCL`
A partir da *Processing Baseline 04.00* da ESA (janeiro de 2022), produtos Sentinel-2 L2A aplicam um deslocamento radiométrico aditivo de $+1\,000\ \text{DN}$ (registrado como `BOA_ADD_OFFSET = -1000` em `MTD_MSIL2A.xml`). O GEMAP SR1 lê o XML automaticamente (incluindo diretamente de arquivos `.zip` via `/vsizip/`) e aplica a compensação somente após mascarar o `NoData` de borda ($DN = 0$):

$$\rho_k = \frac{\max\left(1,\ DN_k + \text{BOA\_ADD\_OFFSET}\right)}{10\,000}, \quad \text{para } DN_k > 0$$

O piso mínimo de $1\ \text{DN}$ ($\rho = 0{,}0001$) impede valores negativos e instabilidades numéricas próximas a zero no denominador de razões espectrais como `NDVI` e `CIRE`. Em sensores de drone (`Agisoft Metashape`, `WebODM`, `Mavic 3M`, `MicaSense`), essa compensação permanece rigorosamente desativada.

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

No modo automático, $T_{\text{wet}} = P_5(T_c)$ e $T_{\text{dry}} = P_{95}(T_c)$ sobre os pixels válidos da ROI; no modo manual, ambos são informados pelo usuário. A paleta temática é invertida (verde = dossel frio / baixo estresse; vermelho = aquecimento / estresse hídrico).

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

4. **Índice de Uniformidade de Dossel ($\text{IUD}\%$):** combina a homogeneidade interna da parcela/talhão com a sua fração de cobertura vegetal ($f_{\text{FCV}} = \text{FCV}\%/100$, ou $1{,}0$ quando sem máscara de solo):
   $$\text{CV}_{\text{intra}} = \frac{|\sigma_{\text{unidade}}|}{\max(|\mu_{\text{unidade}}|,\ 0{,}05)}, \qquad \text{IUD}\% = 100 \cdot \left(1 - \min(1,\ \text{CV}_{\text{intra}})\right) \cdot f_{\text{FCV}}$$

---

## 5. Estatística Experimental (`3C` / `03B` — `core/stats_ops.py`)

### 5.1 Delineamentos Experimentais (Fatores Qualitativos)
- **DIC (Delineamento Inteiramente Casualizado):** ANOVA de um fator clássico.
- **DBC (Delineamento em Blocos Casualizados — Balanceado ou Desbalanceado):** ajuste por Mínimos Quadrados Ordinários (**Soma de Quadrados Parcial Tipo II** via decomposição matricial `np.linalg.lstsq`), garantindo decomposição ortogonal exata no caso balanceado e somas de quadrados não-negativas quando há parcelas perdidas.
- **DQL (Delineamento em Quadrado Latino — Balanceado ou Desbalanceado):** decompõe a variação total em *Tratamentos*, *Linhas*, *Colunas* e *Resíduo* (fórmulas fechadas no caso $k \times k$ balanceado; MQO Parcial Tipo II no desbalanceado).
- **Fatorial Duplo ($A \times B$ em DIC ou DBC):** estima $SQ_A$, $SQ_B$, $SQ_{A \times B}$ (mais $SQ_{\text{Blocos}}$ em DBC) e $SQ_{\text{Res}}$. Sob interação significativa ($p_{A \times B} < \alpha$), executa-se o desdobramento completo dos efeitos simples ($A$ dentro de cada $B_j$ e $B$ dentro de cada $A_i$).
- **Parcelas Subdivididas (*Split-Plot* em DIC ou DBC):** separa rigorosamente o erro da parcela principal (**Erro A**, $\text{CV}_a$) e o erro da subparcela (**Erro B**, $\text{CV}_b$). No desdobramento de $A$ dentro de cada $B_j$ sob interação significativa, aplica-se o erro composto e os graus de liberdade efetivos pela **aproximação de Satterthwaite (1946)**:
  $$\text{QM}_{\text{comp}} = \frac{\text{QM}_{\text{Erro A}} + (b - 1)\,\text{QM}_{\text{Erro B}}}{b}, \qquad \nu_{\text{eff}} = \frac{\left(\text{QM}_{\text{Erro A}} + (b - 1)\,\text{QM}_{\text{Erro B}}\right)^2}{\dfrac{\text{QM}_{\text{Erro A}}^2}{\nu_A} + \dfrac{\left((b - 1)\,\text{QM}_{\text{Erro B}}\right)^2}{\nu_B}}$$
- **Pressupostos da ANOVA:** normalidade dos resíduos por **Shapiro-Wilk** e homogeneidade de variâncias por **Bartlett** e **Levene (centrado na mediana / Brown-Forsythe)**; todos os $p$-valores da distribuição $F$ usam `scipy.stats.f.sf`.
- **Comparação Múltipla — Teste de Tukey-Kramer ($\alpha = 0{,}05$ ou $0{,}01$):** amplitude estudentizada $q_{\alpha;\,k,\,\nu}$ via `scipy.stats.studentized_range.ppf`:
  $$\text{DMS}_{ij} = q_{\alpha;\,k,\,\nu}\sqrt{\frac{\text{QM}_{\text{Res}}}{2}\left(\frac{1}{n_i} + \frac{1}{n_j}\right)}$$
- **Atribuição Exata de Letras (Piepho, 2004):** algoritmo de **cliques maximais** sobre o grafo de não-significância par-a-par.

### 5.2 Regressão Polinomial Ortogonal / Sequencial para Fatores Quantitativos (`v0.50.0`)
Quando um tratamento ou fator possui níveis numéricos contínuos (doses $x_1 < x_2 < \dots < x_k$ com $k \ge 2$ níveis distintos, igualmente ou desigualmente espaçados, balanceados ou desbalanceados), a Soma de Quadrados de Tratamentos ($SQ_{\text{Trat}}$, com $k - 1$ graus de liberdade) é particionada sequencialmente por regressão polinomial de grau $d \in \{1, 2, 3\}$ ($d \le \min(3,\ k - 1)$), seguindo Draper & Smith (1998) e Ferreira (2019):

$$\hat{y}(x) = b_0 + b_1 x + b_2 x^2 + \dots + b_d x^d$$

Para estabilidade numérica em doses de alta magnitude (ex.: $0$ a $5\,000\ \text{kg/ha}$), o ajuste é efetuado na variável centrada e escalonada $z = (x - \bar{x}) / s_x$ via mínimos quadrados com decomposição SVD, seguido de expansão binomial exata para recuperar os coeficientes canônicos $[b_0, b_1, \dots, b_d]$ na unidade original de $x$.

1. **Partição Sequencial da Soma de Quadrados e Teste $F$ por Grau:**
   Denotando por $SQ_{\text{Reg}}^{(d)}$ a soma de quadrados explicada pelo polinômio de grau $d$ sobre a variação entre doses, o ganho sequencial do grau $d$ (1 grau de liberdade) é:
   $$\Delta SQ_d = SQ_{\text{Reg}}^{(d)} - SQ_{\text{Reg}}^{(d-1)}, \qquad F_d = \frac{\Delta SQ_d}{\text{QM}_{\text{Erro}}}, \qquad p_d = P\!\left(F_{1,\,\nu_{\text{Erro}}} \ge F_d\right)$$
   onde $\text{QM}_{\text{Erro}}$ e $\nu_{\text{Erro}}$ provêm do quadro geral da ANOVA do delineamento (ou $\text{QM}_{\text{Erro A}}$, $\text{QM}_{\text{Erro B}}$ e $\text{QM}_{\text{comp}}/\nu_{\text{eff}}$ de Satterthwaite em *Split-Plot*).

2. **Desvio da Regressão (*Lack of Fit*):**
   Para qualquer polinômio de grau $d < k - 1$, a parcela de $SQ_{\text{Trat}}$ não explicada pelo modelo define o **Desvio da Regressão** com $\nu_{\text{Desvio}} = (k - 1) - d$ graus de liberdade:
   $$SQ_{\text{Desvio}}^{(d)} = \max\!\left(0,\ SQ_{\text{Trat}} - SQ_{\text{Reg}}^{(d)}\right), \qquad \text{QM}_{\text{Desvio}}^{(d)} = \frac{SQ_{\text{Desvio}}^{(d)}}{(k - 1) - d}, \qquad F_{\text{Desvio}}^{(d)} = \frac{\text{QM}_{\text{Desvio}}^{(d)}}{\text{QM}_{\text{Erro}}}$$
   Um Desvio da Regressão significativo ($p_{\text{Desvio}} < \alpha$) indica falta de ajuste (*lack of fit*) e dispara automaticamente o selo visual **`⚠ Atenção:`** (`LACK_OF_FIT`). A identidade exata $\sum_{j=1}^{d} \Delta SQ_j + SQ_{\text{Desvio}}^{(d)} = SQ_{\text{Trat}}$ é preservada.

3. **Qualidade do Ajuste ($R^2$, $R^2_{\text{aj}}$, $R^2_{\text{total}}$, RMSE):**
   $$R^2 = \frac{SQ_{\text{Reg}}^{(d)}}{SQ_{\text{Trat}}}, \qquad R^2_{\text{total}} = \frac{SQ_{\text{Reg}}^{(d)}}{SQ_{\text{Total}}}, \qquad R^2_{\text{aj}} = 1 - \frac{(1 - R^2_{\text{total}})(N - 1)}{N - d - 1}, \qquad \text{RMSE} = \sqrt{\frac{\sum_{i=1}^{N} (y_i - \hat{y}_i)^2}{N}}$$
   O critério agronômico de seleção escolhe o maior grau $d \in \{1, 2, 3\}$ significativo ($p_d < \alpha$) com melhor aderência (priorizando modelos com $p_{\text{Desvio}} \ge \alpha$); caso nenhum grau seja significativo, adota-se o modelo nulo (média geral $\hat{y} = \bar{y}$).

4. **Ponto de Máximo ou Mínimo — Dose Ótima ($x^*$):**
   - **Modelo Quadrático ($d = 2$, $b_2 \ne 0$):**
     $$x^* = -\frac{b_1}{2 b_2}, \qquad \hat{y}^* = b_0 + b_1 x^* + b_2 (x^*)^2$$
     Classificado como **Máximo** se $b_2 < 0$ (concavidade para baixo) e **Mínimo** se $b_2 > 0$ (concavidade para cima).
   - **Modelo Cúbico ($d = 3$, $b_3 \ne 0$):** raízes reais da derivada primeira $3 b_3 x^2 + 2 b_2 x + b_1 = 0$ com classificação pela derivada segunda $6 b_3 x^* + 2 b_2$, selecionando o extremo real dentro da faixa $[x_{\min}, x_{\max}]$ quando existente.
   - **Verificação de Extrapolação (`in_range`):** o plugin testa $x_{\min} \le x^* \le x_{\max}$; se $x^*$ cair fora da faixa experimental avaliada, emite o alerta **`EXTRAPOLATED_OPTIMUM`** recomendando evitar extrapolação.

---

## 6. Talhões Comerciais, Machine Learning Espacial e Séries Temporais (`3A` / `3B`)

### 6.1 Análise de Talhões Comerciais Sem ANOVA (`3A` / `03C`)
- **Subamostragem Espacial Intra-Talhão:** quando cada talhão é representado por 1 único polígono (`N = 1`), o raster interno é particionado em uma grade regular de sub-blocos espaciais válidos, viabilizando boxplots, estimativa de variabilidade espacial e inferência comparativa (sinalizada com alerta transparente de pseudorreplicação espacial / autocorrelação).
- **Comparação Entre Talhões e Tamanhos de Efeito:**
  - $k = 2$: escolha guiada por Shapiro-Wilk entre **Teste *t* de Welch** (com **Hedges' $g$**) e **Mann-Whitney U** (com **$\delta$ de Cliff**).
  - $k \ge 3$: **Kruskal-Wallis** global (com tamanho de efeito $\varepsilon^2 = \frac{H - k + 1}{N - k}$) seguido de comparações par-a-par com ajuste sequencial de **Holm-Bonferroni (1979)** e letras via Piepho (2004).
  - **Transição / Associação de Zonas B/M/A:** Teste Qui-Quadrado ($\chi^2$) com coeficiente de associação **$V$ de Cramér**.

### 6.2 Machine Learning Espacial Nativo (`core/ml_ops.py`, NumPy + SciPy puro)

1. **Zonas de Manejo via K-Means++ e Seleção Automática por *Silhouette*:**
   Sobre os atributos padronizados (escore-$z$) dos pixels/células válidos da ROI, executa-se a inicialização probabilística **K-Means++** (Arthur & Vassilvitskii, 2007), onde cada novo centroide é sorteado com probabilidade proporcional a $D(x)^2$, seguida de iterações de Lloyd até convergência. O número ótimo de zonas $k \in \{2, 3, 4, 5\}$ é escolhido automaticamente maximizando o coeficiente médio de **Silhouette** (Rousseeuw, 1987):
   $$s(i) = \frac{b(i) - a(i)}{\max\left(a(i),\ b(i)\right)}, \qquad \bar{s}_k = \frac{1}{n}\sum_{i=1}^{n} s(i)$$
   onde $a(i)$ é a distância média intra-cluster e $b(i)$ é a menor distância média ao cluster vizinho mais próximo. Complementarmente, registram-se a variância explicada ($R^2_{\text{cluster}}$) e o índice de **Calinski-Harabasz** (1974). Quando múltiplas camadas/métricas estão disponíveis, executa-se **PCA via Decomposição em Valores Singulares (`SVD`)** da matriz padronizada $\mathbf{Z} = \mathbf{U}\boldsymbol{\Sigma}\mathbf{V}^T$.

2. **Autocorrelação Espacial Global (Moran's $I$) e Hotspots Locais (Getis-Ord $G_i^*$):**
   Sobre a matriz de pesos espaciais de contiguidade Queen/distância padronizada por linha ($w_{ij}$), calcula-se o **Índice de Moran Global** (Moran, 1950):
   $$I = \frac{n}{S_0} \cdot \frac{\sum_{i=1}^{n}\sum_{j=1}^{n} w_{ij}(x_i - \bar{x})(x_j - \bar{x})}{\sum_{i=1}^{n} (x_i - \bar{x})^2}, \qquad S_0 = \sum_{i=1}^{n}\sum_{j=1}^{n} w_{ij}$$
   com significância testada sob aleatorização ($z_I$, $p$-valor bilateral), e a estatística local **Getis-Ord $G_i^*$** (Getis & Ord, 1992; Ord & Getis, 1995):
   $$G_i^* = \frac{\sum_{j=1}^{n} w_{ij} x_j - \bar{x}\sum_{j=1}^{n} w_{ij}}{s \sqrt{\dfrac{n\sum_{j=1}^{n} w_{ij}^2 - \left(\sum_{j=1}^{n} w_{ij}\right)^2}{n - 1}}}$$
   classificando manchas em **Coldspot 99%** ($z \le -2{,}58$), **Coldspot 95%** ($-2{,}58 < z \le -1{,}96$), **Neutro**, **Hotspot 95%** ($1{,}96 \le z < 2{,}58$) e **Hotspot 99%** ($z \ge 2{,}58$), complementado pelos quadrantes **LISA** (*High-High*, *Low-Low*, *High-Low*, *Low-High*; Anselin, 1995).

### 6.3 Séries Temporais Multi-Datas, AACVV e Persistência Espaço-Temporal (`3B` / `03D`)
- **Testes longitudinais:** pareamento por unidade (`Plot_ID`) ou por malha espacial pareada fixa intra-talhão entre $m \ge 2$ datas $t_1 < t_2 < \dots < t_m$: Teste *t* pareado / Wilcoxon pareado ($m = 2$) ou **Friedman** + Wilcoxon/Holm ($m \ge 3$), correlação de estabilidade espacial ($r$), mapa de diferença $\Delta = y_{t_m} - y_{t_1}$ e **AACVV** (adaptada da AUDPC, Shaner & Finney, 1977):
  $$\text{AACVV} = \sum_{j=1}^{m-1} \frac{y_{t_j} + y_{t_{j+1}}}{2}\,(t_{j+1} - t_j)$$
- **Classificação de Persistência Espaço-Temporal (`v0.42.0+`):** para cada pixel $p$ válido ao longo da série $\{y_p(t_1), \dots, y_p(t_m)\}$, padroniza-se cada data em escore-$z$ intradata $z_p(t_j) = (y_p(t_j) - \mu_j)/\sigma_j$ e calcula-se a média temporal $\bar{z}_p$, o desvio temporal $\sigma_{z,p}$ e a tendência linear (inclinação $\beta_p$ sobre o tempo normalizado). A classificação agrupa a área em **6 classes agronômicas operacionais**:
  1. **Baixo Persistente / Mancha Crônica** ($\bar{z}_p < -0{,}5$ e baixa oscilação / recorrência no estrato inferior);
  2. **Queda / Degradação Progressiva** ($\beta_p < -\tau_{\beta}$, perda consistente de vigor);
  3. **Alta Instabilidade Temporal** ($\sigma_{z,p} > \tau_{\sigma}$, forte alternância entre datas);
  4. **Ganho Progressivo** ($\beta_p > +\tau_{\beta}$, recuperação consistente);
  5. **Alto Persistente** ($\bar{z}_p > +0{,}5$ e recorrência estável no estrato superior);
  6. **Estável / Intermediário** (demais pixels dentro da faixa esperada).
  Em séries com $m \ge 3$ datas, aplica-se adicionalmente **K-Means++ sobre os perfis temporais padronizados** para identificar grupos de trajetórias fenológicas predominantes.

---

## 7. Referências Bibliográficas Principais

- Anselin, L. (1995). Local Indicators of Spatial Association — LISA. *Geographical Analysis*, 27(2), 93–115.
- Arthur, D., & Vassilvitskii, S. (2007). k-means++: The advantages of careful seeding. *Proc. 18th Annual ACM-SIAM Symposium on Discrete Algorithms (SODA)*, 1027–1035.
- Barnes, E. M., et al. (2000). Coincident detection of crop water stress, nitrogen status and canopy density using ground-based multispectral data. *Proc. 5th International Conference on Precision Agriculture*.
- Calinski, T., & Harabasz, J. (1974). A dendrite method for cluster analysis. *Communications in Statistics*, 3(1), 1–27.
- Cliff, N. (1993). Dominance statistics: Ordinal analyses to answer ordinal questions. *Psychological Bulletin*, 114(3), 494–509.
- Draper, N. R., & Smith, H. (1998). *Applied Regression Analysis* (3rd ed.). John Wiley & Sons.
- Ferreira, D. F. (2019). *SISVAR: A computer analysis system to fixed effects split plot type designs* / *Estatística Experimental*. Revista Brasileira de Biometria, 37(4), 529–535.
- Getis, A., & Ord, J. K. (1992). The analysis of spatial association by use of distance statistics. *Geographical Analysis*, 24(3), 189–206.
- Gitelson, A. A., Kaufman, Y. J., & Merzlyak, M. N. (1996). Use of a green channel in remote sensing of global vegetation from EOS-MODIS. *Remote Sensing of Environment*, 58(3), 289–298.
- Gitelson, A. A., et al. (2002). Novel algorithms for remote estimation of vegetation fraction. *Remote Sensing of Environment*, 80(1), 76–87.
- Gitelson, A. A., Gritz, Y., & Merzlyak, M. N. (2003). Relationships between leaf chlorophyll content and spectral reflectance and algorithms for non-destructive chlorophyll assessment in higher plant leaves. *Journal of Plant Physiology*, 160(3), 271–282.
- Holm, S. (1979). A simple sequentially rejective multiple test procedure. *Scandinavian Journal of Statistics*, 6(2), 65–70.
- Huete, A. R. (1988). A soil-adjusted vegetation index (SAVI). *Remote Sensing of Environment*, 25(3), 295–309.
- Idso, S. B., et al. (1981). Normalizing the stress-degree-day parameter for environmental variability. *Agricultural Meteorology*, 24, 45–55.
- Jackson, R. D., et al. (1981). Canopy temperature as a crop water stress indicator. *Water Resources Research*, 17(4), 1133–1138.
- Louhaichi, M., Borman, M. M., & Johnson, D. E. (2001). Spatially located platform and aerial photography for documentation of grazing impacts on wheat. *Geocarto International*, 16(1), 65–70.
- Meyer, G. E., & Neto, J. C. (2008). Verification of color vegetation indices for automated crop imaging applications. *Computers and Electronics in Agriculture*, 63(2), 282–293.
- Moran, P. A. P. (1950). Notes on continuous stochastic phenomena. *Biometrika*, 37(1/2), 17–23.
- Ord, J. K., & Getis, A. (1995). Local spatial autocorrelation statistics: Distributional issues and an application. *Geographical Analysis*, 27(4), 286–306.
- Otsu, N. (1979). A threshold selection method from gray-level histograms. *IEEE Transactions on Systems, Man, and Cybernetics*, 9(1), 62–66.
- Piepho, H.-P. (2004). An algorithm for a letter-based representation of all-pairwise comparisons. *Journal of Computational and Graphical Statistics*, 13(2), 456–466.
- Qi, J., et al. (1994). A modified soil adjusted vegetation index. *Remote Sensing of Environment*, 48(2), 119–126.
- Rondeaux, G., Steven, M., & Baret, F. (1996). Optimization of soil-adjusted vegetation indices. *Remote Sensing of Environment*, 55(2), 95–107.
- Rouse, J. W., et al. (1974). Monitoring vegetation systems in the Great Plains with ERTS. *NASA SP-351*, 309–317.
- Rousseeuw, P. J. (1987). Silhouettes: A graphical aid to the interpretation and validation of cluster analysis. *Journal of Computational and Applied Mathematics*, 20, 53–65.
- Satterthwaite, F. E. (1946). An approximate distribution of estimates of variance components. *Biometrics Bulletin*, 2(6), 110–114.
- Shaner, G., & Finney, R. E. (1977). The effect of nitrogen fertilization on the expression of slow-mildewing resistance in Knox wheat. *Phytopathology*, 67(8), 1051–1056.
- Woebbecke, D. M., et al. (1995). Color indices for weed identification under various soil, residue, and lighting conditions. *Transactions of the ASAE*, 38(1), 259–269.
