"""
The model's artifact tools (docs/ARTIFACTS.md §6; engine/assistant/artifacts), one per file, in the canonical tool
model:

    artifact_publish    creates an artifact, or a new version of one (by id), with its files: the url and the version
    artifact_read       an artifact's record, its versions and files, and the text of one file
    artifact_list       the user's artifacts (scope, kind, words)
    artifact_data       an artifact's shared database (collections / get / list / query / set / update / delete / batch)
    artifact_comments   an artifact's comment threads: read them, answer one

Keyword tools (engine/agents/tool_choice/tool_selector/keywords.py): offered when the request names an artifact, a
page or a dashboard. Each acts on the turn's own user's artifacts only. Deleting is never a model tool: only the user
deletes, from the interface. artifact_data / artifact_comments check, like a viewer's page, that the
artifact declared the capability.
Schemas and annotations: schemas.py; shared helpers: common.py.
"""
