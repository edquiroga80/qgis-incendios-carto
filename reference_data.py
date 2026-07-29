import csv
import io
import json
import math
import urllib.request
import zipfile
from pathlib import Path

from qgis.core import (
    QgsApplication,
    QgsCoordinateReferenceSystem,
    QgsFeature,
    QgsField,
    QgsGeometry,
    QgsPointXY,
    QgsProject,
    QgsVectorLayer,
)
from qgis.PyQt.QtCore import QVariant


GISCO_URL = (
    "https://gisco-services.ec.europa.eu/distribution/v2/countries/geojson/"
    "CNTR_RG_20M_2024_4326.geojson"
)
GEONAMES_URL = "https://download.geonames.org/export/dump/cities500.zip"
_PLACES_CACHE = None


def cache_dir():
    path = Path(QgsApplication.qgisSettingsDirPath()) / "incendios_carto_cache"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _download(url, target):
    if target.exists() and target.stat().st_size > 1000:
        return target
    request = urllib.request.Request(url, headers={"User-Agent": "QGIS-IncendiosCarto/1.0"})
    with urllib.request.urlopen(request, timeout=120) as response:
        target.write_bytes(response.read())
    return target


def country_reference_layer(point_wgs84):
    """Devuelve un layer memoria con el país real que contiene el punto."""
    path = _download(GISCO_URL, cache_dir() / "countries_2024_20m.geojson")
    source = QgsVectorLayer(str(path), "Países GISCO", "ogr")
    if not source.isValid():
        raise RuntimeError("No se pudo abrir el límite de países de GISCO.")
    point_geom = QgsGeometry.fromPointXY(point_wgs84)
    selected = None
    for feature in source.getFeatures():
        if feature.geometry().contains(point_geom):
            selected = feature
            break
    if selected is None:
        # Islas o puntos costeros: usa el país más cercano.
        selected = min(source.getFeatures(), key=lambda f: f.geometry().distance(point_geom))

    layer = QgsVectorLayer("MultiPolygon?crs=EPSG:4326", "País de referencia (GISCO)", "memory")
    provider = layer.dataProvider()
    provider.addAttributes([QgsField("nombre", QVariant.String), QgsField("codigo", QVariant.String)])
    layer.updateFields()
    out = QgsFeature(layer.fields())
    country_geometry = QgsGeometry(selected.geometry())
    country_geometry.convertToMultiType()
    out.setGeometry(country_geometry)
    names = selected.fields().names()
    name_field = next((n for n in names if n.lower() in ("name_engl", "name", "cntr_name")), None)
    code_field = next((n for n in names if n.lower() == "cntr_id"), None)
    out["nombre"] = str(selected[name_field]) if name_field else "País de referencia"
    out["codigo"] = str(selected[code_field]) if code_field else ""
    provider.addFeature(out)
    layer.updateExtents()
    return layer


def _load_places():
    global _PLACES_CACHE
    if _PLACES_CACHE is not None:
        return _PLACES_CACHE
    path = _download(GEONAMES_URL, cache_dir() / "cities500.zip")
    rows = []
    with zipfile.ZipFile(path) as archive:
        with archive.open("cities500.txt") as raw:
            stream = io.TextIOWrapper(raw, encoding="utf-8")
            for row in csv.reader(stream, delimiter="\t"):
                if len(row) < 15:
                    continue
                rows.append((row[1], float(row[5]), float(row[4]), int(row[14] or 0), row[8]))
    _PLACES_CACHE = rows
    return rows


def nearby_places_layer(rect_wgs84, reference_point, reference_name, maximum=10):
    """Crea localidades rotulables dentro de la extensión cartográfica."""
    candidates = [
        row for row in _load_places()
        if rect_wgs84.xMinimum() <= row[1] <= rect_wgs84.xMaximum()
        and rect_wgs84.yMinimum() <= row[2] <= rect_wgs84.yMaximum()
    ]
    candidates.sort(key=lambda row: row[3], reverse=True)
    layer = QgsVectorLayer("Point?crs=EPSG:4326", "Localidades cercanas (GeoNames)", "memory")
    provider = layer.dataProvider()
    provider.addAttributes([
        QgsField("nombre", QVariant.String),
        QgsField("poblacion", QVariant.LongLong),
        QgsField("principal", QVariant.Int),
    ])
    layer.updateFields()

    main = QgsFeature(layer.fields())
    main.setGeometry(QgsGeometry.fromPointXY(reference_point))
    main.setAttributes([reference_name, 0, 1])
    features = [main]
    for name, lon, lat, population, _country in candidates[:maximum]:
        if math.hypot(lon - reference_point.x(), lat - reference_point.y()) < 0.008:
            continue
        feature = QgsFeature(layer.fields())
        feature.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(lon, lat)))
        feature.setAttributes([name, population, 0])
        features.append(feature)
    provider.addFeatures(features)
    layer.updateExtents()
    return layer
