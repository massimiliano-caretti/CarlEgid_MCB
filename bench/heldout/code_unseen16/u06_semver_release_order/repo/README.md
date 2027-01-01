# relnotes

Builds CHANGELOG.md from a tag list (`git tag > tags.txt`) and one notes file per tag in `notes/`.

    python -m relnotes latest tags.txt [--pre]
    python -m relnotes changelog tags.txt notes/ > CHANGELOG.md
