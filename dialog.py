from pathlib import Path

from datetime import date as py_date, datetime as py_datetime

from qgis.PyQt.QtCore import QDate, QDateTime, Qt
from qgis.PyQt.QtWidgets import (
    QApplication,
    QComboBox,
    QDateEdit,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QProgressDialog,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
)
from qgis.core import Qgis, QgsProject, QgsVectorLayer

from .workflow import export_context, prepare_detection


class IncendiosDialog(QDialog):
    def __init__(self, iface):
        super().__init__(iface.mainWindow())
        self.iface = iface
        self.context = None
        self.setWindowTitle("Cartografía de incendios Sentinel-2")
        self.resize(720, 760)
        self._build_ui()
        self._connect()

    def _build_ui(self):
        root = QVBoxLayout(self)
        intro = QLabel(
            "Flujo recomendado: seleccione el incendio → Detectar y revisar → edite o sustituya "
            "el perímetro → Generar PNG. La detección automática no se considera oficial."
        )
        intro.setWordWrap(True)
        root.addWidget(intro)

        source_box = QGroupBox("1. Fuente y atributos")
        source_form = QFormLayout(source_box)
        self.point_layer = QComboBox()
        self.load_point_button = QPushButton("Cargar SHP/GeoJSON…")
        point_row = QHBoxLayout(); point_row.addWidget(self.point_layer); point_row.addWidget(self.load_point_button)
        self.feature = QComboBox()
        self.name_field = QComboBox()
        self.date_field = QComboBox()
        self.province_field = QComboBox()
        self.name = QLineEdit()
        self.date = QDateEdit(QDate.currentDate())
        self.date.setCalendarPopup(True)
        source_form.addRow("Capa puntual (SHP/GeoJSON):", point_row)
        source_form.addRow("Entidad/incendio:", self.feature)
        source_form.addRow("Campo de nombre:", self.name_field)
        source_form.addRow("Nombre para la carta:", self.name)
        source_form.addRow("Campo de fecha:", self.date_field)
        source_form.addRow("Fecha de inicio:", self.date)
        source_form.addRow("Campo provincia/zona:", self.province_field)
        root.addWidget(source_box)

        detection_box = QGroupBox("2. Imagen y detección")
        detection_form = QFormLayout(detection_box)
        self.width_km = QDoubleSpinBox(); self.width_km.setRange(4, 80); self.width_km.setValue(16); self.width_km.setSuffix(" km")
        self.height_km = QDoubleSpinBox(); self.height_km.setRange(4, 80); self.height_km.setValue(17.5); self.height_km.setSuffix(" km")
        self.max_cloud = QSpinBox(); self.max_cloud.setRange(0, 95); self.max_cloud.setValue(50); self.max_cloud.setSuffix(" %")
        self.scenes = QSpinBox(); self.scenes.setRange(2, 8); self.scenes.setValue(5)
        self.sensitivity = QComboBox()
        self.sensitivity.addItem("Adaptativa (recomendada)", "adaptive")
        self.sensitivity.addItem("Conservadora", "conservative")
        self.sensitivity.addItem("Alta sensibilidad", "sensitive")
        self.mode = QComboBox()
        self.mode.addItem("Punto = localidad; elegir parche más probable", "reference")
        self.mode.addItem("Punto = foco; exigir intersección", "seed")
        self.mode.addItem("Conservar todos los candidatos", "all")
        self.min_patch = QDoubleSpinBox(); self.min_patch.setRange(0.1, 100); self.min_patch.setValue(1.0); self.min_patch.setSuffix(" ha")
        self.seed_radius = QDoubleSpinBox(); self.seed_radius.setRange(0.1, 10); self.seed_radius.setValue(1.0); self.seed_radius.setSuffix(" km")
        self.max_distance = QDoubleSpinBox(); self.max_distance.setRange(1, 40); self.max_distance.setValue(12); self.max_distance.setSuffix(" km")
        detection_form.addRow("Ancho de la carta:", self.width_km)
        detection_form.addRow("Alto de la carta:", self.height_km)
        detection_form.addRow("Nubosidad máxima de escena:", self.max_cloud)
        detection_form.addRow("Escenas por período (mediana):", self.scenes)
        detection_form.addRow("Sensibilidad:", self.sensitivity)
        detection_form.addRow("Relación del punto con el fuego:", self.mode)
        detection_form.addRow("Parche mínimo:", self.min_patch)
        detection_form.addRow("Radio de semilla:", self.seed_radius)
        detection_form.addRow("Distancia máxima de búsqueda:", self.max_distance)
        root.addWidget(detection_box)

        output_box = QGroupBox("3. Perímetro validado y salida")
        output_form = QFormLayout(output_box)
        self.perimeter_layer = QComboBox()
        self.load_perimeter_button = QPushButton("Cargar perímetro…")
        perimeter_row = QHBoxLayout(); perimeter_row.addWidget(self.perimeter_layer); perimeter_row.addWidget(self.load_perimeter_button)
        self.output_dir = QLineEdit(str(Path.home() / "Mapas_incendios_QGIS"))
        browse = QPushButton("Examinar…")
        output_row = QHBoxLayout(); output_row.addWidget(self.output_dir); output_row.addWidget(browse)
        output_form.addRow("Perímetro para calcular área:", perimeter_row)
        output_form.addRow("Carpeta de salida:", output_row)
        root.addWidget(output_box)

        buttons = QHBoxLayout()
        self.detect_button = QPushButton("1 · Detectar y revisar")
        self.export_button = QPushButton("2 · Generar PNG")
        self.batch_button = QPushButton("Procesar toda la capa")
        self.close_button = QPushButton("Cerrar")
        buttons.addWidget(self.detect_button)
        buttons.addWidget(self.export_button)
        buttons.addWidget(self.batch_button)
        buttons.addWidget(self.close_button)
        root.addLayout(buttons)
        self.log = QPlainTextEdit(); self.log.setReadOnly(True); self.log.setMaximumBlockCount(500)
        root.addWidget(self.log, 1)
        self.browse_button = browse

    def _connect(self):
        self.point_layer.currentIndexChanged.connect(self._source_changed)
        self.load_point_button.clicked.connect(self._load_point_file)
        self.load_perimeter_button.clicked.connect(self._load_perimeter_file)
        self.feature.currentIndexChanged.connect(self._feature_changed)
        self.name_field.currentIndexChanged.connect(self._feature_changed)
        self.date_field.currentIndexChanged.connect(self._feature_changed)
        self.province_field.currentIndexChanged.connect(self._feature_changed)
        self.browse_button.clicked.connect(self._browse)
        self.detect_button.clicked.connect(self.detect_selected)
        self.export_button.clicked.connect(self.export_selected)
        self.batch_button.clicked.connect(self.process_batch)
        self.close_button.clicked.connect(self.close)

    def log_message(self, text):
        self.log.appendPlainText(str(text))
        QApplication.processEvents()

    def refresh_layers(self):
        current_point = self.point_layer.currentData()
        current_perimeter = self.perimeter_layer.currentData()
        self.point_layer.blockSignals(True)
        self.point_layer.clear()
        self.perimeter_layer.clear()
        self.perimeter_layer.addItem("Perímetro detectado actual", None)
        for layer in QgsProject.instance().mapLayers().values():
            if not isinstance(layer, QgsVectorLayer):
                continue
            geometry_type = layer.geometryType()
            if geometry_type == Qgis.GeometryType.Point:
                self.point_layer.addItem(layer.name(), layer.id())
            elif geometry_type == Qgis.GeometryType.Polygon:
                self.perimeter_layer.addItem(layer.name(), layer.id())
        self.point_layer.blockSignals(False)
        if current_point:
            index = self.point_layer.findData(current_point)
            if index >= 0: self.point_layer.setCurrentIndex(index)
        if current_perimeter:
            index = self.perimeter_layer.findData(current_perimeter)
            if index >= 0: self.perimeter_layer.setCurrentIndex(index)
        self._source_changed()

    def _layer(self):
        return QgsProject.instance().mapLayer(self.point_layer.currentData())

    def _source_changed(self):
        layer = self._layer()
        for combo in (self.name_field, self.date_field, self.province_field):
            combo.blockSignals(True); combo.clear(); combo.addItem("<manual / ninguno>", None)
        self.feature.clear()
        if layer:
            for field in layer.fields():
                for combo in (self.name_field, self.date_field, self.province_field):
                    combo.addItem(field.name(), field.name())
            likely_name = next((n for n in layer.fields().names() if n.lower() in ("incendio_localidad", "nombre", "name", "localidad")), None)
            likely_date = next((n for n in layer.fields().names() if "fecha" in n.lower() or "date" in n.lower()), None)
            likely_province = next((n for n in layer.fields().names() if n.lower() in ("provincia", "province", "comunidad_autonoma", "zona")), None)
            for combo, field_name in ((self.name_field, likely_name), (self.date_field, likely_date), (self.province_field, likely_province)):
                combo.blockSignals(False)
                if field_name:
                    combo.setCurrentIndex(combo.findData(field_name))
            for feature in layer.getFeatures():
                display = str(feature[likely_name]) if likely_name else f"Entidad {feature.id()}"
                self.feature.addItem(f"{feature.id()} · {display}", feature.id())
        for combo in (self.name_field, self.date_field, self.province_field):
            combo.blockSignals(False)
        self._feature_changed()

    def _feature_changed(self):
        layer = self._layer()
        if not layer or self.feature.currentData() is None:
            return
        feature = layer.getFeature(int(self.feature.currentData()))
        name_field = self.name_field.currentData()
        if name_field and feature[name_field] not in (None, ""):
            self.name.setText(str(feature[name_field]))
        date_field = self.date_field.currentData()
        if date_field and feature[date_field] not in (None, ""):
            qdate = self._qdate_from_value(feature[date_field])
            if qdate.isValid():
                self.date.setDate(qdate)

    @staticmethod
    def _qdate_from_value(value):
        """Convierte fechas de campos OGR/QGIS sin depender de su tipo interno."""
        if isinstance(value, QDateTime):
            return value.date()
        if isinstance(value, QDate):
            return QDate(value)
        if isinstance(value, py_datetime):
            return QDate(value.year, value.month, value.day)
        if isinstance(value, py_date):
            return QDate(value.year, value.month, value.day)
        text = str(value).strip()
        formats = (
            "yyyy-MM-dd", "yyyy-MM-ddTHH:mm:ss", "yyyy-MM-dd HH:mm:ss",
            "dd/MM/yyyy", "d/M/yyyy", "MM/dd/yyyy",
        )
        for date_format in formats:
            parsed = QDate.fromString(text[:10] if date_format == "yyyy-MM-dd" else text, date_format)
            if parsed.isValid():
                return parsed
        return QDate()

    @classmethod
    def _iso_date_from_value(cls, value):
        parsed = cls._qdate_from_value(value)
        if not parsed.isValid():
            raise ValueError(f"Fecha no válida en la capa: {value!r}")
        return parsed.toString("yyyy-MM-dd")

    def _browse(self):
        path = QFileDialog.getExistingDirectory(self, "Carpeta de salida", self.output_dir.text())
        if path:
            self.output_dir.setText(path)

    def _load_point_file(self):
        path, _filter = QFileDialog.getOpenFileName(
            self,
            "Cargar capa puntual de incendios",
            "",
            "Vectores (*.shp *.geojson *.json *.gpkg);;Todos los archivos (*.*)",
        )
        if not path:
            return
        layer = QgsVectorLayer(path, Path(path).stem, "ogr")
        if not layer.isValid() or layer.geometryType() != Qgis.GeometryType.Point:
            QMessageBox.critical(self, "Capa no válida", "El archivo debe ser una capa vectorial puntual válida.")
            return
        QgsProject.instance().addMapLayer(layer)
        self.refresh_layers()
        index = self.point_layer.findData(layer.id())
        if index >= 0:
            self.point_layer.setCurrentIndex(index)

    def _load_perimeter_file(self):
        path, _filter = QFileDialog.getOpenFileName(
            self,
            "Cargar perímetro quemado",
            "",
            "Vectores (*.shp *.geojson *.json *.gpkg);;Todos los archivos (*.*)",
        )
        if not path:
            return
        layer = QgsVectorLayer(path, Path(path).stem, "ogr")
        if not layer.isValid() or layer.geometryType() != Qgis.GeometryType.Polygon:
            QMessageBox.critical(self, "Capa no válida", "El archivo debe contener polígonos válidos.")
            return
        QgsProject.instance().addMapLayer(layer)
        self.refresh_layers()
        index = self.perimeter_layer.findData(layer.id())
        if index >= 0:
            self.perimeter_layer.setCurrentIndex(index)

    def _province_for(self, feature):
        field = self.province_field.currentData()
        return str(feature[field]) if field and feature[field] not in (None, "") else ""

    def _date_for(self, feature, batch=False):
        field = self.date_field.currentData()
        if batch and field and feature[field] not in (None, ""):
            return self._iso_date_from_value(feature[field])
        return self.date.date().toString("yyyy-MM-dd")

    def _name_for(self, feature, batch=False):
        field = self.name_field.currentData()
        if batch and field and feature[field] not in (None, ""):
            return str(feature[field])
        return self.name.text().strip() or f"Incendio {feature.id()}"

    def _prepare(self, feature_id, batch=False, progress=None):
        layer = self._layer()
        feature = layer.getFeature(int(feature_id))
        output_dir = Path(self.output_dir.text())
        output_dir.mkdir(parents=True, exist_ok=True)
        fire_name = self._name_for(feature, batch)
        fire_date = self._date_for(feature, batch)
        reporter = progress or self.log_message
        reporter(f"Incendio: {fire_name} · fecha utilizada: {fire_date}")
        return prepare_detection(
            layer=layer, feature_id=feature.id(), name=fire_name,
            fire_date=fire_date, province=self._province_for(feature),
            output_dir=output_dir, width_km=self.width_km.value(), height_km=self.height_km.value(),
            max_cloud=self.max_cloud.value(), scenes=self.scenes.value(),
            mode=self.mode.currentData(), sensitivity=self.sensitivity.currentData(),
            min_patch_ha=self.min_patch.value(), seed_radius_km=self.seed_radius.value(),
            max_distance_km=self.max_distance.value(), progress=reporter,
        )

    def detect_selected(self):
        if self.feature.currentData() is None:
            QMessageBox.warning(self, "Sin entidad", "Seleccione una entidad de la capa puntual.")
            return
        progress = QProgressDialog("Preparando detección…", "Cancelar", 0, 0, self)
        progress.setWindowModality(Qt.WindowModal); progress.show()
        def report(message):
            if progress.wasCanceled():
                raise RuntimeError("Operación cancelada por el usuario.")
            progress.setLabelText(str(message)); self.log_message(message)
        try:
            self.context = self._prepare(self.feature.currentData(), progress=report)
            self.iface.mapCanvas().setDestinationCrs(self.context.map_crs)
            self.iface.mapCanvas().setExtent(self.context.map_extent)
            self.iface.mapCanvas().refresh()
            self.refresh_layers()
            index = self.perimeter_layer.findData(self.context.perimeter_layer.id())
            if index >= 0: self.perimeter_layer.setCurrentIndex(index)
            self.log_message(
                f"Perímetro candidato: {self.context.metadata['estimated_area_ha']:.1f} ha. "
                "Revíselo/edítelo y luego pulse Generar PNG."
            )
            QMessageBox.information(
                self, "Detección preparada",
                "Se cargaron la imagen, el dNBR diagnóstico y un perímetro editable.\n\n"
                "Corrija el polígono si es necesario o seleccione un perímetro oficial. "
                "Después pulse «Generar PNG»."
            )
        except Exception as exc:
            self.log_message(f"ERROR: {exc}")
            QMessageBox.critical(self, "Error de detección", str(exc))
        finally:
            progress.close()

    def export_selected(self):
        if self.context is None:
            QMessageBox.warning(self, "Falta detección", "Primero ejecute «Detectar y revisar».")
            return
        layer_id = self.perimeter_layer.currentData()
        perimeter = QgsProject.instance().mapLayer(layer_id) if layer_id else self.context.perimeter_layer
        try:
            result = export_context(self.context, perimeter)
            self.log_message(f"PNG generado: {result['png']} · {result['area_ha']:.1f} ha")
            QMessageBox.information(self, "Carta generada", f"PNG:\n{result['png']}\n\nÁrea: {result['area_ha']:.1f} ha")
        except Exception as exc:
            self.log_message(f"ERROR: {exc}")
            QMessageBox.critical(self, "Error de exportación", str(exc))

    def process_batch(self):
        layer = self._layer()
        if not layer:
            return
        if not self.name_field.currentData() or not self.date_field.currentData():
            QMessageBox.warning(self, "Campos requeridos", "Para lotes seleccione campos de nombre y fecha.")
            return
        count = layer.featureCount()
        answer = QMessageBox.question(
            self, "Procesamiento por lotes",
            f"Se procesarán {count} entidades. La descarga puede tardar bastante. ¿Continuar?",
        )
        if answer != QMessageBox.Yes:
            return
        progress = QProgressDialog("Procesando incendios…", "Cancelar", 0, count, self)
        progress.setWindowModality(Qt.WindowModal); progress.show()
        successes = failures = 0
        for index, feature in enumerate(layer.getFeatures(), start=1):
            if progress.wasCanceled():
                break
            progress.setValue(index - 1)
            try:
                context = self._prepare(
                    feature.id(), batch=True,
                    progress=lambda message, i=index: (
                        progress.setLabelText(f"{i}/{count} · {message}"), self.log_message(message)
                    ),
                )
                result = export_context(context)
                self.log_message(f"OK {context.name}: {result['png']}")
                successes += 1
            except Exception as exc:
                self.log_message(f"ERROR entidad {feature.id()}: {exc}")
                failures += 1
        progress.setValue(count); progress.close()
        QMessageBox.information(self, "Lote finalizado", f"Correctos: {successes}\nErrores: {failures}")
