"""Meal estimate model and SQLite repository for the `meals` table (ADR-005)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

from pydantic import BaseModel, Field

from app.storage.db import open_db
from app.storage.metrics_repo import ensure_user


class MealEstimate(BaseModel):
    """Estimated nutrition breakdown from a meal photo (always labeled as an estimate)."""

    dishes: list[str] = Field(min_length=1, max_length=10)
    portion_summary: str = Field(min_length=1, max_length=200)
    kcal_min: int = Field(ge=0, le=5000)
    kcal_max: int = Field(ge=0, le=5000)
    protein_g: float = Field(ge=0.0, le=300.0)
    notes: str = Field(default="", max_length=300)

    @property
    def midpoint_kcal(self) -> int:
        return int(round((self.kcal_min + self.kcal_max) / 2.0))


@dataclass(frozen=True)
class LoggedMeal:
    """Meal record stored in SQLite `meals` table."""

    id: int
    user_id: int
    logged_at: str
    description: str
    estimated_kcal: int | None
    protein_g: float | None
    notes: str | None


async def save_meal(
    db_path: Path,
    *,
    user_id: int,
    estimate: MealEstimate,
    logged_at: datetime | None = None,
) -> int:
    """Persist a meal estimate into SQLite `meals` and return the inserted row id."""
    await ensure_user(db_path, user_id=user_id)
    ts = (logged_at or datetime.now(UTC)).isoformat()
    desc = ", ".join(estimate.dishes)
    async with open_db(db_path) as conn:
        cursor = await conn.execute(
            """
            INSERT INTO meals (
                user_id, logged_at, description, estimated_kcal, protein_g, notes, raw_json
            )
            VALUES (?, ?, ?, ?, ?, ?, ?);
            """,
            (
                user_id,
                ts,
                desc,
                estimate.midpoint_kcal,
                round(estimate.protein_g, 1),
                estimate.notes,
                estimate.model_dump_json(),
            ),
        )
        await conn.commit()
        return int(cursor.lastrowid or 0)


async def list_meals_for_day(
    db_path: Path,
    *,
    user_id: int,
    day: date,
) -> list[LoggedMeal]:
    """List meals logged on `day` (matched by ISO date prefix on logged_at)."""
    prefix = f"{day.isoformat()}%"
    async with open_db(db_path) as conn:
        async with conn.execute(
            """
            SELECT id, user_id, logged_at, description, estimated_kcal, protein_g, notes
            FROM meals
            WHERE user_id = ? AND logged_at LIKE ?
            ORDER BY logged_at ASC;
            """,
            (user_id, prefix),
        ) as cursor:
            rows = await cursor.fetchall()
            return [
                LoggedMeal(
                    id=int(r["id"]),
                    user_id=int(r["user_id"]),
                    logged_at=str(r["logged_at"]),
                    description=str(r["description"]),
                    estimated_kcal=int(r["estimated_kcal"])
                    if r["estimated_kcal"] is not None
                    else None,
                    protein_g=float(r["protein_g"]) if r["protein_g"] is not None else None,
                    notes=str(r["notes"]) if r["notes"] is not None else None,
                )
                for r in rows
            ]
