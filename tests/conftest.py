from __future__ import annotations

from pathlib import Path
import pytest

from app.config import Settings
from app.models import CatalogItem
from data.seed_nutrition import MOCK_CATALOG, seed_database


@pytest.fixture()
def temp_settings(tmp_path: Path) -> Settings:
    db_path = tmp_path / "nutrition.db"
    seed_database(db_path)
    return Settings(
        use_mock_mcp=True,
        nutrition_db_path=db_path,
        token_store_path=tmp_path / "oauth.json",
    )


@pytest.fixture()
def mock_catalog() -> list[CatalogItem]:
    return [CatalogItem(**entry) for entry in MOCK_CATALOG]
