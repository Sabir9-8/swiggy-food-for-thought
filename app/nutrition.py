"""3-tier description-to-macro nutrition resolution with SQLite cache.

Tier 0: Unit & marketing-noise stripping (g, kg, ml, l, pcs/eggs).
Tier 1: SQLite reference_foods (IFCT/INDB) via rapidfuzz match (score >= 80).
Tier 2: Structured JSON LLM fallback (if LLM_API_KEY configured) or deterministic heuristic.
Tier 3: SQLite nutrition_cache for instant repeat lookups.
"""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
from app.sqlite_utils import connect_sqlite

try:
    from rapidfuzz import fuzz, process
except ImportError:  # pragma: no cover - fallback if rapidfuzz absent
    fuzz = None
    process = None

from app.config import Settings, get_settings
from app.taxonomy import count_egg_units, extract_weight_grams
from data.seed_nutrition import seed_database

_NOISE_REGEX = re.compile(
    r"\b(?:fresh|fresho|premium|organic|natural|classic|healthy|tasty|pack|pouch|bottle|jar|combo|offer|value|saver|best|grade|farm|royal|super|rich|pure|indian)\b",
    re.IGNORECASE,
)


@dataclass(slots=True)
class NutritionEstimate:
    protein_g: float
    calories_kcal: float
    carbs_g: float
    fat_g: float
    source: str
    pack_grams: float


def normalize_product_name(name: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9\s]", " ", name or "")
    cleaned = _NOISE_REGEX.sub(" ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip().lower()
    return cleaned or (name or "").strip().lower()


def _parse_pack_grams(name: str, pack_size_text: str, grams_per_unit: float = 100.0) -> float:
    grams = extract_weight_grams(pack_size_text)
    if grams <= 0:
        grams = extract_weight_grams(name)
    if grams > 0:
        return grams

    egg_count = count_egg_units(name, pack_size_text)
    if egg_count > 0:
        return float(egg_count) * 50.0

    m_pcs = re.search(r"\b(\d{1,3})\s*(?:pcs?|pieces?|nos?|sachets?|units?)\b", f"{name} {pack_size_text}", re.IGNORECASE)
    if m_pcs:
        return float(int(m_pcs.group(1))) * grams_per_unit
    return 100.0


class NutritionResolver:
    """Resolve raw SKU names & pack sizes into per-pack macros."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self.db_path: Path = self.settings.nutrition_db_path
        if not self.db_path.exists():
            seed_database(self.db_path)

    def _connect(self) -> sqlite3.Connection:
        return connect_sqlite(self.db_path, row_factory=sqlite3.Row)

    def _cache_key(self, norm_name: str, pack_size: str) -> str:
        return f"{norm_name}||{pack_size.strip().lower()}"

    def _lookup_cache(self, cache_key: str) -> NutritionEstimate | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT protein_g, calories_kcal, carbs_g, fat_g, source FROM nutrition_cache WHERE cache_key = ?",
                (cache_key,),
            ).fetchone()
        if not row:
            return None
        return NutritionEstimate(
            protein_g=float(row["protein_g"]),
            calories_kcal=float(row["calories_kcal"]),
            carbs_g=float(row["carbs_g"]),
            fat_g=float(row["fat_g"]),
            source=f"cache:{row['source']}",
            pack_grams=0.0,
        )

    def _store_cache(self, cache_key: str, name: str, pack_size: str, est: NutritionEstimate) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO nutrition_cache (cache_key, name, pack_size, protein_g, calories_kcal, carbs_g, fat_g, source)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(cache_key) DO UPDATE SET
                    protein_g = excluded.protein_g,
                    calories_kcal = excluded.calories_kcal,
                    carbs_g = excluded.carbs_g,
                    fat_g = excluded.fat_g,
                    source = excluded.source,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (
                    cache_key,
                    name,
                    pack_size,
                    round(est.protein_g, 2),
                    round(est.calories_kcal, 2),
                    round(est.carbs_g, 2),
                    round(est.fat_g, 2),
                    est.source,
                ),
            )
            conn.commit()

    def _tier1_reference_match(self, norm_name: str, raw_name: str, pack_size: str) -> NutritionEstimate | None:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM reference_foods").fetchall()

        if not rows:
            return None

        candidates: list[tuple[str, sqlite3.Row]] = []
        for row in rows:
            candidates.append((row["canonical_name"].lower(), row))
            for alias in json.loads(row["aliases_json"]):
                candidates.append((str(alias).lower(), row))

        best_row: sqlite3.Row | None = None
        best_score = 0.0

        if process is not None and fuzz is not None:
            names = [c[0] for c in candidates]
            match = process.extractOne(norm_name, names, scorer=fuzz.WRatio)
            if match:
                _, score, idx = match
                best_score = float(score)
                best_row = candidates[idx][1]
        else:  # pragma: no cover
            for cand_name, row in candidates:
                if cand_name in norm_name or norm_name in cand_name:
                    best_score = 90.0
                    best_row = row
                    break

        if best_row is None or best_score < 80.0:
            return None

        pack_grams = _parse_pack_grams(raw_name, pack_size, float(best_row["grams_per_unit"]))
        scale = pack_grams / 100.0
        return NutritionEstimate(
            protein_g=round(float(best_row["protein_per_100g"]) * scale, 1),
            calories_kcal=round(float(best_row["calories_per_100g"]) * scale, 1),
            carbs_g=round(float(best_row["carbs_per_100g"]) * scale, 1),
            fat_g=round(float(best_row["fat_per_100g"]) * scale, 1),
            source=f"reference_db:{best_row['source']}",
            pack_grams=pack_grams,
        )

    def _tier2_heuristic(self, norm_name: str, raw_name: str, pack_size: str) -> NutritionEstimate:
        pack_grams = _parse_pack_grams(raw_name, pack_size, 100.0)
        scale = pack_grams / 100.0

        if any(k in norm_name for k in ("bowl", "thali", "meal", "khichdi", "biryani", "wrap")):
            # Restaurant meal heuristic (per dish, not scaled heavily)
            p, c, carb, fat = 18.0, 480.0, 58.0, 16.0
            if "chicken" in norm_name or "fish" in norm_name:
                p, c = 32.0, 540.0
            elif "paneer" in norm_name or "tofu" in norm_name:
                p, c = 24.0, 520.0
            elif "egg" in norm_name:
                p, c = 20.0, 380.0
            return NutritionEstimate(p, c, carb, fat, "approx:heuristic_meal", max(pack_grams, 300.0))

        # Branded grocery heuristic per 100g
        if "protein" in norm_name or "bar" in norm_name:
            p100, c100, carb100, fat100 = 20.0, 360.0, 40.0, 10.0
        elif "milk" in norm_name or "curd" in norm_name or "lassi" in norm_name:
            p100, c100, carb100, fat100 = 3.5, 65.0, 5.5, 3.0
        elif "dal" in norm_name or "chana" in norm_name or "rajma" in norm_name:
            p100, c100, carb100, fat100 = 22.0, 350.0, 60.0, 2.0
        else:
            p100, c100, carb100, fat100 = 6.0, 200.0, 30.0, 6.0

        return NutritionEstimate(
            protein_g=round(p100 * scale, 1),
            calories_kcal=round(c100 * scale, 1),
            carbs_g=round(carb100 * scale, 1),
            fat_g=round(fat100 * scale, 1),
            source="approx:heuristic",
            pack_grams=pack_grams,
        )

    def _tier2_llm_sync(self, raw_name: str, pack_size: str) -> NutritionEstimate | None:
        if not (self.settings.llm_api_key and self.settings.llm_api_url):
            return None
        try:
            prompt = (
                f"Estimate total nutrition JSON for '{raw_name}' ({pack_size}). "
                "Return strict JSON with keys: protein_g, calories_kcal, carbs_g, fat_g."
            )
            payload: dict[str, Any] = {
                "model": self.settings.llm_model or "gpt-4o-mini",
                "messages": [{"role": "user", "content": prompt}],
                "temperature": 0.0,
            }
            resp = httpx.post(
                self.settings.llm_api_url,
                headers={"Authorization": f"Bearer {self.settings.llm_api_key}"},
                json=payload,
                timeout=8.0,
            )
            resp.raise_for_status()
            content = resp.json()["choices"][0]["message"]["content"]
            parsed = json.loads(content)
            return NutritionEstimate(
                protein_g=float(parsed["protein_g"]),
                calories_kcal=float(parsed["calories_kcal"]),
                carbs_g=float(parsed["carbs_g"]),
                fat_g=float(parsed["fat_g"]),
                source="llm_fallback",
                pack_grams=_parse_pack_grams(raw_name, pack_size),
            )
        except Exception:
            return None

    def resolve(self, name: str, pack_size_text: str = "") -> NutritionEstimate:
        norm_name = normalize_product_name(name)
        cache_key = self._cache_key(norm_name, pack_size_text)

        cached = self._lookup_cache(cache_key)
        if cached is not None:
            cached.pack_grams = _parse_pack_grams(name, pack_size_text)
            return cached

        est = self._tier1_reference_match(norm_name, name, pack_size_text)
        if est is None:
            est = self._tier2_llm_sync(name, pack_size_text) or self._tier2_heuristic(
                norm_name, name, pack_size_text
            )

        self._store_cache(cache_key, name, pack_size_text, est)
        return est
