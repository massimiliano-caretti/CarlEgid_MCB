"""
Geographic files read and written with the standard library + Pillow (no GDAL, no pyproj, no map tiles).

  model.py      GeoData: features (GeoJSON geometries + properties), tracks (points with time / elevation / sensors)
  measure.py    haversine lengths, elevation gain / loss, durations, moving time, bounding boxes, areas
  geojson.py    GeoJSON read / write (tracks as lines with coordinateProperties.times)
  gpx.py        GPX 1.0 / 1.1 read, GPX 1.1 write (Garmin TrackPointExtension: heart rate, cadence; power)
  kml.py        KML / KMZ read / write (Placemarks, Polygons, MultiGeometry, gx:Track)
  shapefile.py  ESRI Shapefile .shp / .shx / .dbf / .prj / .cpg read / write
  fit.py        a pure parser of the Garmin FIT protocol (definitions, data, compressed timestamps, developer
                fields skipped, CRC check, scale / offset / units of the common fields)
  sport.py      FIT and TCX activities: summary (distance, time, pace, heart rate, power, laps), charts, TCX writer
  render.py     map preview PNG (plain equirectangular projection) and line charts PNG
  files.py      read_geo / write_geo / from_spec / describe: the entry points of the tools

The tool layer is engine/tools/formats/geodata.py (create_geo_file, convert_geo_file, and the reading used by inspect_file
and summarize_document).
"""

from engine.formats.geodata.files import GEO_SUFFIXES, is_geo_file
from engine.formats.geodata.model import GeoError

__all__ = ["GEO_SUFFIXES", "GeoError", "is_geo_file"]
