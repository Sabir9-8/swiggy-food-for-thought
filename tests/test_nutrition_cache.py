from __future__ import annotations

from pathlib import Path

import pytest

from app.nutrition import NutritionExtractor, parse_pack_or_portion
from data.seed_nutrition import seed_database


@pytest.fixture()
def seeded_db(tmp_path: Path) -> Path:
    db_file = tmp_path / "nutrition_cache_test.db"
    seed_database(db_file, force=True)
    return db_file


def test_pack_and_portion_parser() -> None:
    eggs = parse_pack_or_portion("6 pcs (330 g)")
    assert eggs.unit_count == 6
    assert eggs.total_grams == 330.0
    assert eggs.unit_grams == 55.0

    multi = parse_pack_or_portion("2 x 200 g")
    assert multi.unit_count == 2
    assert multi.total_grams == 400.0

    litre = parse_pack_or_portion("1 L")
    assert litre.total_grams == 1000.0
    assert litre.is_liquid is True


def test_three_tier_extraction_and_sqlite_cache(seeded_db: Path) -> None:
    extractor = NutritionExtractor(db_path=seeded_db)

    # Tier 1a: exact IFCT/INDB reference match scaled to 500g
    oats = extractor.extract("Rolled Oats", "500 g")
    assert oats.source == "ifct_indb_exact"
    assert oats.protein_g == pytest.approx(66.0, abs=0.5)
    assert oats.calories_kcal == pytest.approx(1895.0, abs=1.0)

    # Tier 3: second lookup for same item hits SQLite cache
    oats_cached = extractor.extract("Rolled Oats", "500 g")
    assert oats_cached.source == "cache"
    assert oats_cached.protein_g == oats.protein_g
    assert oats_cached.calories_kcal == oats.calories_kcal

    # Tier 1b: RapidFuzz match on branded/noisy item name
    paneer = extractor.extract("Amul Fresh Malai Paneer Block", "200 g")
    assert paneer.source in {"ifct_indb_fuzzy", "ifct_indb_exact"}
    assert paneer.matched_reference_name == "Paneer (Cottage Cheese)"
    assert paneer.protein_g == pytest.approx(36.6, abs=0.5)

    # Tier 2: Novel dish not in IFCT/INDB falls back to structured JSON estimator
    biryani = extractor.extract(
        "Hyderabadi Chicken Dum Biryani",
        "1 bowl (400 g)",
        description="Spiced basmati rice cooked with chicken pieces",
    )
    assert biryani.source == "structured_fallback"
    assert biryani.calories_kcal > 400
    assert biryani.protein_g > 30

    # Confirm fallback result is also cached on subsequent lookup
    biryani_cached = extractor.extract(
        "Hyderabadi Chicken Dum Biryani",
        "1 bowl (400 g)",
        description="Spiced basmati rice cooked with chicken pieces",
    )
    assert biryani_cached.source == "cache"
    assert biryani_cached.protein_g == biryani.protein_g
