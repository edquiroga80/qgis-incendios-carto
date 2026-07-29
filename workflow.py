import math
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from qgis.core import (
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsGeometry,
    QgsPointXY,
    QgsProject,
    QgsRasterLayer,
    QgsRectangle,
    Qgis,
)

from .cartography import create_fire_map, style_false_color, style_perimeter
from .detection import detect_burn, save_metric_raster, save_perimeter
from .reference_data import country_reference_layer, nearby_places_layer
from .sentinel import download_pre_post, write_false_color


@dataclass
class FireContext:
    name: str
    fire_date: str
    province: str
    output_dir: Path
    satellite_path: Path
    dnbr_path: Path
    perimeter_layer: object
    places_layer: object
    country_layer: object
    map_extent: QgsRectangle
    map_crs: QgsCoordinateReferenceSystem
    metadata: dict
    point_wgs84: QgsPointXY


def slugify(value):
    text = unicodedata.normalize("NFKD", str(value)).encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Za-z0-9]+", "_", text).strip("_").lower() or "incendio"


def utm_crs_for_point(point_wgs84):
    zone = max(1, min(60, int(math.floor((point_wgs84.x() + 180) / 6) + 1)))
    epsg = (32600 if point_wgs84.y() >= 0 else 32700) + zone
    return QgsCoordinateReferenceSystem(f"EPSG:{epsg}")


def feature_point_wgs84(layer, feature):
    geometry = feature.geometry()
    if geometry.isNull() or geometry.isEmpty():
        raise RuntimeError("La entidad seleccionada no tiene geometría.")
    if geometry.type() == Qgis.GeometryType.Point:
        point = geometry.asPoint() if not geometry.isMultipart() else geometry.asMultiPoint()[0]
    else:
        point = geometry.pointOnSurface().asPoint()
    transform = QgsCoordinateTransform(layer.crs(), QgsCoordinateReferenceSystem("EPSG:4326"), QgsProject.instance())
    return transform.transform(QgsPointXY(point))


def extents(point_wgs84, width_km, height_km, target_crs):
    to_utm = QgsCoordinateTransform(QgsCoordinateReferenceSystem("EPSG:4326"), target_crs, QgsProject.instance())
    to_geo = QgsCoordinateTransform(target_crs, QgsCoordinateReferenceSystem("EPSG:4326"), QgsProject.instance())
    center = to_utm.transform(point_wgs84)
    half_w, half_h = width_km * 500.0, height_km * 500.0
    rect = QgsRectangle(center.x() - half_w, center.y() - half_h, center.x() + half_w, center.y() + half_h)
    corners = [
        to_geo.transform(QgsPointXY(rect.xMinimum(), rect.yMinimum())),
        to_geo.transform(QgsPointXY(rect.xMaximum(), rect.yMinimum())),
        to_geo.transform(QgsPointXY(rect.xMaximum(), rect.yMaximum())),
        to_geo.transform(QgsPointXY(rect.xMinimum(), rect.yMaximum())),
    ]
    geo_rect = QgsRectangle(
        min(p.x() for p in corners), min(p.y() for p in corners),
        max(p.x() for p in corners), max(p.y() for p in corners),
    )
    return center, rect, geo_rect


def prepare_detection(layer, feature_id, name, fire_date, province, output_dir,
                      width_km=16, height_km=17.5, max_cloud=50, scenes=3,
                      mode="reference", sensitivity="adaptive", min_patch_ha=1.0,
                      seed_radius_km=1.0, max_distance_km=12.0, progress=None):
    feature = layer.getFeature(int(feature_id))
    if not feature.isValid():
        raise RuntimeError("No se encontró la entidad seleccionada.")
    point_wgs84 = feature_point_wgs84(layer, feature)
    map_crs = utm_crs_for_point(point_wgs84)
    center, map_extent, geo_extent = extents(point_wgs84, width_km, height_km, map_crs)
    output_dir = Path(output_dir)
    run_stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    work_dir = output_dir / f"datos_{slugify(name)}_{run_stamp}"
    work_dir.mkdir(parents=True, exist_ok=True)
    stem = slugify(name)
    satellite_path = work_dir / f"{stem}_sentinel2_b12_b11_b4.tif"
    dnbr_path = work_dir / f"{stem}_dnbr.tif"
    perimeter_path = work_dir / f"{stem}_perimetro.gpkg"

    if progress:
        progress("Buscando y descargando Sentinel-2 desde Earth Search...")
    bbox = (geo_extent.xMinimum(), geo_extent.yMinimum(), geo_extent.xMaximum(), geo_extent.yMaximum())
    bounds = (map_extent.xMinimum(), map_extent.yMinimum(), map_extent.xMaximum(), map_extent.yMaximum())
    pre, post, transform, projection, metadata = download_pre_post(
        str(fire_date)[:10], bbox, bounds, map_crs.authid(), max_cloud=max_cloud,
        scenes_per_period=scenes, progress=progress,
    )
    if progress:
        progress(
            "Cobertura válida: pre {0:.1f}% · post {1:.1f}% · conjunta {2:.1f}%".format(
                metadata["pre_coverage"] * 100,
                metadata["post_coverage"] * 100,
                metadata["joint_coverage"] * 100,
            )
        )
    if metadata["joint_coverage"] < 0.90:
        raise RuntimeError(
            "Cobertura Sentinel-2 insuficiente para calcular el área con seguridad "
            f"({metadata['joint_coverage'] * 100:.1f}% conjunta). Aumente escenas, "
            "nubosidad máxima o la ventana temporal. No se generó un perímetro parcial."
        )
    write_false_color(satellite_path, post, transform, projection)
    if progress:
        progress("Calculando dNBR y componentes quemados coherentes...")
    result = detect_burn(
        pre, post, transform, projection, (center.x(), center.y()), mode=mode,
        sensitivity=sensitivity, min_patch_ha=min_patch_ha,
        seed_radius_km=seed_radius_km, max_distance_km=max_distance_km,
    )
    save_metric_raster(dnbr_path, result["dnbr"], transform, projection)
    perimeter = save_perimeter(
        perimeter_path, result["geometry"], map_crs.authid(), name, fire_date,
        result, f"dNBR adaptativo + núcleo severo + conectividad ({mode})",
    )
    metadata.update({
        "threshold": result["threshold"],
        "method": f"dNBR adaptativo; {result['component_count']} componente(s)",
        "estimated_area_ha": result["area_ha"],
    })
    places = nearby_places_layer(geo_extent, point_wgs84, name)
    country = country_reference_layer(point_wgs84)

    # Añade capas de revisión inmediatamente. El perímetro queda editable.
    project = QgsProject.instance()
    group_name = f"Revisión incendio - {name}"
    group = project.layerTreeRoot().findGroup(group_name) or project.layerTreeRoot().addGroup(group_name)
    raster = QgsRasterLayer(str(satellite_path), f"Sentinel-2 B12/B11/B4 - {name}")
    if raster.isValid():
        style_false_color(raster)
        project.addMapLayer(raster, False)
        group.addLayer(raster)
    style_perimeter(perimeter)
    project.addMapLayer(perimeter, False)
    group.addLayer(perimeter)
    dnbr_layer = QgsRasterLayer(str(dnbr_path), f"Diagnóstico dNBR - {name}")
    if dnbr_layer.isValid():
        project.addMapLayer(dnbr_layer, False)
        node = group.addLayer(dnbr_layer)
        node.setItemVisibilityChecked(False)

    return FireContext(
        name=name, fire_date=str(fire_date)[:10], province=province or "",
        output_dir=output_dir, satellite_path=satellite_path, dnbr_path=dnbr_path,
        perimeter_layer=perimeter, places_layer=places, country_layer=country,
        map_extent=map_extent, map_crs=map_crs, metadata=metadata,
        point_wgs84=point_wgs84,
    )


def export_context(context, perimeter_layer=None):
    perimeter = perimeter_layer or context.perimeter_layer
    output_png = context.output_dir / f"incendio_{slugify(context.name)}.png"
    return create_fire_map(
        output_png=output_png,
        name=context.name,
        fire_date=context.fire_date,
        province=context.province,
        satellite_path=context.satellite_path,
        perimeter_layer=perimeter,
        places_layer=context.places_layer,
        country_layer=context.country_layer,
        map_extent=context.map_extent,
        map_crs=context.map_crs,
        metadata=context.metadata,
    )
