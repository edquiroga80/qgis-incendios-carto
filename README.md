# 🔥 Cartografía de Incendios Sentinel-2 — QGIS

[![QGIS](https://img.shields.io/badge/QGIS-3.28%2B-589632?logo=qgis&logoColor=white)](https://qgis.org)
[![Licencia](https://img.shields.io/badge/licencia-MIT-6A3FA0)](LICENSE)
[![Versión](https://img.shields.io/badge/versión-1.0.6-8B3FD9)](metadata.txt)
[![GIS Dev Academy](https://img.shields.io/badge/GIS%20Dev-Academy-CC1100)](https://gisdev.ar)

Plugin **gratuito** de [GIS Dev Academy](https://gisdev.ar) para QGIS 3.28 o superior.
Detecta y permite revisar perímetros quemados con **Sentinel-2** (dNBR) y exporta
**cartas PNG verticales 4:5** listas para informe, a partir de una capa puntual
(SHP, GeoJSON o GeoPackage).

> No requiere Google Earth Engine ni claves API. Solo conexión a Internet para
> consultar Earth Search y leer los COG públicos de Sentinel-2.

---

## 📦 Instalación

### Opción A — Repositorio GIS Dev (recomendada, con updates automáticos)

1. En QGIS: **Complementos → Administrar e instalar complementos → Configuración**.
2. En **Repositorios de complementos**, click en **Agregar…**
3. Pegá la URL del repositorio de GIS Dev y aceptá.
4. Volvé a **Todos**, buscá *Cartografía de Incendios* e instalá.

Cuando publiquemos una versión nueva, QGIS te avisa solo. 🎉

### Opción B — Instalar desde ZIP (manual)

1. Descargá el ZIP desde la sección [Releases](../../releases).
2. En QGIS: **Complementos → Administrar e instalar → Instalar a partir de ZIP**.
3. Seleccioná el archivo y confirmá.

---

## 🛰️ Flujo de trabajo

1. Cargá una capa puntual y seleccioná la entidad del incendio.
2. Elegí o escribí el nombre y la fecha de inicio.
3. Ajustá extensión, nubosidad, sensibilidad y relación del punto con el fuego.
4. **Detectar y revisar**.
5. Revisá el compuesto B12/B11/B4, el dNBR y el perímetro editable.
6. Editá el GeoPackage generado o seleccioná una capa de perímetro oficial.
7. **Generar PNG**.

El área se calcula en la proyección UTM local sobre la unión de las geometrías
seleccionadas. La detección automática es una **ayuda de delineación, no un
perímetro oficial**: el paso de revisión existe para que no se publiquen cambios
agrícolas o fenológicos como superficie quemada.

---

## 🗺️ Qué genera

Para cada incendio:

- Compuesto Sentinel-2 B12/B11/B4
- Raster diagnóstico dNBR
- GeoPackage de perímetro editable
- PNG 4:5 con cuadrícula UTM, escala, norte, localidades y mapa del país
- Diseño de impresión guardado dentro del proyecto QGIS

**Fuentes:** Copernicus Sentinel-2 L2A (Earth Search de Element 84), límites
GISCO/Eurostat y localidades GeoNames.

---

## ⚙️ Requisitos

- QGIS **3.28 o superior** (aporta GDAL, NumPy y PyQt)
- Conexión a Internet
- No requiere GEE ni claves API

---

## 🧩 Otros productos GIS Dev

Este plugin es parte de la línea **Soluciones** de GIS Dev Academy. Conocé el
resto en **[gisdev.ar/soluciones](https://gisdev.ar/soluciones)**.

## 📄 Licencia

MIT © 2026 GIS Dev Academy — Eduardo Quiroga. Ver [LICENSE](LICENSE).

## 🙋 Soporte

Reportá problemas en [Issues](../../issues) o escribí a **soporte@gisdev.ar**.
