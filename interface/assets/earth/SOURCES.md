# Earth textures of the "Earth from orbit" wallpaper

Both are NASA imagery in the public domain, taken from Wikimedia Commons (2026-11-27) and reduced here:

- `earth_day.jpg` — "Whole world - land and oceans" (NASA Blue Marble, Visible Earth): the 24000 x 12000 original reduced to
  8192 x 4096, JPEG 84.
  https://commons.wikimedia.org/wiki/File:Whole_world_-_land_and_oceans_12000.jpg
- `earth_night.jpg` — "The Earth at Night" (NASA Earth Observatory, Black Marble): its 3840 x 1920 rendition, JPEG 84.
  https://commons.wikimedia.org/wiki/File:The_earth_at_night.jpg
- `earth_tile.jpg` — the 320 x 140 thumbnail of the wallpaper picker: a view of the wallpaper as the shader renders it
  from the two textures above (no other source).

The clouds are drawn by the shader (interface/js/components/earth_wallpaper.js), not from a picture.
