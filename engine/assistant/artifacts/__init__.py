"""
Artifacts ("Artefatti", docs/ARTIFACTS.md): pages the assistant or the user makes once and then keeps, opens, updates,
shares and uses outside any single chat.

  store.py     ArtifactStore: the tables of migration step 14, content-addressed blobs, versions, pins, assets, limits
  serving.py   the Content-Security-Policy and headers of a served page, Markdown -> HTML, path resolution
  service.py   the operations the routes (engine/api/routes/files/artifacts.py) and the tools (engine/tools/artifacts)
               share, and the small API the runtime capabilities (ART-C) call: get, can_view, capabilities, add_asset
  rendering.py the kinds' renderer at each publish and their exports (kinds/: document, slides, dashboard, design,
               react, mermaid, svg, code)
  runtime/     the capabilities a page declares: storage, db, viewer, ask, files, comments, page publish (migration 15)
"""
