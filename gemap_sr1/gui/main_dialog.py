# -*- coding: utf-8 -*-
"""Painel Principal Encaixável (DockWidget) e Manual Operacional — GEMAP SR1 v0.50.0."""
import datetime
import os
import processing
from qgis.PyQt.QtCore import Qt, QTimer
from qgis.PyQt.QtWidgets import (
    QDockWidget, QWidget, QVBoxLayout, QHBoxLayout, QLabel,
    QPushButton, QFrame, QComboBox, QGroupBox, QScrollArea,
    QCheckBox, QDialog, QTextBrowser, QApplication, QDoubleSpinBox,
    QLineEdit, QTabWidget, QStackedWidget, QFileDialog, QMessageBox
)
from qgis.PyQt.QtGui import QPixmap
from qgis.core import QgsApplication
from qgis.gui import QgsMapLayerComboBox
from .map_tools import FourPointCaptureTool
from .plot_layout_editor_dialog import PlotLayoutEditorDialog
from .stats_execution_dialog import GemapStatsExecutionDialog
from .threshold_dialog import ClassThresholdDialog
from .execution_dialog import GemapContextualExecutionDialog
from .styles import is_dark_theme, step_box_stylesheet, action_btn_stylesheet
from ..core.band_stacker import discover_bands_in_source
from ..core.input_inspector import format_inspection_html, inspect_inputs
from ..core.workflow_specs import resolve_allowed_dock_options
from ..core.qt_compat import (
    ALIGN_CENTER,
    DOCK_AREA_LEFT,
    DOCK_AREA_RIGHT,
    FRAME_NO_FRAME,
    FRAME_STYLED_PANEL,
    LAYER_FILTER_POLYGON,
    LAYER_FILTER_RASTER,
    exec_dialog,
    load_project_setting,
    save_project_setting,
)
from ..core.raster_ops import (
    ALL_INDICES_LIST,
    format_date_ddmmaaaa,
    infer_metric_name_from_layer,
    resolve_agronomic_profile_defaults,
)
from ..core.version import PLUGIN_TITLE, PLUGIN_VERSION, ZENODO_DOI


SENSOR_OPTIONS = [
    ("RGB WebODM (Padrão: ExGR + Otsu)", 0),
    ("RGN WebODM / Multiespectral (Inclui OSAVI)", 1),
    ("Sentinel-2 (Escala BOA 10000 • Inclui OSAVI)", 2),
    ("Agisoft Metashape (8 Bandas)", 3),
    ("Customizado (5 Bandas)", 4),
]

PROFILE_OPTIONS = [
    ("0 - Modo Personalizado (Índices Espectrais)", 0),
    ("1 - Soja / Feijão: Estádios Iniciais (V2–V5)", 1),
    ("2 - Soja / Feijão: Dossel Fechado (R1–R5)", 2),
    ("3 - Milho / Sorgo: Vigor e Nitrogênio (V4–VT)", 3),
    ("4 - Trigo / Aveia / Cevada / Cana-de-Açúcar", 4),
    ("6 - Mandioca: Brotação, Falhas e Dossel", 6),
    ("7 - Plantas Daninhas (Identificação e Contagem Isolada)", 7),
    ("8 - Termal DJI / Estresse Hídrico (CWSI)", 8),
]


class UserManualDialog(QDialog):
    """Janela de instruções organizada em abas correspondentes a cada seção do menu principal."""

    def __init__(self, initial_tab=0, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"{PLUGIN_TITLE} — Instruções e Guia das Ferramentas")
        self.resize(840, 670)
        lay = QVBoxLayout(self)

        hdr = QFrame()
        hdr.setStyleSheet(
            "QFrame { background-color: #373A68; border-bottom: 3px solid #B0284B; "
            "border-radius: 6px; padding: 8px; }"
        )
        hlay = QVBoxLayout(hdr)
        hlay.setSpacing(2)
        lbl_t = QLabel(f"Manual Operacional — {PLUGIN_TITLE}")
        lbl_t.setStyleSheet("color: #FFFFFF; font-weight: bold; font-size: 11.5pt; border: none;")
        lbl_s = QLabel(
            f"Guia detalhado por etapa do painel principal • GEMAP / CCA / Unioeste (QGIS 3.34 LTR & 4.x • DOI: {ZENODO_DOI})"
        )
        lbl_s.setStyleSheet("color: #DCE1F9; font-size: 8.8pt; border: none;")
        hlay.addWidget(lbl_t)
        hlay.addWidget(lbl_s)
        lay.addWidget(hdr)

        self.tabs = QTabWidget()

        tab_overview = QTextBrowser()
        tab_overview.setOpenExternalLinks(True)
        tab_overview.setHtml(
            f"""
            <h2 style="color:#373A68;">Visão Geral do Fluxo de Trabalho</h2>
            <p>O <b>{PLUGIN_TITLE}</b> integra em 3 etapas sequenciais a delimitação e edição de parcelas experimentais
            ou talhões comerciais (<b>1A–1D</b>), a validação pré-voo de qualidade (SRC, GSD, radiometria e nuvens),
            o <b>Assistente de Execução Contextual</b> com processamento assíncrono em GeoTIFF tiled/BigTIFF e a análise
            estatística experimental (<b>DIC, DBC, DQL, Fatorial Duplo e Parcelas Subdivididas</b>), de talhões comerciais
            e de séries temporais, entregando como produto único <b>JSON canônico + PDF Cartográfico Multipáginas (300 DPI)</b>
            via Compositor de Impressão do QGIS (com exportações <code>.xlsx</code> e <code>.R</code> opcionais).</p>
            <table border="1" cellspacing="0" cellpadding="6" style="border-collapse:collapse; width:100%; border-color:#D0D4E4;">
              <tr style="background-color:#373A68; color:#FFFFFF;">
                <th style="width:24%;">Etapa do Menu</th>
                <th style="width:38%;">O que o usuário configura</th>
                <th style="width:38%;">Principais saídas geradas</th>
              </tr>
              <tr>
                <td><b>1. Camadas, Talhões / Parcelas e Croqui (1A–1D)</b></td>
                <td>Fonte de entrada (Ortofoto Multibanda, Bandas Separadas/Sentinel-2 <code>.SAFE/.zip</code> ou Índice Pronto), áreas/malhas (1A/1B/1C — <b>Modo Talhões como padrão</b>), <b>Editor 1D de Talhões/Croqui</b> com suporte a <b>Tratamentos Qualitativos ou Quantitativos (Doses + Unidade livre)</b>, data <code>DD/MM/AAAA</code>, bordadura métrica e diagnóstico pré-voo.</td>
                <td>Camada vetorial de talhões comerciais ou parcelas experimentais (com <code>Area_ha</code>, <code>Trat_Tipo</code>, <code>Dose_Val</code>, <code>Dose_Unid</code> e <code>FatorA_*/FatorB_*</code>), tabela editável e diagnóstico imediato de SRC, densidade de pixels, radiometria e nuvens (<code>SCL</code>).</td>
              </tr>
              <tr style="background-color:#F8FAFC;">
                <td><b>2. Sensor, Perfil e Classificação</b></td>
                <td>Sensor, perfil agronômico (cultura/estádio, daninhas, termal ou índice pronto <code>02D</code>) e limiares no histograma (<code>k·DP</code> ou corte assimétrico).</td>
                <td>Subpastas <code>Rasters/</code> (GeoTIFF tiled + <code>.qml</code>), <code>Vetores/GEMAP_DDMMAA.gpkg</code> (multi-tabela único) e <code>Relatorios/*.json</code> (planilha <code>.xlsx</code> opcional).</td>
              </tr>
              <tr>
                <td><b>3. Análise de Talhões, Séries e Experimentos</b></td>
                <td><b>3A</b> (Talhões Dentro/Entre com subamostragem intra-talhão, tamanho de efeito, Zonas ML K-Means++ e Manchas Gi*), <b>3B</b> (Séries Temporais + mapa <code>Δ Índice</code> + Manchas Persistentes Espaço-Temporais) ou <b>3C</b> (Parcelas Experimentais: DIC, DBC, DQL, Fatorial Duplo e Split-Plot com <b>Tukey-Kramer para qualitativos</b> e <b>Regressão Polinomial 1º–3º grau + Dose Ótima para quantitativos</b>).</td>
                <td><b>JSON canônico</b> + <b>PDF Cartográfico Multipáginas 300 DPI</b> (prancha cartográfica com Fonte do Raster e Qualidade QA + tabelas/curvas de regressão 300 DPI, editável no Compositor do QGIS); <code>.xlsx</code> e <code>.R</code> (<code>ExpDes.pt</code>) opcionais.</td>
              </tr>
            </table>
            """
        )
        self.tabs.addTab(tab_overview, "Visão Geral")

        tab_step1 = QTextBrowser()
        tab_step1.setOpenExternalLinks(True)
        tab_step1.setHtml(
            """
            <h2 style="color:#373A68;">Etapa 1 — Fontes de Entrada, Parcelas e Diagnóstico Pré-Voo</h2>
            <ul>
              <li><b>3 Fontes de Entrada:</b>
                <br>• <i>Ortofoto / Raster Multibanda:</i> ortomosaico RGB, multiespectral ou termal já carregado no QGIS.
                <br>• <i>Bandas Separadas / Sentinel-2:</i> pasta <code>.SAFE</code>, arquivo <code>.zip</code> do Copernicus Browser ou pasta com bandas <code>B02/B03/B04/B05/B08/SCL</code> ou drones (Mavic 3M / MicaSense), montadas instantaneamente em Raster Virtual (<code>VRT</code>) sem duplicar arquivos em disco e com compensação automática de offset <code>BOA -1000</code> e máscara de nuvens <code>SCL</code>.
                <br>• <i>Índice / Raster Já Processado (02D):</i> importe 1 ou mais rasters analíticos prontos (<code>NDVI</code>, <code>NDRE</code>, <code>CHM</code> etc.) para classificação em zonas e extração direta para a Etapa 3.</li>
              <li><b>Diagnóstico Pré-Voo:</b> verifica em milissegundos georreferenciamento/SRC, interseção <code>Raster ∩ Parcelas</code>, GSD (pixels/parcela após bordadura), bloqueia renders visuais RGB 8-bit usados por engano como índice pronto ou termal, e alerta saturação e cobertura de nuvens (<code>SCL</code>).</li>
              <li><b>Agrupamento Automático (Opção B):</b> organiza os arquivos em <code>Rasters/</code>, <code>Vetores/GEMAP_DDMMAA.gpkg</code> e <code>Relatorios/</code>, inserindo um novo grupo exclusivo no topo da Árvore de Camadas sem conflito com camadas anteriores.</li>
              <li><b>Tratamentos Qualitativos e Quantitativos (Doses + Unidades em 1A–1D):</b> ao criar ou editar parcelas experimentais, escolha entre tratamentos qualitativos (<code>T1, T2...</code>) ou quantitativos informando as doses (ex.: <code>0; 50; 100; 150; 200</code>) e a unidade (<code>kg/ha</code>, <code>L/ha</code>, <code>t/ha</code>, <code>g/L</code>, <code>DAS</code> ou texto livre). No <b>Editor 1D</b>, Fator A e Fator B podem ser configurados independentemente como qualitativos ou quantitativos, gravando <code>Trat_Tipo</code>, <code>Dose_Val</code>, <code>Dose_Unid</code> (e <code>FatorA_*</code>/<code>FatorB_*</code>) na tabela de atributos.</li>
              <li><b>Recuo de bordadura (m):</b> aplicado automaticamente em projeção métrica UTM mesmo quando o raster estiver em coordenadas geográficas (graus).</li>
            </ul>
            """
        )
        self.tabs.addTab(tab_step1, "1. Camadas e Parcelas")

        tab_step2 = QTextBrowser()
        tab_step2.setOpenExternalLinks(True)
        tab_step2.setHtml(
            """
            <h2 style="color:#157006;">Etapa 2 — Sensor, Perfil e Classificação</h2>
            <ul>
              <li><b>Normalização Radiométrica Consistente:</b> fator único por sensor entre bandas, incluindo detecção e compensação automática de <code>BOA_ADD_OFFSET = -1000</code> (Sentinel-2 PB 04.00+) com proteção de pixels válidos próximos de zero.</li>
              <li><b>Perfis Agronômicos Ativos (1 a 6):</b> pré-selecionam automaticamente os índices recomendados para cada cultura e estádio (ex.: <code>EXGR + GLI</code> ou <code>OSAVI + GNDVI</code> em Soja inicial V2–V5; <code>NDRE + CIRE + GNDVI + OSAVI</code> em Milho V4–VT; <code>OSAVI + SAVI + NDVI</code> ou <code>EXGR + GLI + EXG</code> com Sieve fino para Mandioca).</li>
              <li><b>Índices Já Processados (02D):</b> classifica qualquer raster analítico contínuo (banda única) em 3 zonas e grava no padrão exato da Etapa 3.</li>
              <li><b>Plantas Daninhas (7):</b> gera <code>Focos_Daninhas_DDMMAA</code> e resume <code>Dan_Cont</code>, <code>Dan_Area_m2</code> e <code>Dan_Pct</code> em <code>Daninhas_DDMMAA</code> dentro do GeoPackage consolidado.</li>
              <li><b>Termal DJI / CWSI (8):</b> auto-detecta unidade térmica (Centikelvin vs °C), converte para Celsius (<code>TempC_DDMMAA</code>) e calcula <code>CWSI_DDMMAA</code> com rampa térmica invertida.</li>
              <li><b>Definir Limiares (Histograma):</b> suporta ortofotos multibanda, pastas/ZIP de bandas separadas (via VRT decimado) e rasters de índices prontos.</li>
            </ul>
            """
        )
        self.tabs.addTab(tab_step2, "2. Sensor e Índices")

        tab_step3 = QTextBrowser()
        tab_step3.setOpenExternalLinks(True)
        tab_step3.setHtml(
            """
            <h2 style="color:#00695C;">Etapa 3 — Análise de Talhões, Séries Temporais e Estatística Experimental</h2>
            <ul>
              <li><b>3A. Análise de Talhões (Padrão — Sem ANOVA):</b> avaliação individual dentro de cada talhão (média, mediana, percentis P10–P90, IQR, IUD%, zonas, gradiente X/Y e Moran's I) ou comparação aprofundada entre talhões com <b>subamostragem espacial intra-talhão</b> (habilitando Kruskal-Wallis/Mann-Whitney/Welch, boxplots reais, tamanho de efeito Cliff's δ / ε², composição de zonas χ² e quadrante Vigor × Uniformidade mesmo com 1 polígono por talhão), além de <b>Zonas de Manejo por ML (K-Means++ com escolha automática de k via Silhouette)</b> e <b>Detecção de Manchas Espaciais (Getis-Ord Gi*)</b>.</li>
              <li><b>3B. Séries Temporais (Multi-Datas — Talhões e Experimentos):</b> seleção direta por <b>Índice</b> e pelas <b>camadas geradas pelo complemento</b> no QGIS (com datas editáveis em <code>DD/MM/AAAA</code> e pareamento automático de rasters). Abre em <b>Modo Talhões por padrão</b>, aplicando <b>malha espacial pareada intra-talhão</b> (Teste <i>t</i> pareado, Wilcoxon, Friedman + Holm e correlação espacial <i>r</i> mesmo para 1 único talhão, com fallback Qui-Quadrado de transição de zonas), <b>gráfico duplo 300 DPI</b>, <b>mapa raster de Diferença Temporal (Δ Índice)</b> e <b>mapeamento de Manchas Persistentes e Padrões Espaço-Temporais</b> (Mancha Crônica, Degradação, Instabilidade, Recuperação e Alto Persistente em GeoTIFF + Polígonos, com agrupamento de trajetórias em 3+ datas). Mantém opcionalmente o <b>Modo Experimental Multi-Datas</b> (curvas por tratamento + ANOVA da AACVV).</li>
              <li><b>3C. Parcelas Experimentais (Qualitativo + Regressão Polinomial):</b> ANOVA nativa em Python para <b>DIC</b>, <b>DBC</b> (balanceado e MQO Tipo II), <b>Quadrado Latino (DQL)</b>, <b>Fatorial Duplo (A × B em DIC/DBC)</b> com desdobramento automático de interação e <b>Parcelas Subdivididas (Split-Plot em DIC/DBC)</b> com Erro A, Erro B e aproximação de Satterthwaite (1946); pressupostos completos (Shapiro-Wilk, Bartlett e Levene), <b>Tukey-Kramer (5% ou 1%)</b> para fatores qualitativos e <b>Regressão Polinomial (1º, 2º e 3º graus)</b> acoplada ao QM Erro da ANOVA para fatores quantitativos (com partição sequencial da SQ, Desvio da Regressão / Lack of Fit, R², R² ajustado, RMSE, estimativa de Dose Ótima <code>x*</code> com alerta de extrapolação, curvas 300 DPI e script <code>.R</code> opcional do <code>ExpDes.pt</code> com <code>quali=FALSE</code>).</li>
              <li><b>Produto Único de Relatório:</b> toda execução gera o manifesto <code>.json</code> (Schema 1.0 auditável) e permite exportar <b>PDF Cartográfico Multipáginas (300 DPI)</b> via <code>QgsPrintLayout</code> nativo ou abrir diretamente no <b>Compositor de Impressão do QGIS</b>, com formatação numérica pt-BR (vírgula decimal) exclusiva nos relatórios PDF/gráficos, guia de leitura dos rótulos na prancha e alertas visuais automáticos de pressupostos estatísticos (<code>⚠ Atenção</code>). Arquivos técnicos (<code>.json</code>, <code>.gpkg</code>, e os opcionais <code>.csv</code>, <code>.xlsx</code> e <code>.R</code>) mantêm ponto decimal para total interoperabilidade.</li>
            </ul>
            """
        )
        self.tabs.addTab(tab_step3, "3. Estatística e Relatórios")

        if 0 <= initial_tab < self.tabs.count():
            self.tabs.setCurrentIndex(initial_tab)

        lay.addWidget(self.tabs, 1)

        btn_row = QHBoxLayout()
        btn_close = QPushButton("Fechar Instruções")
        btn_close.clicked.connect(self.close)
        btn_row.addStretch()
        btn_row.addWidget(btn_close)
        lay.addLayout(btn_row)


class GemapSR1DockWidget(QDockWidget):
    """Painel lateral encaixável (DockWidget) com fluxo sequencial."""

    def __init__(self, iface, parent=None):
        super().__init__(f"{PLUGIN_TITLE} — Fluxo de Trabalho", parent or iface.mainWindow())
        self.setObjectName("GemapSR1WorkflowDock")
        self.iface = iface
        self.canvas = iface.mapCanvas()
        self.map_tool = None
        self.k_std_value = float(load_project_setting("dock_k_std", default=0.5, scope="gemap_sr1") or 0.5)
        self.manual_bounds = None
        self._last_inspection = None
        self.pdir = os.path.dirname(os.path.dirname(__file__))
        self._dark = is_dark_theme(self)

        if DOCK_AREA_RIGHT is not None and DOCK_AREA_LEFT is not None:
            self.setAllowedAreas(DOCK_AREA_RIGHT | DOCK_AREA_LEFT)
        self.setMinimumWidth(340)
        self._build_ui()
        self._restore_dock_settings()

    def _find_icon_path(self):
        for rel in (
            os.path.join("resources", "icon.png"),
            os.path.join("resources", "agro_m1.png"),
            "icon.png",
        ):
            p = os.path.join(self.pdir, rel)
            if os.path.exists(p):
                return p
        return None

    def _make_section_help_btn(self, tab_idx, tooltip_txt):
        btn = QPushButton("?")
        btn.setFixedSize(22, 22)
        btn.setToolTip(tooltip_txt)
        btn.setStyleSheet(
            "QPushButton { background-color: #E8EAF6; color: #373A68; font-weight: bold; "
            "border: 1px solid #B0BEC5; border-radius: 11px; font-size: 8.5pt; padding: 0px; }"
            "QPushButton:hover { background-color: #373A68; color: #FFFFFF; }"
        )
        btn.clicked.connect(lambda _chk=False, idx=tab_idx: self._open_manual_dialog(idx))
        return btn

    def _build_ui(self):
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        if FRAME_NO_FRAME is not None:
            scroll.setFrameShape(FRAME_NO_FRAME)

        container = QWidget()
        lay = QVBoxLayout(container)
        lay.setSpacing(8)
        lay.setContentsMargins(10, 10, 10, 10)

        hdr = QFrame()
        hdr.setStyleSheet(
            "QFrame { background-color: #373A68; border-bottom: 3px solid #B0284B; "
            "border-radius: 6px; padding: 8px; }"
        )
        hlay = QHBoxLayout(hdr)
        hlay.setSpacing(10)

        ic_path = self._find_icon_path()
        if ic_path:
            lbl_ic = QLabel()
            pix = QPixmap(ic_path).scaled(
                36, 36, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
            )
            lbl_ic.setPixmap(pix)
            lbl_ic.setStyleSheet("background: transparent; border: none;")
            hlay.addWidget(lbl_ic)

        tbox = QVBoxLayout()
        tbox.setSpacing(1)
        lbl_t = QLabel("GEMAP SR1 — Agricultura de Precisão")
        lbl_t.setStyleSheet("color: #FFFFFF; font-weight: bold; font-size: 10.5pt; border: none;")
        lbl_s = QLabel(f"GEMAP / CCA / Unioeste • v{PLUGIN_VERSION}")
        lbl_s.setStyleSheet("color: #DCE1F9; font-size: 8.5pt; border: none;")
        tbox.addWidget(lbl_t)
        tbox.addWidget(lbl_s)
        hlay.addLayout(tbox, 1)

        btn_help = QPushButton("Instruções")
        btn_help.setToolTip("Abrir manual completo organizado por seção do menu principal")
        btn_help.setStyleSheet(
            "QPushButton { background-color: #FFFFFF; color: #373A68; font-weight: bold; "
            "border-radius: 4px; padding: 4px 8px; font-size: 8.5pt; }"
            "QPushButton:hover { background-color: #E8EAF6; }"
        )
        btn_help.clicked.connect(lambda: self._open_manual_dialog(0))
        hlay.addWidget(btn_help)

        lay.addWidget(hdr)

        # ETAPA 1
        grp1 = QGroupBox("1. Camadas, Talhões / Parcelas e Bordadura")
        grp1.setStyleSheet(step_box_stylesheet("#373A68", self._dark))
        g1_lay = QVBoxLayout(grp1)
        g1_lay.setSpacing(6)

        row_g1_hdr = QHBoxLayout()
        row_g1_hdr.addWidget(QLabel("Fonte de Entrada:"))
        row_g1_hdr.addStretch()
        row_g1_hdr.addWidget(
            self._make_section_help_btn(1, "Ajuda da Etapa 1: Fontes de Entrada, Diagnóstico Pré-Voo, Data, Bordadura e Parcelas")
        )
        g1_lay.addLayout(row_g1_hdr)

        self.cmb_input_source = QComboBox()
        self.cmb_input_source.addItem("Ortofoto / Raster Multibanda (Projeto)")
        self.cmb_input_source.addItem("Bandas Separadas / Sentinel-2 (.SAFE, .zip ou pasta)")
        self.cmb_input_source.addItem("Índice / Raster Já Processado (NDVI, CHM...)")
        g1_lay.addWidget(self.cmb_input_source)

        self.stk_source = QStackedWidget()

        # Página 0: Ortofoto / Raster Multibanda
        pg0 = QWidget()
        p0_lay = QVBoxLayout(pg0)
        p0_lay.setContentsMargins(0, 0, 0, 0)
        p0_lay.setSpacing(4)
        self.cmb_raster = QgsMapLayerComboBox()
        self.cmb_raster.setFilters(LAYER_FILTER_RASTER)
        p0_lay.addWidget(self.cmb_raster)
        self.stk_source.addWidget(pg0)

        # Página 1: Bandas Separadas / Sentinel-2 (.SAFE, .zip ou pasta)
        pg1 = QWidget()
        p1_lay = QVBoxLayout(pg1)
        p1_lay.setContentsMargins(0, 0, 0, 0)
        p1_lay.setSpacing(4)
        row_bands = QHBoxLayout()
        row_bands.setSpacing(4)
        self.txt_bands_source = QLineEdit()
        self.txt_bands_source.setPlaceholderText("Pasta .SAFE, pasta de bandas ou .zip Copernicus...")
        btn_pick_dir = QPushButton("Pasta...")
        btn_pick_dir.setFixedWidth(58)
        btn_pick_dir.setToolTip("Selecionar pasta .SAFE ou diretório contendo arquivos de bandas individuais")
        btn_pick_dir.clicked.connect(self._browse_bands_folder)
        btn_pick_zip = QPushButton(".ZIP...")
        btn_pick_zip.setFixedWidth(54)
        btn_pick_zip.setToolTip("Selecionar arquivo .zip do Copernicus Browser ou pacote de bandas")
        btn_pick_zip.clicked.connect(self._browse_bands_zip)
        row_bands.addWidget(self.txt_bands_source, 1)
        row_bands.addWidget(btn_pick_dir)
        row_bands.addWidget(btn_pick_zip)
        p1_lay.addLayout(row_bands)
        self.stk_source.addWidget(pg1)

        # Página 2: Índice / Raster Já Processado
        pg2 = QWidget()
        p2_lay = QVBoxLayout(pg2)
        p2_lay.setContentsMargins(0, 0, 0, 0)
        p2_lay.setSpacing(4)
        self.cmb_ready_raster = QgsMapLayerComboBox()
        self.cmb_ready_raster.setFilters(LAYER_FILTER_RASTER)
        p2_lay.addWidget(self.cmb_ready_raster)
        row_rname = QHBoxLayout()
        row_rname.setSpacing(6)
        row_rname.addWidget(QLabel("Nome curto do índice:"))
        self.txt_ready_name = QLineEdit()
        self.txt_ready_name.setPlaceholderText("NDVI, NDRE, CHM...")
        row_rname.addWidget(self.txt_ready_name, 1)
        p2_lay.addLayout(row_rname)
        self.stk_source.addWidget(pg2)

        g1_lay.addWidget(self.stk_source)

        g1_lay.addWidget(QLabel("Camada de Talhões / Parcelas (opcional):"))
        self.cmb_shape = QgsMapLayerComboBox()
        self.cmb_shape.setFilters(LAYER_FILTER_POLYGON)
        self.cmb_shape.setAllowEmptyLayer(True)
        g1_lay.addWidget(self.cmb_shape)

        row_date = QHBoxLayout()
        row_date.addWidget(QLabel("Data da imagem (DD/MM/AAAA):"))
        self.txt_img_date = QLineEdit()
        today_ddmmyyyy = datetime.date.today().strftime("%d/%m/%Y")
        self.txt_img_date.setInputMask("00/00/0000;_")
        self.txt_img_date.setPlaceholderText(today_ddmmyyyy)
        if ALIGN_CENTER is not None:
            self.txt_img_date.setAlignment(ALIGN_CENTER)
        self.txt_img_date.setFixedWidth(104)
        self.txt_img_date.setToolTip(
            f"Informe a data da imagem no formato DD/MM/AAAA (ex.: {today_ddmmyyyy}). "
            "Nos arquivos de saída ela será gravada como DDMMAA e exibida como DD/MM/AAAA nos relatórios. Se vazia, usa a data atual."
        )
        row_date.addStretch()
        row_date.addWidget(self.txt_img_date)
        g1_lay.addLayout(row_date)

        row_buf = QHBoxLayout()
        self.chk_edge_buffer = QCheckBox("Recuo de bordadura (m):")
        self.chk_edge_buffer.setChecked(False)
        self.chk_edge_buffer.setToolTip(
            "Aplica recuo interno métrico (UTM) nas parcelas para excluir bordas na extração dos dados"
        )
        self.spn_edge_buffer = QDoubleSpinBox()
        self.spn_edge_buffer.setRange(0.0, 10.0)
        self.spn_edge_buffer.setSingleStep(0.05)
        self.spn_edge_buffer.setDecimals(2)
        self.spn_edge_buffer.setValue(0.20)
        self.spn_edge_buffer.setEnabled(False)
        self.chk_edge_buffer.toggled.connect(self.spn_edge_buffer.setEnabled)
        row_buf.addWidget(self.chk_edge_buffer)
        row_buf.addStretch()
        row_buf.addWidget(self.spn_edge_buffer)
        g1_lay.addLayout(row_buf)

        row_grid = QHBoxLayout()
        btn_1a = QPushButton("1A: 4 Cantos")
        btn_1a.setToolTip("Clicar nos 4 vértices da área experimental no mapa")
        btn_1a.clicked.connect(self.start_4pt_capture)

        btn_1b = QPushButton("1B: Dimensões")
        btn_1b.setToolTip("Gerar malha por largura, comprimento e ângulo")
        btn_1b.clicked.connect(lambda: self.open_alg("gemap_sr1:fieldshape_dims"))

        btn_1c = QPushButton("1C: Polígono")
        btn_1c.setToolTip("Importar talhões comerciais (padrão) ou subdividir camada poligonal em grade")
        btn_1c.clicked.connect(lambda: self.open_alg("gemap_sr1:fieldshape_poly"))

        row_grid.addWidget(btn_1a)
        row_grid.addWidget(btn_1b)
        row_grid.addWidget(btn_1c)
        g1_lay.addLayout(row_grid)

        btn_1d = QPushButton("1D: Talhões / Croqui (Renomear e Editar Tabela)")
        btn_1d.setToolTip(
            "Abrir Editor Interativo 1D para cadastrar Talhões Comerciais (padrão), renomear tratamentos, "
            "definir Doses Quantitativas + Unidade (unifatorial ou Fator A/B), sortear DQL/DBC/Split-Plot e colar croqui do Excel"
        )
        btn_1d.setStyleSheet(action_btn_stylesheet("#373A68"))
        btn_1d.clicked.connect(self._open_plot_layout_editor)
        g1_lay.addWidget(btn_1d)

        # Barra compacta de Diagnóstico Pré-Voo
        self.frm_diag = QFrame()
        if FRAME_STYLED_PANEL is not None:
            self.frm_diag.setFrameShape(FRAME_STYLED_PANEL)
        d_lay = QHBoxLayout(self.frm_diag)
        d_lay.setContentsMargins(6, 4, 6, 4)
        d_lay.setSpacing(6)
        self.lbl_diag_summary = QLabel("Selecione um raster ou pasta de bandas para diagnóstico.")
        self.lbl_diag_summary.setWordWrap(True)
        self.lbl_diag_summary.setStyleSheet("font-size: 8.2pt; border: none; background: transparent;")
        btn_diag_det = QPushButton("Detalhes")
        btn_diag_det.setFixedWidth(64)
        btn_diag_det.setToolTip("Abrir relatório detalhado do Inspetor Pré-Voo (SRC, GSD, radiometria e nuvens)")
        btn_diag_det.clicked.connect(self._open_inspection_details_dialog)
        d_lay.addWidget(self.lbl_diag_summary, 1)
        d_lay.addWidget(btn_diag_det)
        g1_lay.addWidget(self.frm_diag)

        self.chk_group_outputs = QCheckBox("Agrupar saídas no topo do projeto (subpastas + GPKG único)")
        self.chk_group_outputs.setChecked(True)
        self.chk_group_outputs.setToolTip(
            "Organiza resultados em Rasters/, Vetores/GEMAP_DDMMAA.gpkg e Relatorios/, "
            "carregando as camadas em um grupo exclusivo no topo da Árvore de Camadas sem conflitos."
        )
        g1_lay.addWidget(self.chk_group_outputs)
        lay.addWidget(grp1)

        # ETAPA 2
        grp2 = QGroupBox("2. Sensor, Perfil e Classificação")
        grp2.setStyleSheet(step_box_stylesheet("#157006", self._dark))
        g2_lay = QVBoxLayout(grp2)
        g2_lay.setSpacing(6)

        row_g2_hdr = QHBoxLayout()
        row_g2_hdr.addWidget(QLabel("Sensor:"))
        row_g2_hdr.addStretch()
        row_g2_hdr.addWidget(
            self._make_section_help_btn(2, "Ajuda da Etapa 2: Sensores, Perfis Agronômicos, Daninhas, Termal e Limiares")
        )
        g2_lay.addLayout(row_g2_hdr)

        self.cmb_sensor = QComboBox()
        for lbl, _ in SENSOR_OPTIONS:
            self.cmb_sensor.addItem(lbl)
        self.cmb_sensor.currentIndexChanged.connect(self._on_sensor_changed)
        g2_lay.addWidget(self.cmb_sensor)

        g2_lay.addWidget(QLabel("Perfil Agronômico / Modalidade:"))
        self.cmb_profile = QComboBox()
        for lbl, _ in PROFILE_OPTIONS:
            self.cmb_profile.addItem(lbl)
        self.cmb_profile.currentIndexChanged.connect(self._on_profile_changed)
        g2_lay.addWidget(self.cmb_profile)

        row_thr = QHBoxLayout()
        self.lbl_k_status = QLabel(f"Corte DP (k): {self.k_std_value:.2f}")
        btn_thr = QPushButton("Definir Limiares (Histograma)")
        btn_thr.clicked.connect(self._open_threshold_window)
        row_thr.addWidget(self.lbl_k_status)
        row_thr.addStretch()
        row_thr.addWidget(btn_thr)
        g2_lay.addLayout(row_thr)

        self.btn_run_idx = QPushButton("2. Calcular Índices e Extrair Dados (Talhões / Parcelas)")
        self.btn_run_idx.setStyleSheet(action_btn_stylesheet("#157006"))
        self.btn_run_idx.clicked.connect(self._run_step2_primary)
        g2_lay.addWidget(self.btn_run_idx)

        lay.addWidget(grp2)

        # ETAPA 3 (Modo Talhões como padrão em primeiro plano, mantendo Modo Experimental)
        grp3 = QGroupBox("3. Análise de Talhões, Séries e Experimentos")
        grp3.setStyleSheet(step_box_stylesheet("#2E4053", self._dark))
        g3_lay = QVBoxLayout(grp3)
        g3_lay.setSpacing(6)

        row_g3_hdr = QHBoxLayout()
        lbl_st = QLabel(
            "Talhões (subamostragem intra-talhão + Zonas ML/Gi*), Séries Temporais (Δ mapa + Manchas Persistentes + AACVV) e Experimentos (DIC/DBC/DQL/Fatorial/Split-Plot) • "
            "Produto: JSON + PDF Cartográfico 300 DPI (.xlsx e .R opcionais)."
        )
        lbl_st.setWordWrap(True)
        lbl_st.setStyleSheet("font-size: 8.8pt;")
        row_g3_hdr.addWidget(lbl_st, 1)
        row_g3_hdr.addWidget(
            self._make_section_help_btn(3, "Ajuda da Etapa 3: Talhões, ML/Manchas, Séries Temporais, Delineamentos, JSON e PDF Cartográfico")
        )
        g3_lay.addLayout(row_g3_hdr)

        self.btn_field_stats = QPushButton("3A. Análise de Talhões (Padrão — Sem ANOVA)")
        self.btn_field_stats.setToolTip(
            "Avaliação dentro/entre talhões sem ANOVA (subamostragem intra-talhão, tamanho de efeito Cliff's δ / ε², "
            "quadrante Vigor×IUD%, Zonas ML K-Means++ e Manchas Espaciais Getis-Ord Gi*)"
        )
        self.btn_field_stats.setStyleSheet(action_btn_stylesheet("#2E4053"))
        self.btn_field_stats.clicked.connect(self._run_field_plot_stats_pipeline)
        g3_lay.addWidget(self.btn_field_stats)

        self.btn_ts_stats = QPushButton("3B. Séries Temporais (Multi-Datas — Talhões / Experimentos)")
        self.btn_ts_stats.setToolTip(
            "Comparação temporal por Índice e Camadas em 2+ datas (malha intra-talhão, gráfico de linhas + zonas, "
            "mapa Δ Índice, Manchas Persistentes Espaço-Temporais + Trajetórias e opção experimental)"
        )
        self.btn_ts_stats.setStyleSheet(action_btn_stylesheet("#5B2C6F"))
        self.btn_ts_stats.clicked.connect(self._run_time_series_pipeline)
        g3_lay.addWidget(self.btn_ts_stats)

        self.btn_stats = QPushButton("3C. Parcelas Experimentais (DIC / DBC / DQL / Fatorial / Split-Plot)")
        self.btn_stats.setToolTip(
            "ANOVA, pressupostos (Shapiro/Bartlett/Levene), Tukey-Kramer (qualitativos) e Regressão Polinomial 1º–3º grau "
            "com Desvio da Regressão e Dose Ótima (quantitativos) para DIC, DBC, DQL, Fatorial Duplo e Parcelas Subdivididas"
        )
        self.btn_stats.setStyleSheet(action_btn_stylesheet("#00695C"))
        self.btn_stats.clicked.connect(self._run_stats_pipeline)
        g3_lay.addWidget(self.btn_stats)
        lay.addWidget(grp3)

        self.lbl_status = QLabel("Pronto para processar.")
        self.lbl_status.setStyleSheet("color: #2E7D32; font-weight: bold; font-size: 8.8pt; padding: 2px;")
        lay.addWidget(self.lbl_status)
        lay.addStretch()

        scroll.setWidget(container)
        self.setWidget(scroll)

        # Conexões de atualização do Inspetor Pré-Voo e controles dinâmicos
        self.cmb_input_source.currentIndexChanged.connect(self._on_input_source_changed)
        self.cmb_raster.layerChanged.connect(self._on_primary_raster_changed)
        self.cmb_ready_raster.layerChanged.connect(self._on_ready_raster_changed)
        self.txt_bands_source.editingFinished.connect(
            lambda: self._on_bands_source_selected(self.txt_bands_source.text())
        )
        self.cmb_shape.layerChanged.connect(self._refresh_preflight_diagnostic)
        self.chk_edge_buffer.toggled.connect(self._on_dock_setting_changed)
        self.spn_edge_buffer.valueChanged.connect(self._on_dock_setting_changed)
        self.chk_group_outputs.toggled.connect(self._save_dock_settings)
        self.txt_img_date.editingFinished.connect(self._save_dock_settings)

        QTimer.singleShot(150, self._refresh_preflight_diagnostic)

    def _restore_dock_settings(self):
        try:
            saved_src = load_project_setting("dock_input_source", default=None, scope="gemap_sr1")
            if saved_src is not None and 0 <= int(saved_src) < self.cmb_input_source.count():
                self.cmb_input_source.setCurrentIndex(int(saved_src))
            saved_eb = load_project_setting("dock_edge_buffer_on", default=None, scope="gemap_sr1")
            if saved_eb is not None:
                self.chk_edge_buffer.setChecked(bool(saved_eb))
            saved_ed = load_project_setting("dock_edge_buffer_dist", default=None, scope="gemap_sr1")
            if saved_ed is not None:
                self.spn_edge_buffer.setValue(float(saved_ed))
            saved_grp = load_project_setting("dock_group_outputs", default=None, scope="gemap_sr1")
            if saved_grp is not None:
                self.chk_group_outputs.setChecked(bool(saved_grp))
            saved_dt = load_project_setting("dock_img_date", default="", scope="gemap_sr1")
            if saved_dt:
                dt_digits = "".join(c for c in str(saved_dt) if c.isdigit())
                if len(dt_digits) in (6, 8):
                    self.txt_img_date.setText(format_date_ddmmaaaa(str(saved_dt)))
        except Exception:
            pass

    def _save_dock_settings(self, *_args):
        try:
            save_project_setting("dock_input_source", int(self.cmb_input_source.currentIndex()), scope="gemap_sr1")
            save_project_setting("dock_edge_buffer_on", bool(self.chk_edge_buffer.isChecked()), scope="gemap_sr1")
            save_project_setting("dock_edge_buffer_dist", float(self.spn_edge_buffer.value()), scope="gemap_sr1")
            save_project_setting("dock_group_outputs", bool(self.chk_group_outputs.isChecked()), scope="gemap_sr1")
            save_project_setting("dock_k_std", float(self.k_std_value), scope="gemap_sr1")
            save_project_setting("dock_img_date", self.txt_img_date.text().strip(), scope="gemap_sr1")
        except Exception:
            pass

    def _on_dock_setting_changed(self, *_args):
        self._save_dock_settings()
        self._refresh_preflight_diagnostic()

    def _open_plot_layout_editor(self):
        self.cleanup_map_tool()
        sl = self.cmb_shape.currentLayer()
        dlg = PlotLayoutEditorDialog(
            iface=self.iface,
            initial_layer=sl,
            parent=self.iface.mainWindow() if self.iface else self,
        )
        exec_dialog(dlg)
        self._refresh_preflight_diagnostic()

    def _current_input_mode_and_source(self):
        src_idx = self.cmb_input_source.currentIndex()
        if src_idx == 1:
            return "bands_folder", self.txt_bands_source.text().strip()
        if src_idx == 2:
            return "precomputed_index", self.cmb_ready_raster.currentLayer()
        return "multiband", self.cmb_raster.currentLayer()

    def _browse_bands_folder(self):
        chosen = QFileDialog.getExistingDirectory(
            self,
            "Selecionar Pasta .SAFE ou Pasta com Bandas Individuais",
            self.txt_bands_source.text().strip() or "",
        )
        if chosen:
            self.txt_bands_source.setText(chosen)
            self._on_bands_source_selected(chosen)

    def _browse_bands_zip(self):
        chosen, _ = QFileDialog.getOpenFileName(
            self,
            "Selecionar Arquivo .ZIP (Copernicus Browser / Bandas)",
            self.txt_bands_source.text().strip() or "",
            "Arquivos ZIP (*.zip);;Todos (*.*)",
        )
        if chosen:
            self.txt_bands_source.setText(chosen)
            self._on_bands_source_selected(chosen)

    def _on_bands_source_selected(self, path_str):
        self._reset_manual_bounds_on_source_change()
        p_clean = str(path_str or "").strip()
        if p_clean and os.path.exists(p_clean):
            try:
                disc = discover_bands_in_source(p_clean)
                d6 = disc.get("detected_date")
                if d6 and len(d6) in (6, 8):
                    cur_digits = "".join(ch for ch in self.txt_img_date.text() if ch.isdigit())
                    if len(cur_digits) < 8:
                        self.txt_img_date.setText(format_date_ddmmaaaa(d6))
                if disc.get("is_sentinel2"):
                    self.cmb_sensor.blockSignals(True)
                    self.cmb_sensor.setCurrentIndex(2)
                    self.cmb_sensor.blockSignals(False)
                elif disc.get("bands", {}).get("NIR"):
                    self.cmb_sensor.blockSignals(True)
                    self.cmb_sensor.setCurrentIndex(1)
                    self.cmb_sensor.blockSignals(False)
            except Exception:
                pass
        self._refresh_preflight_diagnostic()

    def _on_primary_raster_changed(self, *_args):
        self._reset_manual_bounds_on_source_change()
        self._refresh_preflight_diagnostic()

    def _on_ready_raster_changed(self, layer=None):
        self._reset_manual_bounds_on_source_change()
        rl = layer if layer is not None else self.cmb_ready_raster.currentLayer()
        if rl is not None and rl.isValid():
            self.txt_ready_name.setText(infer_metric_name_from_layer(rl.name()))
        self._refresh_preflight_diagnostic()

    def _on_sensor_changed(self, *_args):
        self._reset_manual_bounds_on_source_change()
        self._refresh_preflight_diagnostic()

    def _apply_diag_box_style(self, status):
        if self._dark:
            pal = {
                "ok": ("#1B3320", "#43A047", "#C8E6C9"),
                "warn": ("#3B2D12", "#FFB300", "#FFE082"),
                "error": ("#3B171B", "#E53935", "#FFCDD2"),
                "info": ("#1E2636", "#5C6BC0", "#CFD8DC"),
            }
        else:
            pal = {
                "ok": ("#E8F5E9", "#2E7D32", "#1B5E20"),
                "warn": ("#FFF8E1", "#F57C00", "#E65100"),
                "error": ("#FFEBEE", "#C62828", "#B71C1C"),
                "info": ("#ECEFF1", "#90A4AE", "#37474F"),
            }
        bg, bd, fg = pal.get(status, pal["info"])
        self.frm_diag.setStyleSheet(
            f"QFrame {{ background-color: {bg}; border: 1px solid {bd}; border-radius: 4px; }}"
        )
        self.lbl_diag_summary.setStyleSheet(
            f"color: {fg}; font-size: 8.2pt; font-weight: bold; border: none; background: transparent;"
        )

    def _apply_dock_constraints(self, mode, rep):
        """Habilita/desabilita sensores e perfis incompatíveis com a fonte selecionada na Etapa 1."""
        allowed = resolve_allowed_dock_options(mode, rep)
        old_s = SENSOR_OPTIONS[self.cmb_sensor.currentIndex()][1]
        old_p = PROFILE_OPTIONS[self.cmb_profile.currentIndex()][1]

        en_sensors = allowed["enabled_sensors"]
        en_profiles = allowed["enabled_profiles"]

        # Atualiza itens habilitados de Sensor
        self.cmb_sensor.blockSignals(True)
        s_model = self.cmb_sensor.model()
        for i, (_lbl, code) in enumerate(SENSOR_OPTIONS):
            it = s_model.item(i) if s_model is not None else None
            if it is not None:
                it.setEnabled((not en_sensors) or (code in en_sensors))

        target_s = None
        if allowed["forced_sensor"] is not None:
            target_s = allowed["forced_sensor"]
        elif en_sensors and old_s not in en_sensors:
            target_s = allowed["fallback_sensor"] if allowed["fallback_sensor"] in en_sensors else next(iter(sorted(en_sensors)))

        if target_s is not None:
            for i, (_lbl, code) in enumerate(SENSOR_OPTIONS):
                if code == target_s:
                    self.cmb_sensor.setCurrentIndex(i)
                    break
        self.cmb_sensor.blockSignals(False)

        # Atualiza itens habilitados de Perfil Agronômico
        self.cmb_profile.blockSignals(True)
        p_model = self.cmb_profile.model()
        for i, (_lbl, code) in enumerate(PROFILE_OPTIONS):
            it = p_model.item(i) if p_model is not None else None
            if it is not None:
                it.setEnabled((not en_profiles) or (code in en_profiles))

        target_p = None
        if allowed["forced_profile"] is not None:
            target_p = allowed["forced_profile"]
        elif en_profiles and old_p not in en_profiles:
            target_p = allowed["fallback_profile"] if allowed["fallback_profile"] in en_profiles else next(iter(sorted(en_profiles)))

        if target_p is not None:
            for i, (_lbl, code) in enumerate(PROFILE_OPTIONS):
                if code == target_p:
                    self.cmb_profile.setCurrentIndex(i)
                    break
        self.cmb_profile.blockSignals(False)

        new_s = SENSOR_OPTIONS[self.cmb_sensor.currentIndex()][1]
        new_p = PROFILE_OPTIONS[self.cmb_profile.currentIndex()][1]

        self.cmb_profile.setEnabled(bool(allowed["profile_combo_enabled"]))
        self.cmb_sensor.setEnabled(bool(allowed["sensor_combo_enabled"]) and new_p != 8)
        if mode == "precomputed_index":
            self.btn_run_idx.setText("2. Classificar Índice Pronto e Extrair Dados")
        else:
            self._update_step2_controls_for_profile(respect_sensor_lock=not allowed["sensor_combo_enabled"])

        return (new_s != old_s) or (new_p != old_p)

    def _refresh_preflight_diagnostic(self, *_args):
        mode, src = self._current_input_mode_and_source()
        edge_m = float(self.spn_edge_buffer.value()) if self.chk_edge_buffer.isChecked() else 0.0
        sl = self.cmb_shape.currentLayer()

        def _run_inspect():
            s_code = SENSOR_OPTIONS[self.cmb_sensor.currentIndex()][1]
            p_code = PROFILE_OPTIONS[self.cmb_profile.currentIndex()][1]
            return inspect_inputs(
                raster_source=src,
                input_mode=mode,
                vector_source=sl,
                sensor_preset=s_code,
                profile_code=p_code,
                edge_buffer_m=edge_m,
            )

        try:
            rep = _run_inspect()
            if self._apply_dock_constraints(mode, rep):
                rep = _run_inspect()
        except Exception as exc:
            rep = {
                "status": "warn",
                "summary_line": f"🟡 Diagnóstico indisponível: {exc}",
                "issues": [],
                "metrics": {},
                "auto_adjustments": {},
            }
        self._last_inspection = rep
        self.lbl_diag_summary.setText(rep.get("summary_line", "Diagnóstico indisponível."))
        self._apply_diag_box_style(rep.get("status", "info"))
        return rep

    def _open_inspection_details_dialog(self):
        rep = self._refresh_preflight_diagnostic()
        dlg = QDialog(self.iface.mainWindow())
        dlg.setWindowTitle(f"Diagnóstico Pré-Voo — {PLUGIN_TITLE}")
        dlg.resize(620, 460)
        vlay = QVBoxLayout(dlg)
        tb = QTextBrowser()
        tb.setHtml(format_inspection_html(rep))
        vlay.addWidget(tb, 1)
        row_b = QHBoxLayout()
        row_b.addStretch()
        btn_c = QPushButton("Fechar")
        btn_c.clicked.connect(dlg.close)
        row_b.addWidget(btn_c)
        vlay.addLayout(row_b)
        exec_dialog(dlg)

    def _reset_manual_bounds_on_source_change(self, *_args):
        if self.manual_bounds is not None:
            self.manual_bounds = None
            self.lbl_k_status.setText(f"Corte DP (k): {self.k_std_value:.2f}")

    def _update_step2_controls_for_profile(self, respect_sensor_lock=False):
        p_code = PROFILE_OPTIONS[self.cmb_profile.currentIndex()][1]
        if p_code == 7:
            self.btn_run_idx.setText("2. Identificar e Contar Plantas Daninhas")
            if not respect_sensor_lock:
                self.cmb_sensor.setEnabled(True)
        elif p_code == 8:
            self.btn_run_idx.setText("2. Processar Termal DJI / CWSI")
            self.cmb_sensor.setEnabled(False)
        else:
            self.btn_run_idx.setText("2. Calcular Índices e Extrair Dados (Talhões / Parcelas)")
            if not respect_sensor_lock:
                self.cmb_sensor.setEnabled(True)

    def _on_input_source_changed(self, idx):
        self.stk_source.setCurrentIndex(idx)
        self._reset_manual_bounds_on_source_change()
        if idx == 2:
            self.cmb_sensor.setEnabled(False)
            self.cmb_profile.setEnabled(False)
            self.btn_run_idx.setText("2. Classificar Índice Pronto e Extrair Dados")
            rl = self.cmb_ready_raster.currentLayer()
            if rl is not None and rl.isValid() and not self.txt_ready_name.text().strip():
                self.txt_ready_name.setText(infer_metric_name_from_layer(rl.name()))
        else:
            self.cmb_profile.setEnabled(True)
            self._update_step2_controls_for_profile()
        self._refresh_preflight_diagnostic()

    def _on_profile_changed(self, _idx):
        self._reset_manual_bounds_on_source_change()
        if self.cmb_input_source.currentIndex() != 2:
            self._update_step2_controls_for_profile()
        self._refresh_preflight_diagnostic()

    def _open_manual_dialog(self, tab_idx=0):
        dlg = UserManualDialog(initial_tab=tab_idx, parent=self.iface.mainWindow())
        exec_dialog(dlg)

    def _set_status(self, msg, ok=True):
        color = "#2E7D32" if ok else "#C62828"
        self.lbl_status.setStyleSheet(f"color: {color}; font-weight: bold; font-size: 8.8pt; padding: 2px;")
        self.lbl_status.setText(msg)

    def _open_threshold_window(self):
        mode, src = self._current_input_mode_and_source()
        s_code = SENSOR_OPTIONS[self.cmb_sensor.currentIndex()][1]
        p_code = PROFILE_OPTIONS[self.cmb_profile.currentIndex()][1]
        th_mode = None
        if p_code == 8 and self._last_inspection:
            th_mode = self._last_inspection.get("auto_adjustments", {}).get("thermal_conversion_mode")
        dlg = ClassThresholdDialog(
            raster_layer=src if mode != "bands_folder" else None,
            sensor_preset=s_code,
            profile_code=p_code,
            k_std=self.k_std_value,
            manual_bounds=self.manual_bounds,
            bands_source_path=src if mode == "bands_folder" else None,
            input_mode=mode,
            thermal_conv_mode=th_mode,
            shape_layer=self.cmb_shape.currentLayer(),
            parent=self,
        )
        if exec_dialog(dlg):
            self.k_std_value = dlg.selected_k
            self._save_dock_settings()
            if dlg.use_manual_bounds:
                lo_b, hi_b = dlg.selected_bounds
                self.manual_bounds = (lo_b, hi_b)
                self.lbl_k_status.setText(f"Corte Manual: [{lo_b:.2f}; {hi_b:.2f}]")
                self._set_status(f"Limiares personalizados definidos: [{lo_b:.3f}; {hi_b:.3f}].")
            else:
                self.manual_bounds = None
                self.lbl_k_status.setText(f"Corte DP (k): {self.k_std_value:.2f}")
                self._set_status(f"Limiar simétrico atualizado (k = {self.k_std_value:.2f}).")

    def _img_date_ddmmaa(self):
        raw = self.txt_img_date.text().strip() if hasattr(self, "txt_img_date") else ""
        digits = "".join(ch for ch in raw if ch.isdigit())
        if len(digits) == 6:
            return digits
        if len(digits) == 8:
            # ISO explícito (YYYY-MM-DD ou YYYYMMDD válido com ano 1900..2199)
            is_iso_fmt = (len(raw) >= 10 and raw[4] in ("-", "/") and raw[:4].isdigit())
            y_hi = int(digits[:4])
            m_mid = int(digits[4:6])
            d_lo = int(digits[6:8])
            if is_iso_fmt or (1900 <= y_hi <= 2199 and 1 <= m_mid <= 12 and 1 <= d_lo <= 31 and not (len(raw) >= 10 and raw[2] in ("/", "-"))):
                return digits[6:8] + digits[4:6] + digits[2:4]
            if 1 <= int(digits[:2]) <= 31 and 1 <= int(digits[2:4]) <= 12:
                return digits[:4] + digits[6:8]
        return datetime.date.today().strftime("%d%m%y")

    def _common_edge_buffer_params(self):
        return {
            "USE_EDGE_BUFFER": self.chk_edge_buffer.isChecked(),
            "EDGE_BUFFER_DIST": float(self.spn_edge_buffer.value()),
        }

    def _run_step2_primary(self):
        rep = self._refresh_preflight_diagnostic()
        if rep and rep.get("status") == "error":
            errs = [it for it in rep.get("issues", []) if it.get("level") == "error"]
            lines = []
            for it in errs:
                line = f"• [{it.get('category', 'QA')}] {it.get('message', '')}"
                if it.get("suggestion"):
                    line += f"\n   Recomendação: {it['suggestion']}"
                lines.append(line)
            msg = (
                "O Diagnóstico Pré-Voo detectou inconsistências críticas que impedem o processamento:\n\n"
                + ("\n\n".join(lines) if lines else rep.get("summary_line", "Entrada inválida."))
                + "\n\nClique em 'Detalhes' na Etapa 1 para ver o relatório completo."
            )
            QMessageBox.critical(self, "GEMAP SR1 — Bloqueio Pré-Voo", msg)
            self._set_status("Processamento bloqueado pelo Diagnóstico Pré-Voo.", ok=False)
            return

        mode, src = self._current_input_mode_and_source()
        has_valid_src = bool(src) if mode == "bands_folder" else (src is not None and src.isValid())
        if not has_valid_src:
            # Se nenhuma fonte foi escolhida na Etapa 1, cai no diálogo clássico para seleção direta
            if mode == "precomputed_index":
                self._run_precomputed_pipeline()
                return
            p_code_fb = PROFILE_OPTIONS[self.cmb_profile.currentIndex()][1]
            if p_code_fb == 7:
                self._run_weeds_pipeline()
            elif p_code_fb == 8:
                self._run_thermal_pipeline()
            else:
                self._run_unified_pipeline()
            return

        s_lbl, s_code = SENSOR_OPTIONS[self.cmb_sensor.currentIndex()]
        p_lbl, p_code = PROFILE_OPTIONS[self.cmb_profile.currentIndex()]
        dlg = GemapContextualExecutionDialog(
            iface=self.iface,
            input_mode=mode,
            raster_source=src,
            ready_metric_name=self.txt_ready_name.text().strip(),
            shape_layer=self.cmb_shape.currentLayer(),
            img_date_ddmmaa=self._img_date_ddmmaa(),
            use_edge_buffer=self.chk_edge_buffer.isChecked(),
            edge_buffer_dist=float(self.spn_edge_buffer.value()),
            sensor_preset=s_code,
            sensor_label=s_lbl,
            profile_code=p_code,
            profile_label=p_lbl,
            k_std=self.k_std_value,
            manual_bounds=self.manual_bounds,
            group_outputs=self.chk_group_outputs.isChecked(),
            inspection_report=rep,
            on_open_classic_processing=self.open_alg,
            parent=self.iface.mainWindow(),
        )
        exec_dialog(dlg)
        if dlg.last_results is not None:
            self._set_status("Processamento contextual concluído com sucesso.")

    def _run_unified_pipeline(self):
        s_code = SENSOR_OPTIONS[self.cmb_sensor.currentIndex()][1]
        p_code = PROFILE_OPTIONS[self.cmb_profile.currentIndex()][1]
        prof_cfg = resolve_agronomic_profile_defaults(p_code, s_code)
        rec_indices = set(prof_cfg["indices"])
        mask_idx_enum = (
            ALL_INDICES_LIST.index(prof_cfg["mask_index_name"])
            if prof_cfg["mask_index_name"] in ALL_INDICES_LIST
            else 4
        )

        params = {
            "IMG_DATE": self._img_date_ddmmaa(),
            "CROP_PROFILE": p_code,
            "SENSOR_PRESET": prof_cfg["sensor_preset"],
            "CALC_ADVANCED_METRICS": True,
            "STD_MULTIPLIER": self.k_std_value,
            "REMOVE_SOIL": prof_cfg["remove_soil"],
            "MASK_INDEX": mask_idx_enum,
            "FILTER_MODE": prof_cfg["filter_mode"],
            "MEDIAN_KERNEL": prof_cfg["median_kernel"],
            "SIEVE_PIXELS": prof_cfg["sieve_pixels"],
            "GROUP_OUTPUTS": self.chk_group_outputs.isChecked(),
        }
        for idx_nm in ALL_INDICES_LIST:
            params[f"CALC_{idx_nm}"] = (idx_nm in rec_indices)

        if self.manual_bounds is not None:
            params["USE_MANUAL_BOUNDS"] = True
            params["MANUAL_LOW_THR"] = float(self.manual_bounds[0])
            params["MANUAL_HIGH_THR"] = float(self.manual_bounds[1])

        params.update(self._common_edge_buffer_params())
        if self.cmb_input_source.currentIndex() == 1:
            b_src = self.txt_bands_source.text().strip()
            if b_src:
                params["INPUT_BANDS_SOURCE"] = b_src
        else:
            rl = self.cmb_raster.currentLayer()
            if rl is not None:
                params["INPUT_RASTER"] = rl.id()
        sl = self.cmb_shape.currentLayer()
        if sl is not None:
            params["INPUT_SHAPE"] = sl.id()

        self.open_alg("gemap_sr1:unified_pipeline", params)

    def _run_precomputed_pipeline(self):
        params = {
            "IMG_DATE": self._img_date_ddmmaa(),
            "METRIC_NAME": self.txt_ready_name.text().strip(),
            "STD_MULTIPLIER": self.k_std_value,
            "GROUP_OUTPUTS": self.chk_group_outputs.isChecked(),
        }
        if self.manual_bounds is not None:
            params["USE_MANUAL_BOUNDS"] = True
            params["MANUAL_LOW_THR"] = float(self.manual_bounds[0])
            params["MANUAL_HIGH_THR"] = float(self.manual_bounds[1])

        params.update(self._common_edge_buffer_params())
        rl = self.cmb_ready_raster.currentLayer()
        if rl is not None:
            params["INPUT_RASTER"] = rl.id()
        sl = self.cmb_shape.currentLayer()
        if sl is not None:
            params["INPUT_SHAPE"] = sl.id()
        self.open_alg("gemap_sr1:precomputed_index_pipeline", params)

    def _run_weeds_pipeline(self):
        s_code = SENSOR_OPTIONS[self.cmb_sensor.currentIndex()][1]
        params = {
            "IMG_DATE": self._img_date_ddmmaa(),
            "SENSOR_PRESET": s_code,
            "MASK_INDEX": 4 if s_code == 0 else 9,
            "GROUP_OUTPUTS": self.chk_group_outputs.isChecked(),
        }
        params.update(self._common_edge_buffer_params())
        if self.cmb_input_source.currentIndex() == 1:
            b_src = self.txt_bands_source.text().strip()
            if b_src:
                params["INPUT_BANDS_SOURCE"] = b_src
        else:
            rl = self.cmb_raster.currentLayer()
            if rl is not None:
                params["INPUT_RASTER"] = rl.id()
        sl = self.cmb_shape.currentLayer()
        if sl is not None:
            params["INPUT_SHAPE"] = sl.id()
        self.open_alg("gemap_sr1:weeds_pipeline", params)

    def _run_thermal_pipeline(self):
        params = {
            "IMG_DATE": self._img_date_ddmmaa(),
            "STD_MULTIPLIER": self.k_std_value,
            "GROUP_OUTPUTS": self.chk_group_outputs.isChecked(),
        }
        if self._last_inspection:
            t_mode = self._last_inspection.get("auto_adjustments", {}).get("thermal_conversion_mode")
            if t_mode is not None:
                params["CONVERSION_MODE"] = int(t_mode)
        if self.manual_bounds is not None:
            params["USE_MANUAL_BOUNDS"] = True
            params["MANUAL_LOW_THR"] = float(self.manual_bounds[0])
            params["MANUAL_HIGH_THR"] = float(self.manual_bounds[1])

        params.update(self._common_edge_buffer_params())
        rl = self.cmb_raster.currentLayer()
        if rl is not None:
            params["INPUT_THERMAL"] = rl.id()
        sl = self.cmb_shape.currentLayer()
        if sl is not None:
            params["INPUT_SHAPE"] = sl.id()
        self.open_alg("gemap_sr1:dji_thermal_pipeline", params)

    def _run_stats_pipeline(self):
        dlg = GemapStatsExecutionDialog(
            mode_key="experimental",
            iface=self.iface,
            initial_layer=self.cmb_shape.currentLayer(),
            img_date_ddmmaa=self._img_date_ddmmaa(),
            k_std=self.k_std_value,
            on_open_classic_processing=self.open_alg,
            parent=self.iface.mainWindow() if self.iface else self,
        )
        exec_dialog(dlg)
        if dlg.last_results is not None:
            self._set_status("Estatística experimental concluída (JSON gerado).")

    def _run_field_plot_stats_pipeline(self):
        dlg = GemapStatsExecutionDialog(
            mode_key="talhoes",
            iface=self.iface,
            initial_layer=self.cmb_shape.currentLayer(),
            img_date_ddmmaa=self._img_date_ddmmaa(),
            k_std=self.k_std_value,
            on_open_classic_processing=self.open_alg,
            parent=self.iface.mainWindow() if self.iface else self,
        )
        exec_dialog(dlg)
        if dlg.last_results is not None:
            self._set_status("Análise de talhões concluída (JSON gerado).")

    def _run_time_series_pipeline(self):
        dlg = GemapStatsExecutionDialog(
            mode_key="series",
            iface=self.iface,
            initial_layer=self.cmb_shape.currentLayer(),
            img_date_ddmmaa=self._img_date_ddmmaa(),
            k_std=self.k_std_value,
            on_open_classic_processing=self.open_alg,
            parent=self.iface.mainWindow() if self.iface else self,
        )
        exec_dialog(dlg)
        if dlg.last_results is not None:
            self._set_status("Análise de séries temporais concluída (JSON gerado).")

    def start_4pt_capture(self):
        self.cleanup_map_tool()
        self.map_tool = FourPointCaptureTool(
            self.canvas,
            on_complete=self.on_4pt_captured,
            on_cancel=self.on_4pt_cancelled,
        )
        self.canvas.setMapTool(self.map_tool)
        self._set_status("Clique nos 4 cantos no mapa (ESC cancela).")
        self.iface.messageBar().pushInfo(
            "GEMAP SR1 (Opção 1A)",
            "Clique nos 4 cantos da área experimental (1 → 2 → 3 → 4). Pressione ESC ou botão direito para cancelar.",
        )

    def on_4pt_captured(self, pts):
        self.map_tool = None
        params = {
            f"PT_{idx}": f"{p.x():.4f},{p.y():.4f}"
            for idx, p in enumerate(pts, 1)
        }
        self._set_status("4 cantos capturados. Configurando malha...")
        self.open_alg("gemap_sr1:fieldshape_4pts", params)

    def on_4pt_cancelled(self):
        self.map_tool = None
        self._set_status("Captura cancelada.", ok=False)

    def _apply_processing_dialog_geometry(self, dlg):
        try:
            if dlg is None:
                return
            main_win = self.iface.mainWindow()
            screen = (
                main_win.screen()
                if main_win and hasattr(main_win, "screen")
                else QApplication.primaryScreen()
            )
            if screen is not None:
                avail = screen.availableGeometry()
                target_w = max(760, min(980, int(avail.width() * 0.52)))
                target_h = max(780, min(1020, int(avail.height() * 0.90)))
                dlg.setMinimumSize(min(720, avail.width() - 40), min(740, avail.height() - 40))
                dlg.resize(target_w, target_h)
                cx = avail.x() + (avail.width() - target_w) // 2
                cy = avail.y() + max(8, (avail.height() - target_h) // 2)
                dlg.move(cx, cy)
            else:
                dlg.setMinimumSize(740, 780)
                dlg.resize(820, 880)
        except Exception:
            pass

    def open_alg(self, alg_id, params=None):
        self.cleanup_map_tool()
        alg = QgsApplication.processingRegistry().algorithmById(alg_id)
        if alg is None:
            self._set_status(f"Algoritmo '{alg_id}' indisponível.", ok=False)
            self.iface.messageBar().pushWarning(
                "GEMAP SR1",
                f"Algoritmo '{alg_id}' não encontrado no Processing.",
            )
            return

        dlg_params = dict(params or {})
        try:
            if hasattr(processing, "createAlgorithmDialog"):
                alg_dlg = processing.createAlgorithmDialog(alg_id, dlg_params)
                if alg_dlg is not None:
                    self._apply_processing_dialog_geometry(alg_dlg)
                    QTimer.singleShot(0, lambda d=alg_dlg: self._apply_processing_dialog_geometry(d))
                    QTimer.singleShot(80, lambda d=alg_dlg: self._apply_processing_dialog_geometry(d))
                    exec_dialog(alg_dlg)
                    self._set_status("Execução concluída.")
                    return

            processing.execAlgorithmDialog(alg_id, dlg_params)
            self._set_status("Execução concluída.")
        except Exception as exc:
            self._set_status("Erro ao executar ferramenta.", ok=False)
            self.iface.messageBar().pushCritical(
                "GEMAP SR1",
                f"Falha ao executar '{alg_id}': {exc}",
            )

    def cleanup_map_tool(self):
        if self.map_tool is not None:
            tool = self.map_tool
            self.map_tool = None
            tool.reset_rubber_band()
            if self.canvas and self.canvas.mapTool() == tool:
                self.canvas.unsetMapTool(tool)

    def cleanup(self):
        self.cleanup_map_tool()
