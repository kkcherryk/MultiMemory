"""Importing this package registers every table with Base.metadata."""

from app.models.registry import EMBEDDING_DIMENSIONS, Entity, Predicate

__all__ = ["EMBEDDING_DIMENSIONS", "Entity", "Predicate"]
