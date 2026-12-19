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

    multi_liquid = parse_pack_or_portion("4x250ml")
    assert multi_liquid.unit_count == 4
    assert multi_liquid.total_grams == 1000.0
    assert multi_liquid.is_liquid is True

    kg_pack = parse_pack_or_portion("1.5 kg")
    assert kg_pack.total_grams == 1500.0
    assert kg_pack.is_liquid is False

    litre = parse_pack_or_portion("1 L")
    assert litre.total_grams == 1000.0
    assert litre.is_liquid is True

    egg_count_only = parse_pack_or_portion("12 eggs")
    assert egg_count_only.unit_count == 12
    assert egg_count_only.total_grams is None


def test_three_tier_extraction_and_sqlite_cache(seeded_db: Path) -> None:
    extractor = NutritionExtractor(db_path=seeded_db)

    # Tier 1a: exact IFCT/INDB reference match scaled to 500g
    oats = extractor.extract("Rolled Oats", "500 g")
    assert oats.source == "ifct_indb_exact"
    assert oats.protein_g == pytest.approx(66.0, abs=0.5)
    assert oats.calories_kcal == pytest.approx(1895.0, abs=1.0)

    # Tier 3: second lookup (even across a fresh NutritionExtractor instance) hits SQLite cache
    fresh_extractor = NutritionExtractor(db_path=seeded_db)
    oats_cached = fresh_extractor.extract("Rolled Oats", "500 g")
    assert oats_cached.source == "cache"
    assert oats_cached.protein_g == oats.protein_g
    assert oats_cached.calories_kcal == oats.calories_kcal

    # Egg count-only scales by default serving weight (12 * 55g = 660g -> ~83.2g protein)
    eggs_12 = extractor.extract("Whole Egg", "12 eggs")
    assert eggs_12.source in {"ifct_indb_exact", "ifct_indb_fuzzy"}
    assert eggs_12.parsed_weight_g == pytest.approx(660.0, abs=1.0)
    assert eggs_12.protein_g == pytest.approx(83.2, abs=1.0)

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

    # Unknown snack pack with zero IFCT overlap uses structured fallback & caches
    mystery_bar = extractor.extract(
        "Midnight Berry Crunch Energy Bar",
        "2 x 45 g",
        description="Crunchy roasted snack bar",
    )
    assert mystery_bar.source == "structured_fallback"
    assert mystery_bar.parsed_weight_g == 90.0

    # Confirm fallback results are cached on subsequent lookup
    biryani_cached = extractor.extract(
        "Hyderabadi Chicken Dum Biryani",
        "1 bowl (400 g)",
        description="Spiced basmati rice cooked with chicken pieces",
    )
    assert biryani_cached.source == "cache"
    assert biryani_cached.protein_g == biryani.protein_g


def test_nutrition_cache_ttl_auto_expiry_and_deletion(tmp_path: Path) -> None:
    """Expired nutrition_cache rows are automatically deleted after TTL elapses."""
    import sqlite3
    import time

    db_file = tmp_path / "nutrition_ttl.db"
    seed_database(db_file, force=True)
    extractor = NutritionExtractor(db_file, cache_ttl_seconds=0.05)

    first = extractor.extract(
        "Midnight Berry Crunch Energy Bar",
        "2 x 45 g",
        description="Crunchy roasted snack bar",
    )
    assert first.source == "structured_fallback"

    second = extractor.extract(
        "Midnight Berry Crunch Energy Bar",
        "2 x 45 g",
        description="Crunchy roasted snack bar",
    )
    assert second.source == "cache"

    time.sleep(0.08)

    # Explicit purge deletes expired rows from SQLite automatically
    purged = extractor.purge_expired_cache()
    assert purged >= 1

    with sqlite3.connect(db_file) as conn:
        remaining = conn.execute("SELECT COUNT(*) FROM nutrition_cache").fetchone()[0]
    assert remaining == 0

    # Re-extracting produces fresh calculation rather than stale cache
    third = extractor.extract(
        "Midnight Berry Crunch Energy Bar",
        "2 x 45 g",
        description="Crunchy roasted snack bar",
    )
    assert third.source == "structured_fallback"


def test_real_swiggy_oats_and_declared_protein_claims(tmp_path: Path) -> None:
    """Verify 'Whey Protein Added' oats don't mis-match pure Whey Powder (380g) and honor explicit macro tags."""
    from app.nutrition import parse_pack_or_portion

    db_file = tmp_path / "claims.db"
    seed_database(db_file, force=True)
    extractor = NutritionExtractor(db_file)

    # Bug regression: Sundrop Oats 27% Protein Whey Protein Added (500 g) -> 135g protein, not 380g
    oats = extractor.extract(
        "Sundrop Heart High Protein Oats 27% Protein Zero Sugar Added Whey Protein Added Chocolate",
        "500 g",
    )
    assert oats.protein_g == pytest.approx(135.0, abs=0.5)
    assert oats.matched_reference_name == "Rolled Oats"

    # Swiggy Food declared protein claim on dish name
    sandwich = extractor.extract(
        "Overload Chicken Mighty Sandwich [44g Protein]",
        "1 portion (260 g)",
    )
    assert sandwich.protein_g == pytest.approx(44.0, abs=0.5)

    # Pack-of-N and unitless ml/Ltr pack parsing
    pack_6 = parse_pack_or_portion("Pack of 6 (600ml)")
    assert pack_6.unit_count == 6
    assert pack_6.total_grams == pytest.approx(600.0)
    assert pack_6.unit_grams == pytest.approx(100.0)

    ltr_1 = parse_pack_or_portion("1 Ltr")
    assert ltr_1.total_grams == pytest.approx(1000.0)
    assert ltr_1.is_liquid is True

    # Reverse multipack syntax ("38 g x 2", "38 g x 4")
    rev_2 = parse_pack_or_portion("38 g x 2")
    assert rev_2.unit_count == 2
    assert rev_2.total_grams == pytest.approx(76.0)

    # Dry oats pack with "13g High Protein" shouldn't collapse 460g pouch to 13g total
    dry_oats = extractor.extract(
        "Saffola Instant Rolled Oats - 13g High Protein, 10g High Fibre",
        "460 g",
    )
    assert dry_oats.protein_g > 50.0

    # Protein shake must NEVER match Grilled Chicken Protein Bowl (45.6g)
    shake = extractor.extract("Raw Choco Mint Protein Shake 198ml", "1 portion")
    assert shake.matched_reference_name != "Grilled Chicken Protein Bowl"
    assert 15.0 <= shake.protein_g <= 25.0
    assert 120.0 <= shake.calories_kcal <= 220.0

    # Fat spread must match fat macros (~0.5g P, ~720 kcal/100g)
    spread = extractor.extract("Delicious Fat Spread", "100 g")
    assert spread.protein_g <= 1.5
    assert spread.calories_kcal >= 650.0

    # Chicken Drumstick 2 Pieces shouldn't inflate to 500g / 122g protein
    drum = extractor.extract("Meat Window Chicken Drumstick", "2 Pieces")
    assert 28.0 <= drum.protein_g <= 45.0
    assert drum.parsed_weight_g == pytest.approx(180.0, abs=10.0)


def test_oil_calorie_sanity_bounds_and_stale_cache_invalidation(seeded_db: Path) -> None:
    """Per-100g/100ml sanity caps prevent 500ml cooking oil from returning >4500 kcal
    and auto-invalidate/recompute stale 13,260 kcal cache anomalies."""
    import sqlite3
    import time

    extractor = NutritionExtractor(db_path=seeded_db)
    cache_key = "v3|fortune sunlite refined sunflower oil|500 ml"
    with sqlite3.connect(seeded_db) as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO nutrition_cache (
                cache_key, item_name, pack_or_portion,
                calories_kcal, protein_g, carbs_g, fat_g, fiber_g,
                source, confidence, matched_reference_name,
                parsed_weight_g, parsed_count, cached_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                cache_key,
                "Fortune Sunlite Refined Sunflower Oil",
                "500 ml",
                13260.0,
                0.0,
                0.0,
                1500.0,
                0.0,
                "ifct_indb_fuzzy",
                0.9,
                "Cooking Oil",
                1500.0,
                None,
                time.time(),
            ),
        )
        conn.commit()

    oil = extractor.extract(
        "Fortune Sunlite Refined Sunflower Oil",
        "500 ml",
        description="Refined oil pouch. Also available in 3 x 500 ml family pack.",
    )
    assert oil.source != "cache"
    assert oil.parsed_weight_g == pytest.approx(500.0, abs=1.0)
    assert oil.calories_kcal <= 4500.0
    assert oil.calories_kcal == pytest.approx(4420.0, abs=5.0)
    assert oil.protein_g <= 10.0

    # Clean value is now cached safely
    oil_cached = extractor.extract("Fortune Sunlite Refined Sunflower Oil", "500 ml")
    assert oil_cached.source == "cache"
    assert oil_cached.calories_kcal <= 4500.0


def test_pizza_and_regular_curd_nutrition_accuracy(seeded_db: Path) -> None:
    """Pizza must not fuzzy-match raw paneer, and regular curd must not inflate to Greek Yogurt or Toned Milk."""
    extractor = NutritionExtractor(db_path=seeded_db)

    pizza = extractor.extract("Peppy Paneer Cheese Burst", "1 regular", description="Domino's Pizza")
    assert pizza.matched_reference_name != "Paneer (Cottage Cheese)"
    assert pizza.calories_kcal >= 600.0

    curd = extractor.extract("Nandini Curd", "500 g")
    assert curd.matched_reference_name == "Curd / Dahi (Regular)"
    assert 14.0 <= curd.protein_g <= 20.0

    noice_curd = extractor.extract("NOICE Homestyle Creamy Curd", "350 g")
    assert noice_curd.matched_reference_name == "Curd / Dahi (Regular)"
    assert 10.0 <= noice_curd.protein_g <= 14.0





