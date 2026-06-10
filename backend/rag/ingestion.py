"""Compat shim — the canonical ingestion lives in backend.modules.documents.service.

Kept so older imports continue to resolve to the new pipeline.
"""

from backend.modules.documents.service import DocumentService

__all__ = ["DocumentService"]
