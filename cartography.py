from pathlib import Path

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor, QFont
from qgis.core import (
    QgsCategorizedSymbolRenderer,
    QgsContrastEnhancement,
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsFeature,
    QgsFillSymbol,
    QgsLayoutExporter,
    QgsLayoutItemLabel,
    QgsLayoutItemMap,
    QgsLayoutItemMapGrid,
    QgsLayoutItemPicture,
    QgsLayoutItemScaleBar,
    QgsLayoutItemShape,
    QgsLayoutPoint,
    QgsLayoutSize,
    QgsMarkerSymbol,
    QgsLineSymbol,
    QgsMultiBandColorRenderer,
    QgsPalLayerSettings,
    QgsPrintLayout,
    QgsProject,
    QgsRasterLayer,
    QgsRendererCategory,
    QgsTextBufferSettings,
    QgsTextFormat,
    QgsVectorLayerSimpleLabeling,
    QgsVectorLayer,
    QgsWkbTypes,
    QgsGeometry,
    Qgis,
)


PAGE_W_MM = 203.2
PAGE_H_MM = 254.0


def style_false_color(layer):
    provider = layer.dataProvider()
    renderer = QgsMultiBandColorRenderer(provider, 1, 2, 3)
    for band_number, setter in (
        (1, renderer.setRedContrastEnhancement),
        (2, renderer.setGreenContrastEnhancement),
        (3, renderer.setBlueContrastEnhancement),
    ):
        minimum, maximum = provider.cumulativeCut(band_number, 0.02, 0.98, layer.extent(), 0)
        enhancement = QgsContrastEnhancement(provider.dataType(band_number))
        enhancement.setContrastEnhancementAlgorithm(
            QgsContrastEnhancement.ContrastEnhancementAlgorithm.StretchToMinimumMaximum, True
        )
        enhancement.setMinimumValue(minimum)
        enhancement.setMaximumValue(maximum)
        setter(enhancement)
    renderer.setOpacity(1.0)
    layer.setRenderer(renderer)
    layer.triggerRepaint()


def style_perimeter(layer):
    symbol = QgsFillSymbol.createSimple({
        "color": "255,45,35,24",
        "outline_color": "235,25,25,255",
        "outline_width": "0.35",
        "outline_width_unit": "MM",
    })
    layer.renderer().setSymbol(symbol)
    layer.triggerRepaint()


def style_places(layer):
    main = QgsMarkerSymbol.createSimple({
        "name": "circle", "color": "255,255,255", "outline_color": "184,20,43",
        "outline_width": "0.7", "size": "3.2",
    })
    nearby = QgsMarkerSymbol.createSimple({
        "name": "circle", "color": "30,30,30", "outline_color": "255,255,255",
        "outline_width": "0.3", "size": "1.6",
    })
    layer.setRenderer(QgsCategorizedSymbolRenderer("principal", [
        QgsRendererCategory(1, main, "Localidad de referencia"),
        QgsRendererCategory(0, nearby, "Localidad cercana"),
    ]))
    settings = QgsPalLayerSettings()
    settings.enabled = True
    settings.fieldName = "nombre"
    settings.placement = Qgis.LabelPlacement.AroundPoint
    settings.dist = 1.2
    text_format = QgsTextFormat()
    text_format.setFont(QFont("Noto Sans", 7))
    text_format.setSize(7)
    buffer = QgsTextBufferSettings()
    buffer.setEnabled(True)
    buffer.setSize(1.0)
    buffer.setColor(QColor("white"))
    text_format.setBuffer(buffer)
    settings.setFormat(text_format)
    layer.setLabeling(QgsVectorLayerSimpleLabeling(settings))
    layer.setLabelsEnabled(True)
    layer.triggerRepaint()


def style_country(layer):
    layer.renderer().setSymbol(QgsFillSymbol.createSimple({
        "color": "231,226,211,255", "outline_color": "80,80,80,255", "outline_width": "0.35"
    }))


def _label(layout, text, x, y, width, height, font_size=8, bold=False,
           color="#222222", align=None):
    item = QgsLayoutItemLabel(layout)
    item.setText(text)
    font = QFont("Noto Sans", font_size)
    font.setBold(bold)
    item.setFont(font)
    item.setFontColor(QColor(color))
    if align is not None:
        item.setHAlign(align)
    layout.addLayoutItem(item)
    item.attemptMove(QgsLayoutPoint(x, y, Qgis.LayoutUnit.Millimeters))
    item.attemptResize(QgsLayoutSize(width, height, Qgis.LayoutUnit.Millimeters))
    return item


def _nice_grid_interval(width_m):
    raw = width_m / 4.0
    candidates = [250, 500, 1000, 2000, 2500, 5000, 10000, 20000, 25000]
    return min(candidates, key=lambda value: abs(value - raw))


def _union_area_ha(perimeter_layer, target_crs):
    features = perimeter_layer.selectedFeatures() or list(perimeter_layer.getFeatures())
    if not features:
        raise RuntimeError("La capa de perímetro no contiene geometrías.")
    transform = QgsCoordinateTransform(perimeter_layer.crs(), target_crs, QgsProject.instance())
    geometries = []
    for feature in features:
        geometry = QgsGeometry(feature.geometry())
        geometry.transform(transform)
        geometries.append(geometry)
    dissolved = QgsGeometry.unaryUnion(geometries)
    return dissolved.area() / 10000.0


def create_fire_map(output_png, name, fire_date, province, satellite_path, perimeter_layer,
                    places_layer, country_layer, map_extent, map_crs, metadata, batch=False):
    project = QgsProject.instance()
    raster = QgsRasterLayer(str(satellite_path), f"Sentinel-2 B12/B11/B4 - {name}")
    if not raster.isValid():
        raise RuntimeError("No se pudo abrir el compuesto Sentinel-2.")
    style_false_color(raster)
    style_perimeter(perimeter_layer)
    style_places(places_layer)
    style_country(country_layer)

    group = project.layerTreeRoot().findGroup(f"Incendio - {name}")
    if group is None:
        group = project.layerTreeRoot().addGroup(f"Incendio - {name}")
    for layer in (raster, perimeter_layer, places_layer, country_layer):
        if project.mapLayer(layer.id()) is None:
            project.addMapLayer(layer, False)
            group.addLayer(layer)

    area_ha = _union_area_ha(perimeter_layer, map_crs)
    layout = QgsPrintLayout(project)
    layout.initializeDefaults()
    page = layout.pageCollection().page(0)
    page.setPageSize(QgsLayoutSize(PAGE_W_MM, PAGE_H_MM, Qgis.LayoutUnit.Millimeters))
    layout_name = f"Carta incendio - {name}"
    existing = project.layoutManager().layoutByName(layout_name)
    if existing:
        project.layoutManager().removeLayout(existing)
    layout.setName(layout_name)
    project.layoutManager().addLayout(layout)

    title = f"INCENDIO EN {name.upper()}"
    title_size = 13 if len(title) < 40 else 10
    title_item = _label(layout, title, 8, 5, 187, 10, title_size, True, "#8b0f20")
    title_item.setHAlign(Qt.AlignHCenter)
    subtitle_parts = (province.strip(), f"Inicio: {str(fire_date)[:10]}")
    subtitle = " · ".join(part for part in subtitle_parts if part)
    subtitle_item = _label(layout, subtitle, 8, 15, 187, 7, 8, False, "#333333")
    subtitle_item.setHAlign(Qt.AlignHCenter)

    main_map = QgsLayoutItemMap(layout)
    layout.addLayoutItem(main_map)
    main_map.attemptMove(QgsLayoutPoint(18, 25, Qgis.LayoutUnit.Millimeters))
    main_map.attemptResize(QgsLayoutSize(168, 150, Qgis.LayoutUnit.Millimeters))
    main_map.setCrs(map_crs)
    main_map.setExtent(map_extent)
    main_map.setLayers([places_layer, perimeter_layer, raster])
    main_map.setKeepLayerSet(True)
    main_map.setFrameEnabled(True)

    interval = _nice_grid_interval(map_extent.width())
    grid = QgsLayoutItemMapGrid("Coordenadas UTM", main_map)
    grid.setEnabled(True)
    grid.setCrs(map_crs)
    grid.setIntervalX(interval)
    grid.setIntervalY(interval)
    grid.setAnnotationEnabled(True)
    grid.setAnnotationPrecision(0)
    grid.setAnnotationFormat(QgsLayoutItemMapGrid.AnnotationFormat.CustomFormat)
    decimals = 0 if interval >= 1000 else 1
    grid.setAnnotationExpression(f"format_number(@grid_number / 1000, {decimals})")
    grid.setAnnotationFont(QFont("Noto Sans", 6))
    grid.setAnnotationDisplay(
        QgsLayoutItemMapGrid.DisplayMode.HideAll, QgsLayoutItemMapGrid.BorderSide.Bottom
    )
    grid.setAnnotationDisplay(
        QgsLayoutItemMapGrid.DisplayMode.HideAll, QgsLayoutItemMapGrid.BorderSide.Right
    )
    grid.setFrameStyle(QgsLayoutItemMapGrid.FrameStyle.ExteriorTicks)
    grid.setFrameWidth(1.5)
    grid.setLineSymbol(QgsLineSymbol.createSimple({
        "color": "55,55,55,125", "width": "0.15", "line_style": "solid"
    }))
    main_map.grids().addGrid(grid)
    utm_note = _label(
        layout, f"Coordenadas UTM en kilómetros · {map_crs.authid()}",
        45, 176.5, 115, 4, 4, False, "#444444",
    )
    utm_note.setHAlign(Qt.AlignHCenter)

    scale = QgsLayoutItemScaleBar(layout)
    layout.addLayoutItem(scale)
    scale.setStyle("Single Box")
    scale.setLinkedMap(main_map)
    scale.setUnits(Qgis.DistanceUnit.Kilometers)
    scale.setNumberOfSegments(2)
    scale.setNumberOfSegmentsLeft(0)
    scale.setUnitsPerSegment(max(1, round(map_extent.width() / 5000)))
    scale.setUnitLabel("km")
    scale.applyDefaultSize(Qgis.DistanceUnit.Kilometers)
    scale.attemptMove(QgsLayoutPoint(23, 165, Qgis.LayoutUnit.Millimeters))

    north = QgsLayoutItemPicture(layout)
    layout.addLayoutItem(north)
    north.setPicturePath(str(Path(__file__).with_name("north_arrow.svg")))
    north.attemptMove(QgsLayoutPoint(168, 31, Qgis.LayoutUnit.Millimeters))
    north.attemptResize(QgsLayoutSize(11, 18, Qgis.LayoutUnit.Millimeters))

    # Franja blanca independiente: ningún texto del pie puede tapar la imagen.
    footer_background = QgsLayoutItemShape(layout)
    footer_background.setShapeType(QgsLayoutItemShape.Shape.Rectangle)
    footer_background.setSymbol(QgsFillSymbol.createSimple({
        "color": "255,255,255,255", "outline_color": "255,255,255,0", "outline_width": "0"
    }))
    layout.addLayoutItem(footer_background)
    footer_background.attemptMove(QgsLayoutPoint(0, 179, Qgis.LayoutUnit.Millimeters))
    footer_background.attemptResize(QgsLayoutSize(PAGE_W_MM, 75, Qgis.LayoutUnit.Millimeters))

    legend = _label(
        layout,
        "○  Localidad de referencia     ●  Localidad cercana     ▧  Perímetro utilizado",
        20, 181, 165, 8, 6, False, "#222222",
    )
    legend.setHAlign(Qt.AlignHCenter)

    overview_point = QgsVectorLayer("Point?crs=EPSG:4326", "Ubicación del incendio", "memory")
    main_place = next((f for f in places_layer.getFeatures() if int(f["principal"]) == 1), None)
    if main_place is not None:
        point_feature = QgsFeature()
        point_feature.setGeometry(main_place.geometry())
        overview_point.dataProvider().addFeature(point_feature)
        overview_point.updateExtents()
    overview_point.renderer().setSymbol(QgsMarkerSymbol.createSimple({
        "name": "circle", "color": "190,20,45", "outline_color": "255,255,255",
        "outline_width": "0.5", "size": "3.0",
    }))

    overview = QgsLayoutItemMap(layout)
    layout.addLayoutItem(overview)
    overview.attemptMove(QgsLayoutPoint(12, 201, Qgis.LayoutUnit.Millimeters))
    overview.attemptResize(QgsLayoutSize(54, 38, Qgis.LayoutUnit.Millimeters))
    overview.setCrs(QgsCoordinateReferenceSystem("EPSG:4326"))
    country_extent = country_layer.extent()
    country_extent.grow(max(country_extent.width(), country_extent.height()) * 0.08)
    overview.setExtent(country_extent)
    overview.setLayers([overview_point, country_layer])
    overview.setKeepLayerSet(True)
    overview.setFrameEnabled(True)
    _label(layout, "UBICACIÓN DE REFERENCIA", 12, 194, 54, 6, 6, True, "#222222")

    area_text = f"SUPERFICIE DEL PERÍMETRO QUEMADO: {area_ha:,.1f} ha".replace(",", "X").replace(".", ",").replace("X", ".")
    _label(layout, area_text, 75, 197, 118, 9, 9, True, "#a20f22")
    info = (
        "Sentinel-2 L2A · RGB B12/B11/B4 · resolución 20 m\n"
        f"Imágenes pre: {metadata.get('pre_dates', 's/d')}\n"
        f"Imágenes post: {metadata.get('post_dates', 's/d')}\n"
        f"Método: {metadata.get('method', 'perímetro validado')} · UTM {map_crs.authid()}"
    )
    coverage_text = (
        f"Cobertura válida pre/post: {metadata.get('pre_coverage', 0) * 100:.1f}% / "
        f"{metadata.get('post_coverage', 0) * 100:.1f}%"
    )
    info = info + "\n" + coverage_text
    _label(layout, info, 75, 208, 118, 24, 5, False, "#333333")
    note = (
        "El área se calcula sobre el perímetro disuelto seleccionado. Revisar visualmente la "
        "detección automática o sustituirla por un perímetro oficial antes de publicar."
    )
    _label(layout, note, 75, 234, 118, 10, 4, False, "#555555")
    _label(layout, "Fuentes: Copernicus Sentinel-2 · Earth Search/Element 84 · GISCO · GeoNames",
           12, 247, 181, 5, 4, False, "#777777")

    exporter = QgsLayoutExporter(layout)
    settings = QgsLayoutExporter.ImageExportSettings()
    settings.dpi = 200
    result = exporter.exportToImage(str(output_png), settings)
    if result != QgsLayoutExporter.ExportResult.Success:
        raise RuntimeError(f"QGIS no pudo exportar el PNG (código {result}).")
    return {"png": str(output_png), "area_ha": area_ha, "layout": layout_name, "raster": raster}
