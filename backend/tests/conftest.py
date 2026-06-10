"""Pytest bootstrap.

Sets environment variables *before* any backend module is imported so the
cached `Settings` singleton observes the test configuration. The pytest test
runner imports this file before collecting test modules, so it is the right
place to fix the import order.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

_workdir = Path(tempfile.mkdtemp(prefix="hr_portal_test_"))
os.environ["HR_ENVIRONMENT"] = "test"
os.environ["HR_DATABASE_URL"] = f"sqlite:///{_workdir / 'test.db'}"
os.environ["HR_FAISS_INDEX_PATH"] = str(_workdir / "faiss")
os.environ["HR_DOCUMENTS_STORAGE_PATH"] = str(_workdir / "documents")
os.environ["HR_SECRET_KEY"] = "test-secret-key-do-not-use-anywhere-real"
os.environ["HR_LLM_PROVIDER"] = "mock"
os.environ["HR_LOG_JSON"] = "false"


import pytest


@pytest.fixture(autouse=True)
def _reset_rate_limits():
    """Reset slowapi storage between tests so per-IP counters don't leak."""

    from backend.auth.router import limiter as auth_limiter
    from backend.modules.chat.router import limiter as chat_limiter

    for limiter in (auth_limiter, chat_limiter):
        try:
            limiter.reset()
        except Exception:
            pass
    yield
