"""Shared limits and namespace-free XML helpers of the social-science formats."""

from __future__ import annotations




MAX_SEGMENTS = 30
MAX_NODES_PATHS = 5000             # betweenness / closeness are skipped above this (say so; igraph does it)


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _children(element, name: str):
    return [child for child in element if _local(child.tag) == name]


def _iter(element, name: str):
    return [child for child in element.iter() if _local(child.tag) == name]
