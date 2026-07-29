import math
from pathlib import Path

import numpy as np
from osgeo import gdal, ogr
from qgis.core import (
    QgsCoordinateReferenceSystem,
    QgsFeature,
    QgsField,
    QgsGeometry,
    QgsProject,
    QgsVectorFileWriter,
    QgsVectorLayer,
)
from qgis.PyQt.QtCore import QVariant


gdal.UseExceptions()


def normalized_difference(a, b):
    denominator = a + b
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(np.abs(denominator) > 1e-6, (a - b) / denominator, np.nan)


def otsu_threshold(values, bins=256):
    values = values[np.isfinite(values)]
    if values.size < 100:
        return 0.27
    hist, edges = np.histogram(values, bins=bins, range=(-0.1, 0.8))
    hist = hist.astype("float64")
    probabilities = hist / max(hist.sum(), 1)
    centers = (edges[:-1] + edges[1:]) / 2
    omega = np.cumsum(probabilities)
    mean = np.cumsum(probabilities * centers)
    global_mean = mean[-1]
    variance = (global_mean * omega - mean) ** 2 / np.maximum(omega * (1 - omega), 1e-12)
    return float(centers[int(np.nanargmax(variance))])


def _dilate(mask):
    padded = np.pad(mask, 1, mode="constant", constant_values=False)
    views = [padded[dy:dy + mask.shape[0], dx:dx + mask.shape[1]] for dy in range(3) for dx in range(3)]
    return np.logical_or.reduce(views)


def _erode(mask):
    padded = np.pad(mask, 1, mode="constant", constant_values=False)
    views = [padded[dy:dy + mask.shape[0], dx:dx + mask.shape[1]] for dy in range(3) for dx in range(3)]
    return np.logical_and.reduce(views)


def _sieve(mask, transform, projection, min_pixels):
    rows, cols = mask.shape
    driver = gdal.GetDriverByName("MEM")
    source = driver.Create("", cols, rows, 1, gdal.GDT_Byte)
    target = driver.Create("", cols, rows, 1, gdal.GDT_Byte)
    for ds in (source, target):
        ds.SetGeoTransform(transform)
        ds.SetProjection(projection)
    source.GetRasterBand(1).WriteArray(mask.astype("uint8"))
    gdal.SieveFilter(source.GetRasterBand(1), None, target.GetRasterBand(1), min_pixels, 8)
    return target.GetRasterBand(1).ReadAsArray().astype(bool)


def _polygonize(mask, transform, projection):
    rows, cols = mask.shape
    raster = gdal.GetDriverByName("MEM").Create("", cols, rows, 1, gdal.GDT_Byte)
    raster.SetGeoTransform(transform)
    raster.SetProjection(projection)
    raster.GetRasterBand(1).WriteArray(mask.astype("uint8"))
    vector = ogr.GetDriverByName("Memory").CreateDataSource("")
    layer = vector.CreateLayer("mask", srs=None, geom_type=ogr.wkbPolygon)
    layer.CreateField(ogr.FieldDefn("value", ogr.OFTInteger))
    gdal.Polygonize(raster.GetRasterBand(1), None, layer, 0, [], callback=None)
    geometries = []
    for feature in layer:
        if feature.GetField("value") == 1:
            geometries.append(feature.GetGeometryRef().Clone())
    return geometries


def _core_union(core, transform, projection):
    polygons = _polygonize(core, transform, projection)
    if not polygons:
        return None
    union = polygons[0].Clone()
    for polygon in polygons[1:]:
        union = union.Union(polygon)
    return union


def _pixel_center(transform, col, row):
    return (
        transform[0] + (col + 0.5) * transform[1] + (row + 0.5) * transform[2],
        transform[3] + (col + 0.5) * transform[4] + (row + 0.5) * transform[5],
    )


def _qgs_geometry_from_ogr(ogr_geometry):
    """Conversión compatible con QGIS 3.28–3.34 (fromWkb no es estático)."""
    geometry = QgsGeometry()
    geometry.fromWkb(bytes(ogr_geometry.ExportToWkb()))
    if geometry.isNull() or geometry.isEmpty():
        raise RuntimeError("QGIS no pudo convertir una geometría WKB detectada.")
    return geometry


def detect_burn(pre, post, transform, projection, seed_xy, mode="reference",
                sensitivity="adaptive", min_patch_ha=1.0, seed_radius_km=1.0,
                max_distance_km=12.0):
    """Detección conservadora con dNBR, dNDVI, núcleo severo y conectividad."""
    valid = pre["valid"] & post["valid"]
    pre_nbr = normalized_difference(pre["nir"], pre["swir22"])
    post_nbr = normalized_difference(post["nir"], post["swir22"])
    pre_ndvi = normalized_difference(pre["nir"], pre["red"])
    post_ndvi = normalized_difference(post["nir"], post["red"])
    dnbr = pre_nbr - post_nbr
    dndvi = pre_ndvi - post_ndvi

    training = valid & (pre_nbr > 0.12) & (dnbr > 0.05) & (dnbr < 0.8)
    adaptive = otsu_threshold(dnbr[training])
    if sensitivity == "conservative":
        threshold = min(0.42, max(0.27, adaptive))
    elif sensitivity == "sensitive":
        threshold = min(0.30, max(0.14, adaptive * 0.85))
    else:
        threshold = min(0.36, max(0.20, adaptive))

    # La combinación reduce cosechas: exige caída de vigor y respuesta postfuego.
    candidate = (
        valid
        & (dnbr >= threshold)
        & (pre_nbr > 0.12)
        & (post_nbr < 0.25)
        & (dndvi > 0.08)
    )
    core = candidate & (dnbr >= max(0.34, threshold + 0.08)) & (post_nbr < 0.12)
    candidate = _erode(_dilate(candidate))  # cierre 3x3: rellena huecos pequeños
    pixel_area = abs(transform[1] * transform[5])
    min_pixels = max(4, int(math.ceil(min_patch_ha * 10000 / pixel_area)))
    candidate = _sieve(candidate, transform, projection, min_pixels)
    components = _polygonize(candidate, transform, projection)
    core_geometry = _core_union(core, transform, projection)

    seed = ogr.Geometry(ogr.wkbPoint)
    seed.AddPoint(float(seed_xy[0]), float(seed_xy[1]))
    ranked = []
    for geometry in components:
        area_ha = geometry.GetArea() / 10000.0
        distance_km = geometry.Distance(seed) / 1000.0
        has_core = core_geometry is not None and geometry.Intersects(core_geometry)
        if area_ha < min_patch_ha or not has_core:
            continue
        if distance_km > max_distance_km:
            continue
        score = 2.2 * math.log1p(area_ha) - 0.32 * distance_km
        ranked.append((score, distance_km, area_ha, geometry))
    if not ranked:
        raise RuntimeError(
            "No se encontró un parche quemado coherente. Revise la fecha, amplíe la distancia "
            "o use sensibilidad alta."
        )
    ranked.sort(key=lambda item: item[0], reverse=True)

    if mode == "seed":
        selected = [item[3] for item in ranked if item[1] <= seed_radius_km]
        if not selected:
            raise RuntimeError("Ningún perímetro intersecta el radio del punto semilla.")
    elif mode == "all":
        selected = [item[3] for item in ranked]
    else:
        # Selecciona el parche más probable y fragmentos a menos de 250 m.
        primary = ranked[0][3]
        neighborhood = primary.Buffer(250)
        selected = [item[3] for item in ranked if item[3].Intersects(neighborhood)]

    qgs_geometries = [_qgs_geometry_from_ogr(geometry) for geometry in selected]
    dissolved = QgsGeometry.unaryUnion(qgs_geometries)
    if dissolved.isNull() or dissolved.isEmpty():
        raise RuntimeError("No fue posible disolver el perímetro detectado.")
    # Generalización acorde a 20 m: conecta grietas de 1–2 píxeles, elimina
    # huecos diminutos y evita dibujar los bordes de cada parche interno.
    dissolved = dissolved.buffer(40, 6).buffer(-40, 6)
    without_small_holes = dissolved.removeInteriorRings(20000)  # huecos < 2 ha
    if without_small_holes and not without_small_holes.isEmpty():
        dissolved = without_small_holes
    simplified = dissolved.simplify(20)
    if simplified and not simplified.isEmpty():
        dissolved = simplified
    dissolved = dissolved.buffer(0, 5)
    return {
        "geometry": dissolved,
        "area_ha": dissolved.area() / 10000.0,
        "threshold": threshold,
        "dnbr": dnbr.astype("float32"),
        "candidate": candidate,
        "component_count": len(selected),
    }


def save_metric_raster(path, array, transform, projection, nodata=-9999):
    rows, cols = array.shape
    ds = gdal.GetDriverByName("GTiff").Create(
        str(path), cols, rows, 1, gdal.GDT_Float32,
        options=["TILED=YES", "COMPRESS=DEFLATE", "PREDICTOR=3"],
    )
    ds.SetGeoTransform(transform)
    ds.SetProjection(projection)
    band = ds.GetRasterBand(1)
    band.WriteArray(np.where(np.isfinite(array), array, nodata).astype("float32"))
    band.SetNoDataValue(nodata)
    band.SetDescription("dNBR")
    ds.FlushCache()
    ds = None


def save_perimeter(path, geometry, crs_authid, name, fire_date, result, method):
    layer = QgsVectorLayer(f"MultiPolygon?crs={crs_authid}", "Perímetro quemado estimado", "memory")
    provider = layer.dataProvider()
    provider.addAttributes([
        QgsField("nombre", QVariant.String),
        QgsField("fecha", QVariant.String),
        QgsField("area_ha", QVariant.Double),
        QgsField("umbral", QVariant.Double),
        QgsField("metodo", QVariant.String),
        QgsField("revisado", QVariant.Int),
    ])
    layer.updateFields()
    feature = QgsFeature(layer.fields())
    output_geometry = QgsGeometry(geometry)
    output_geometry.convertToMultiType()
    feature.setGeometry(output_geometry)
    feature.setAttributes([
        name, str(fire_date)[:10], float(result["area_ha"]), float(result["threshold"]), method, 0
    ])
    provider.addFeature(feature)
    layer.updateExtents()

    options = QgsVectorFileWriter.SaveVectorOptions()
    options.driverName = "GPKG"
    options.layerName = "perimetro_quemado"
    options.actionOnExistingFile = QgsVectorFileWriter.ActionOnExistingFile.CreateOrOverwriteFile
    error = QgsVectorFileWriter.writeAsVectorFormatV3(
        layer, str(path), QgsProject.instance().transformContext(), options
    )
    if error[0] != QgsVectorFileWriter.WriterError.NoError:
        raise RuntimeError(f"No se pudo guardar el perímetro: {error[1]}")
    saved = QgsVectorLayer(f"{path}|layername=perimetro_quemado", "Perímetro quemado - editable", "ogr")
    if not saved.isValid():
        raise RuntimeError("El GeoPackage del perímetro no es válido.")
    return saved
