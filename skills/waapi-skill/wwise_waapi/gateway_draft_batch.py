"""Public row and field limits for existing object batches."""

from __future__ import annotations



OBJECT_SET_BUSINESS_BATCH_MAX_ROWS = 8


OBJECT_SET_BATCH_FIELD_SELECTION_RULE = (
    "Use a disclosed fixed business field or copy a selected field handle discovered "
    "for this exact row object. Meanings are discovery inputs, not mutation fields."
)
