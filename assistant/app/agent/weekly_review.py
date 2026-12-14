"""Weekly review aggregator, planner-bounded validator, and ADR-004 routine proposer (Phase 9)."""

from __future__ import annotations

import html
import json
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from statistics import mean
from typing import Any, Literal

import structlog
from google.genai import types
from pydantic import BaseModel, Field, ValidationError

from app.agent.client import GeminiClientProtocol, GeminiError
from app.agent.context_card import load_system_prompt
from app.agent.orchestrator import _format_write_preview
from app.integrations.opengym_mcp import OpenGymClient, OpenGymError
from app.planner.models import WeeklyRunPlan
from app.planner.running import plan_weekly_running
from app.storage.agent_repo import PendingActionRecord, create_pending_action
from app.storage.metrics_repo import list_daily_metrics, list_run_activities
from app.storage.plan_repo import get_checklist_completion_stats, save_weekly_review
from app.storage.profile_models import UserProfile
from app.storage.profile_repo import get_profile

logger = structlog.get_logger(__name__)


class RoutineChangeProposal(BaseModel):
    """Single routine adjustment proposed by Gemini (always gated by ADR-004)."""

    tool: Literal["update_routine", "create_routine"]
    routine_name: str = Field(min_length=2, max_length=100)
    reason: str = Field(min_length=5, max_length=250)
    args: dict[str, Any] = Field(default_factory=dict)


class WeeklyReviewDraft(BaseModel):
    """Structured weekly review returned by GEMINI_MODEL_SMART."""

    summary: str = Field(min_length=10, max_length=600)
    highlights: list[str] = Field(default_factory=list, max_length=5)
    next_week_focus: str = Field(min_length=5, max_length=300)
    proposed_weekly_km: float = Field(ge=0.0, le=200.0)
    proposed_quality_sessions: int = Field(ge=0, le=3)
    routine_changes: list[RoutineChangeProposal] = Field(default_factory=list, max_length=3)


@dataclass(frozen=True)
class WeeklyReviewResult:
    """Persisted weekly review text plus ADR-004 pending routine proposals."""

    report_html: str
    pending_proposals: list[PendingActionRecord]
    used_gemini: bool


def validate_weekly_review_draft(
    draft: WeeklyReviewDraft,
    next_week_plan: WeeklyRunPlan,
) -> list[str]:
    """Ensure Gemini's weekly proposals never exceed planner safety bounds (ADR-003)."""
    errors: list[str] = []

    max_km = round(next_week_plan.target_weekly_km * 1.05, 1)
    if draft.proposed_weekly_km > max_km:
        errors.append(
            f"proposed_weekly_km ({draft.proposed_weekly_km:.1f} km) vượt khung planner "
            f"({next_week_plan.target_weekly_km:.1f} km)."
        )

    planned_quality = sum(1 for s in next_week_plan.sessions if s.is_quality)
    if next_week_plan.phase in ("deload", "taper") and draft.proposed_quality_sessions > 0:
        errors.append(
            f"Tuần tới là giai đoạn {next_week_plan.phase} — không được đề xuất buổi chất lượng."
        )
    elif draft.proposed_quality_sessions > planned_quality:
        errors.append(
            f"proposed_quality_sessions ({draft.proposed_quality_sessions}) "
            f"vượt mức planner ({planned_quality})."
        )

    for idx, change in enumerate(draft.routine_changes, start=1):
        if not change.reason.strip():
            errors.append(f"Đề xuất routine #{idx} thiếu lý do.")
        if change.tool == "update_routine":
            if not change.args.get("routine_id") or change.args.get("expected_revision") is None:
                errors.append(
                    f"Đề xuất update_routine #{idx} bắt buộc có routine_id và expected_revision."
                )
        elif change.tool == "create_routine":
            if not change.args.get("name") or not change.args.get("exercises"):
                errors.append(
                    f"Đề xuất create_routine #{idx} bắt buộc có name và exercises."
                )

    return errors


def _trend_label(values: list[float]) -> str:
    if len(values) < 4:
        return "chưa đủ dữ liệu xu hướng"
    mid = len(values) // 2
    first_avg = mean(values[:mid])
    second_avg = mean(values[mid:])
    diff = second_avg - first_avg
    if abs(diff) < 1.5:
        return "ổn định"
    return f"tăng nhẹ (+{diff:.1f})" if diff > 0 else f"giảm nhẹ ({diff:.1f})"


def _format_deterministic_report(
    *,
    week_start: date,
    week_end: date,
    stats: dict[str, Any],
    next_week: WeeklyRunPlan,
    draft: WeeklyReviewDraft | None,
) -> str:
    lines = [
        f"<b>Tổng kết tuần ({week_start.strftime('%d/%m')} – {week_end.strftime('%d/%m')})</b>",
        "",
        f"• Chạy bộ: <b>{stats['runs_count']}/{stats['planned_sessions']} buổi</b> · "
        f"<b>{stats['total_km']:.1f} km</b> (dễ: {stats['easy_share_pct']}%)",
        f"• Giấc ngủ TB: {html.escape(str(stats['avg_sleep']))}",
        f"• HRV: {html.escape(str(stats['hrv_summary']))}",
        f"• RHR: {html.escape(str(stats['rhr_summary']))}",
        f"• Checklist: {html.escape(str(stats['checklist_summary']))}",
    ]
    if stats.get("bodyweight_summary"):
        lines.append(f"• Cân nặng (openGym): {html.escape(str(stats['bodyweight_summary']))}")
    if stats.get("muscle_balance_summary"):
        lines.append(f"• Cân bằng nhóm cơ: {html.escape(str(stats['muscle_balance_summary']))}")

    lines.append("")
    lines.append(
        f"<b>Khung tuần tới ({next_week.phase}):</b> "
        f"mục tiêu <b>{next_week.target_weekly_km:.1f} km</b>"
    )

    if draft is not None:
        lines.append("")
        lines.append(html.escape(draft.summary))
        for hl in draft.highlights[:3]:
            lines.append(f"• {html.escape(hl)}")
        lines.append(f"<i>Trọng tâm tuần tới: {html.escape(draft.next_week_focus)}</i>")
    else:
        for note in next_week.safety_notes[:2]:
            lines.append(f"<i>{html.escape(note)}</i>")

    return "\n".join(lines)


class WeeklyReviewService:
    """Generates weekly reviews using GEMINI_MODEL_SMART bounded by planner safety caps."""

    def __init__(
        self,
        *,
        gemini_client: GeminiClientProtocol,
        opengym_client: OpenGymClient | None,
        db_path: Path,
        model_smart: str,
        system_prompt: str | None = None,
    ) -> None:
        self._gemini = gemini_client
        self._opengym = opengym_client
        self._db_path = db_path
        self._model_smart = model_smart
        self._system_prompt = system_prompt or load_system_prompt()

    async def generate_review(
        self,
        *,
        user_id: int,
        today: date,
    ) -> WeeklyReviewResult | None:
        """Aggregate 7d data, run smart Gemini review + validator, save DB, and stage proposals."""
        profile: UserProfile | None = await get_profile(self._db_path, user_id=user_id)
        if profile is None:
            return None

        week_end = today
        week_start = today - timedelta(days=6)
        metrics = await list_daily_metrics(
            self._db_path, user_id=user_id, start_date=week_start, end_date=week_end
        )
        runs_28d = await list_run_activities(
            self._db_path, user_id=user_id, start_date=today - timedelta(days=28), end_date=today
        )
        runs_7d = [r for r in runs_28d if week_start <= r.start.date() <= week_end]
        done_cnt, total_cnt = await get_checklist_completion_stats(
            self._db_path, user_id=user_id, start_date=week_start, end_date=week_end
        )

        # Estimate easy-zone share (avg_hr <= 75% HRmax or all runs if HRmax unknown)
        total_min = sum(r.duration_min for r in runs_7d)
        if profile.max_hr_manual and total_min > 0:
            easy_hr_cap = profile.max_hr_manual * 0.75
            easy_min = sum(
                r.duration_min for r in runs_7d if r.avg_hr is None or r.avg_hr <= easy_hr_cap
            )
            easy_share = int(round((easy_min / total_min) * 100))
        else:
            easy_share = 100 if runs_7d else 0

        sleep_mins = [m.sleep_minutes for m in metrics if m.sleep_minutes is not None]
        hrv_vals = [float(m.hrv_last_night_ms) for m in metrics if m.hrv_last_night_ms is not None]
        rhr_vals = [float(m.resting_hr) for m in metrics if m.resting_hr is not None]

        bw_summary: str | None = None
        mb_summary: str | None = None
        routines_raw: dict[str, Any] | None = None
        if self._opengym is not None:
            try:
                bw = await self._opengym.get_bodyweight(
                    from_date=week_start.isoformat(), to_date=week_end.isoformat()
                )
                entries = bw.get("entries") if isinstance(bw, dict) else None
                if isinstance(entries, list) and entries:
                    latest = entries[-1]
                    if isinstance(latest, dict) and latest.get("weight") is not None:
                        bw_summary = f"{latest['weight']} {latest.get('unit', 'kg')}"
            except OpenGymError:
                pass
            try:
                mb = await self._opengym.muscle_balance(period="7d")
                if isinstance(mb, dict) and mb:
                    mb_summary = str(mb.get("summary") or f"{len(mb)} nhóm cơ đã ghi nhận")
            except OpenGymError:
                pass
            try:
                routines_raw = await self._opengym.list_routines()
            except OpenGymError:
                pass

        stats: dict[str, Any] = {
            "runs_count": len(runs_7d),
            "planned_sessions": profile.schedule.sessions_per_week,
            "total_km": round(sum(r.distance_km for r in runs_7d), 1),
            "easy_share_pct": easy_share,
            "avg_sleep": f"{mean(sleep_mins) / 60:.1f} giờ/đêm" if sleep_mins else "—",
            "hrv_summary": (
                f"TB {mean(hrv_vals):.0f} ms ({_trend_label(hrv_vals)})" if hrv_vals else "—"
            ),
            "rhr_summary": (
                f"TB {mean(rhr_vals):.0f} bpm ({_trend_label(rhr_vals)})" if rhr_vals else "—"
            ),
            "checklist_summary": (
                f"{done_cnt}/{total_cnt} ({int(round(done_cnt / total_cnt * 100))}%)"
                if total_cnt
                else "—"
            ),
            "bodyweight_summary": bw_summary,
            "muscle_balance_summary": mb_summary,
        }

        next_monday = today + timedelta(days=(7 - today.weekday()) % 7 or 7)
        next_week = plan_weekly_running(profile, runs_28d, next_monday)

        draft = await self._call_smart_gemini(
            user_id=user_id,
            today=today,
            stats=stats,
            next_week=next_week,
            routines_raw=routines_raw,
        )

        report_html = _format_deterministic_report(
            week_start=week_start,
            week_end=week_end,
            stats=stats,
            next_week=next_week,
            draft=draft,
        )

        await save_weekly_review(
            self._db_path,
            user_id=user_id,
            week_start=week_start,
            week_end=week_end,
            report_text=report_html,
            metrics_json=json.dumps(stats, ensure_ascii=False),
        )

        pending_proposals: list[PendingActionRecord] = []
        if draft is not None and self._opengym is not None:
            for change in draft.routine_changes:
                clean_args = {k: v for k, v in change.args.items() if k != "dry_run"}
                dry_res: dict[str, Any] | None = None
                try:
                    dry_res = await self._opengym.call_tool(
                        change.tool, {**clean_args, "dry_run": True}, is_write=True
                    )
                except OpenGymError as exc:
                    logger.warning(
                        "weekly_review_proposal_dry_run_failed",
                        tool=change.tool,
                        error=str(exc),
                    )
                    continue
                preview = (
                    f"<i>Lý do đề xuất: {html.escape(change.reason)}</i>\n\n"
                    + _format_write_preview(change.tool, clean_args, dry_res)
                )
                pending = await create_pending_action(
                    self._db_path,
                    user_id=user_id,
                    tool=change.tool,
                    args=clean_args,
                    preview_text=preview,
                )
                pending_proposals.append(pending)

        return WeeklyReviewResult(
            report_html=report_html,
            pending_proposals=pending_proposals,
            used_gemini=(draft is not None),
        )

    async def _call_smart_gemini(
        self,
        *,
        user_id: int,
        today: date,
        stats: dict[str, Any],
        next_week: WeeklyRunPlan,
        routines_raw: dict[str, Any] | None,
    ) -> WeeklyReviewDraft | None:
        prompt = (
            "Hãy tổng kết tuần tập luyện dưới đây theo schema JSON WeeklyReviewDraft (tiếng Việt). "
            "Tuyệt đối không vượt khung planner tuần tới: "
            f"target_weekly_km={next_week.target_weekly_km}, "
            f"phase={next_week.phase}, "
            f"max_quality={sum(1 for s in next_week.sessions if s.is_quality)}.\n"
            f"Số liệu 7 ngày: {json.dumps(stats, ensure_ascii=False)}\n"
            f"Routine openGym hiện có: {json.dumps(routines_raw or {}, ensure_ascii=False)[:1200]}"
        )
        contents: list[Any] = [
            types.Content(role="user", parts=[types.Part.from_text(text=prompt)])
        ]

        for attempt in range(2):
            try:
                turn = await self._gemini.generate(
                    user_id=user_id,
                    day=today,
                    contents=contents,
                    system_instruction=self._system_prompt,
                    model=self._model_smart,
                    response_schema=WeeklyReviewDraft,
                    temperature=0.3,
                )
            except GeminiError as exc:
                logger.warning("weekly_review_gemini_failed", error=str(exc))
                return None

            try:
                draft = WeeklyReviewDraft.model_validate_json(turn.text)
                errors = validate_weekly_review_draft(draft, next_week)
            except ValidationError as exc:
                errors = [f"JSON không khớp WeeklyReviewDraft: {exc.error_count()} lỗi."]

            if not errors:
                return draft

            if attempt == 0:
                contents.append(
                    types.Content(
                        role="model", parts=[types.Part.from_text(text=turn.text or "{}")]
                    )
                )
                contents.append(
                    types.Content(
                        role="user",
                        parts=[
                            types.Part.from_text(
                                text="Sửa lại toàn bộ JSON theo các lỗi sau:\n"
                                + "\n".join(f"- {e}" for e in errors)
                            )
                        ],
                    )
                )
        return None
