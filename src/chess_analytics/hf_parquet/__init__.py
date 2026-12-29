"""Metadata loader for the pinned Lichess standard rated games dataset.

We trust the publisher's conversion without legal-move replay. The Parquet scan
never decodes movetext. Swiss games are rated regardless of the Event prefix.
Version 1 metadata fingerprints are not comparable with PGN fingerprints.
"""

from .loader import ConflictError, load, validate
from .monthly import load_months
from .remote import Remote
from .source import MAPPING_VERSION, shard_entry, verify_source

__all__ = [
    "MAPPING_VERSION",
    "ConflictError",
    "Remote",
    "load",
    "load_months",
    "shard_entry",
    "validate",
    "verify_source",
]
