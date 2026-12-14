"""SQLite repository for local body measurements (cm / %), aligned with openGym keys."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

from app.storage.db import open_db
from app.storage.metrics_repo import ensure_user

# Keys aligned with openGym `get_measurements` schema for seamless interoperability.
MEASUREMENT_LABELS_VN: dict[str, str] = {
    "neck": "Cổ",
    "shoulders": "Vai",
    "chest": "Ngực",
    "waist": "Eo",
    "hips": "Hông",
    "abdomen": "Bụng",
    "upperArmLeft": "Bắp tay trái",
    "upperArmRight": "Bắp tay phải",
    "forearmLeft": "Cẳng tay trái",
    "forearmRight": "Cẳng tay phải",
    "wristLeft": "Cổ tay trái",
    "wristRight": "Cổ tay phải",
    "thighLeft": "Đùi trái",
    "thighRight": "Đùi phải",
    "calfLeft": "Bắp chân trái",
    "calfRight": "Bắp chân phải",
    "ankleLeft": "Cổ chân trái",
    "ankleRight": "Cổ chân phải",
    "bodyFat": "Mỡ cơ thể (%)",
}


@dataclass(frozen=True)
class BodyMeasurementRecord:
    """Single day's body measurement entry stored in SQLite."""

    id: int
    user_id: int
    measured_date: date
    values: dict[str, float]
    notes: str | None
    created_at: str


def normalize_measurement_values(raw: dict[str, object]) -> dict[str, float]:
    """Validate and round numeric measurement entries (cm or %)."""
    cleaned: dict[str, float] = {}
    for key, val in raw.items():
        if val is None or isinstance(val, bool):
            continue
        try:
            num = float(val)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            continue
        if 1.0 <= num <= 300.0:
            cleaned[str(key).strip()] = round(num, 2)
    return cleaned


async def upsert_body_measurements(
    db_path: Path,
    *,
    user_id: int,
    measured_date: date,
    values: dict[str, float],
    notes: str | None = None,
) -> dict[str, float]:
    """Merge and persist body measurements for user_id on measured_date."""
    await ensure_user(db_path, user_id=user_id)
    cleaned = normalize_measurement_values(dict(values))
    if not cleaned:
        raise ValueError("Không có chỉ số đo hợp lệ để lưu (giá trị cần từ 1–300).")

    day_str = measured_date.isoformat()
    now_iso = datetime.now(UTC).isoformat()

    async with open_db(db_path) as conn:
        async with conn.execute(
            """
            SELECT measurements_json, notes
            FROM body_measurements
            WHERE user_id = ? AND measured_date = ?;
            """,
            (user_id, day_str),
        ) as cursor:
            row = await cursor.fetchone()

        merged: dict[str, float] = {}
        final_notes = notes
        if row is not None:
            existing = json.loads(str(row["measurements_json"]))
            if isinstance(existing, dict):
                merged.update({str(k): float(v) for k, v in existing.items()})
            if final_notes is None and row["notes"] is not None:
                final_notes = str(row["notes"])

        merged.update(cleaned)
        payload = json.dumps(merged, ensure_ascii=False)

        await conn.execute(
            """
            INSERT INTO body_measurements (
                user_id, measured_date, measurements_json, notes, created_at
            )
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(user_id, measured_date) DO UPDATE SET
                measurements_json = excluded.measurements_json,
                notes = excluded.notes,
                created_at = excluded.created_at;
            """,
            (user_id, day_str, payload, final_notes, now_iso),
        )
        await conn.commit()

    return merged


async def list_body_measurements(
    db_path: Path,
    *,
    user_id: int,
    limit: int = 10,
) -> list[BodyMeasurementRecord]:
    """List recent body measurement records newest first."""
    async with open_db(db_path) as conn:
        async with conn.execute(
            """
            SELECT id, user_id, measured_date, measurements_json, notes, created_at
            FROM body_measurements
            WHERE user_id = ?
            ORDER BY measured_date DESC
            LIMIT ?;
            """,
            (user_id, limit),
        ) as cursor:
            rows = await cursor.fetchall()
            return [
                BodyMeasurementRecord(
                    id=int(r["id"]),
                    user_id=int(r["user_id"]),
                    measured_date=date.fromisoformat(str(r["measured_date"])),
                    values={
                        str(k): float(v)
                        for k, v in json.loads(str(r["measurements_json"])).items()
                    },
                    notes=str(r["notes"]) if r["notes"] is not None else None,
                    created_at=str(r["created_at"]),
                )
                for r in rows
            ]


async def get_latest_measurements(db_path: Path, *, user_id: int) -> dict[str, float]:
    """Return the latest recorded value for each body measurement key."""
    records = await list_body_measurements(db_path, user_id=user_id, limit=20)
    latest: dict[str, float] = {}
    for rec in records:
        for key, val in rec.values.items():
            if key not in latest:
                latest[key] = val
    return latest
