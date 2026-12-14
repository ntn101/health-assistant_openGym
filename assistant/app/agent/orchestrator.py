"""Self-controlled Gemini agent loop, ADR-004 write confirmation, and daily plan personalization."""

from __future__ import annotations

import html
import json
from collections import deque
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import structlog
from google.genai import types
from pydantic import ValidationError

from app.agent.client import (
    GeminiClientProtocol,
    GeminiDailyCapError,
    GeminiError,
    GeminiQuotaExceededError,
)
from app.agent.context_card import build_context_card, load_system_prompt
from app.agent.tools import ToolSpec, build_tool_registry
from app.agent.validators import DailyPlanDraft, validate_daily_plan_draft
from app.integrations.opengym_mcp import OpenGymClient, OpenGymError
from app.integrations.weather import WeatherClient
from app.planner.default_plan import default_plan
from app.planner.models import DailyPlan
from app.storage.agent_repo import (
    PendingActionRecord,
    create_pending_action,
    get_pending_action,
    list_active_memories,
    save_memory_note,
    update_pending_action_status,
)
from app.storage.measurement_repo import (
    MEASUREMENT_LABELS_VN,
    get_latest_measurements,
    list_body_measurements,
    normalize_measurement_values,
    upsert_body_measurements,
)
from app.storage.metrics_repo import list_daily_metrics, list_run_activities
from app.storage.profile_models import UserProfile
from app.storage.profile_repo import get_profile

logger = structlog.get_logger(__name__)

MAX_TOOL_ROUNDS: int = 6
MAX_HISTORY_TURNS: int = 20


@dataclass(frozen=True)
class AgentReply:
    """Reply returned by AgentOrchestrator to the Telegram layer."""

    text: str
    pending_action: PendingActionRecord | None = None


@dataclass(frozen=True)
class PendingExecutionResult:
    """Outcome of confirming a pending write action (ADR-004)."""

    ok: bool
    message: str
    ignored_fields: list[str]


def _extract_preview_exercises(
    args: dict[str, Any],
    dry_run_result: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    """Prefer resolved exercise objects from openGym dry_run_result, fallback to args."""
    if isinstance(dry_run_result, dict):
        for container in (
            dry_run_result,
            dry_run_result.get("routine"),
            dry_run_result.get("workout"),
            dry_run_result.get("preview"),
        ):
            if isinstance(container, dict):
                resolved = container.get("exercises")
                if isinstance(resolved, list) and resolved:
                    return [item for item in resolved if isinstance(item, dict)]

    raw = args.get("exercises") or args.get("add_exercises")
    if isinstance(raw, list):
        return [item for item in raw if isinstance(item, dict)]
    return []


def _format_exercise_preview_line(idx: int, ex: dict[str, Any]) -> str:
    ex_label = (
        ex.get("name")
        or ex.get("exercise_name")
        or ex.get("exercise")
        or ex.get("exercise_id")
        or ex.get("id")
        or "Bài tập"
    )
    sets = ex.get("sets")
    reps = ex.get("reps")
    reps_min = ex.get("reps_min")
    weight = ex.get("weight")
    mins = ex.get("minutes")
    secs = ex.get("seconds")

    detail_parts: list[str] = []
    if isinstance(sets, list):
        detail_parts.append(f"{len(sets)} hiệp")
    elif sets is not None:
        detail_parts.append(f"{sets} hiệp")
    if reps_min is not None and reps is not None:
        detail_parts.append(f"{reps_min}–{reps} lần")
    elif reps is not None:
        detail_parts.append(f"{reps} lần")
    if weight is not None:
        detail_parts.append(f"{weight} kg")
    if mins is not None:
        detail_parts.append(f"{mins} phút")
    if secs is not None:
        detail_parts.append(f"{secs} giây")

    detail = f" ({', '.join(detail_parts)})" if detail_parts else ""
    return f"  {idx}. <b>{html.escape(str(ex_label))}</b>{detail}"


def _extract_write_problems(
    result: dict[str, Any] | None,
    *,
    is_dry_run: bool = False,
) -> list[str]:
    """Return human-readable problem lines when openGym rejects a write without raising."""
    if not isinstance(result, dict):
        return []
    problems = result.get("problems")
    if isinstance(problems, list) and problems:
        lines: list[str] = []
        for item in problems[:6]:
            if isinstance(item, dict):
                ex = (
                    item.get("exercise")
                    or item.get("input")
                    or item.get("query")
                    or item.get("name")
                    or "?"
                )
                reason = (
                    item.get("reason")
                    or item.get("error")
                    or item.get("message")
                    or "chưa khớp"
                )
                lines.append(f"{ex}: {reason}")
            else:
                lines.append(str(item))
        return lines
    if result.get("ok") is False or result.get("error"):
        err = result.get("error") or result.get("message") or "openGym từ chối thao tác."
        return [str(err)]
    # On dry_run=True, openGym legitimately returns saved=False when preview succeeds.
    if not is_dry_run and result.get("saved") is False:
        err = result.get("error") or result.get("message") or "openGym chưa lưu được dữ liệu."
        return [str(err)]
    return []


def _format_write_preview(
    tool_name: str,
    args: dict[str, Any],
    dry_run_result: dict[str, Any] | None,
) -> str:
    """Format a concise Vietnamese HTML preview for a write tool before user confirmation."""
    tool_labels: dict[str, str] = {
        "create_routine": "Tạo routine mới trong openGym",
        "update_routine": "Cập nhật routine trong openGym",
        "log_workout": "Ghi buổi tập vào openGym",
        "log_bodyweight": "Ghi cân nặng vào openGym",
        "log_body_measurements": "Lưu số đo cơ thể vào trợ lý",
    }
    title = tool_labels.get(tool_name, f"Thao tác {tool_name}")
    lines = [f"<b>Bản xem trước: {html.escape(title)}</b>"]

    if tool_name in ("create_routine", "update_routine"):
        if args.get("name"):
            lines.append(f"• Tên routine: <b>{html.escape(str(args['name']))}</b>")
        if args.get("routine_id"):
            lines.append(f"• ID: <code>{html.escape(str(args['routine_id']))}</code>")
        weekdays = args.get("weekdays")
        if isinstance(weekdays, list) and weekdays:
            days_str = ", ".join(html.escape(str(d)) for d in weekdays)
            lines.append(f"• Lịch tập: {days_str}")
        exercises = _extract_preview_exercises(args, dry_run_result)
        if exercises:
            lines.append(f"• Số bài tập: {len(exercises)} bài")
            for idx, ex in enumerate(exercises[:10], start=1):
                lines.append(_format_exercise_preview_line(idx, ex))
    elif tool_name == "log_workout":
        if args.get("name"):
            lines.append(f"• Buổi tập: <b>{html.escape(str(args['name']))}</b>")
        if args.get("date"):
            lines.append(f"• Ngày: {html.escape(str(args['date']))}")
        exercises = _extract_preview_exercises(args, dry_run_result)
        if exercises:
            lines.append(f"• Số bài: {len(exercises)} bài")
            for idx, ex in enumerate(exercises[:10], start=1):
                lines.append(_format_exercise_preview_line(idx, ex))
    elif tool_name == "log_bodyweight":
        weight = args.get("weight")
        unit = args.get("unit", "kg")
        lines.append(f"• Cân nặng: <b>{html.escape(str(weight))} {html.escape(str(unit))}</b>")
        if args.get("date"):
            lines.append(f"• Ngày: {html.escape(str(args['date']))}")
    elif tool_name == "log_body_measurements":
        raw_vals = args.get("values")
        if isinstance(raw_vals, dict):
            for k, v in raw_vals.items():
                label = MEASUREMENT_LABELS_VN.get(str(k), str(k))
                unit = "%" if str(k) == "bodyFat" else "cm"
                lines.append(f"• {html.escape(label)}: <b>{html.escape(str(v))} {unit}</b>")
        if args.get("date"):
            lines.append(f"• Ngày đo: {html.escape(str(args['date']))}")
        if args.get("notes"):
            lines.append(f"• Ghi chú: {html.escape(str(args['notes']))}")

    if isinstance(dry_run_result, dict):
        problems = dry_run_result.get("problems")
        if isinstance(problems, list) and problems:
            lines.append("• <i>Lưu ý từ openGym: có bài tập cần kiểm tra lại tên khớp.</i>")
        ignored = dry_run_result.get("ignored_fields")
        if isinstance(ignored, list) and ignored:
            ignored_str = ", ".join(html.escape(str(f)) for f in ignored)
            lines.append(f"• <i>Trường không được áp dụng: {ignored_str}</i>")

    lines.append("")
    lines.append("Bạn xác nhận lưu vào openGym không? (Hết hạn sau 30 phút)")
    return "\n".join(lines)


class AgentOrchestrator:
    """Coordinates Gemini chat turns, allowlisted tools, ADR-004 write gating, and plan drafting."""

    def __init__(
        self,
        *,
        gemini_client: GeminiClientProtocol,
        opengym_client: OpenGymClient,
        db_path: Path,
        model_fast: str,
        model_smart: str,
        system_prompt: str | None = None,
        tool_registry: dict[str, ToolSpec] | None = None,
        weather_client: WeatherClient | None = None,
    ) -> None:
        self._gemini = gemini_client
        self._opengym = opengym_client
        self._weather = weather_client
        self._db_path = db_path
        self._model_fast = model_fast
        self._model_smart = model_smart
        self._system_prompt = system_prompt or load_system_prompt()
        self._registry = tool_registry or build_tool_registry()
        self._history: dict[int, deque[tuple[str, str]]] = {}

    def _get_history(self, user_id: int) -> deque[tuple[str, str]]:
        if user_id not in self._history:
            self._history[user_id] = deque(maxlen=MAX_HISTORY_TURNS)
        return self._history[user_id]

    async def _load_user_context(
        self,
        user_id: int,
        today: date,
    ) -> tuple[UserProfile | None, DailyPlan | None, str]:
        profile = await get_profile(self._db_path, user_id=user_id)
        memories = await list_active_memories(self._db_path, user_id=user_id, limit=8)
        measurements = await get_latest_measurements(self._db_path, user_id=user_id)

        plan: DailyPlan | None = None
        today_metrics = None
        if profile is not None:
            start_28d = today - timedelta(days=28)
            metrics = await list_daily_metrics(
                self._db_path, user_id=user_id, start_date=start_28d, end_date=today
            )
            today_metrics = next((m for m in reversed(metrics) if m.day == today), None)
            runs = await list_run_activities(
                self._db_path, user_id=user_id, start_date=start_28d, end_date=today
            )
            plan = default_plan(
                profile,
                metrics_history=metrics,
                runs_history=runs,
                week_plan_from_opengym=None,
                today=today,
            )

        card = build_context_card(
            profile=profile,
            plan=plan,
            memories=memories,
            today=today,
            measurements=measurements,
            today_metrics=today_metrics,
        )
        return profile, plan, card

    async def _run_read_tool(
        self,
        *,
        name: str,
        args: dict[str, Any],
        user_id: int,
        today: date,
        profile: UserProfile | None,
        plan: DailyPlan | None,
        cache: dict[str, dict[str, Any]],
    ) -> dict[str, Any]:
        cache_key = f"{name}:{json.dumps(args, sort_keys=True, ensure_ascii=False)}"
        if cache_key in cache:
            return cache[cache_key]

        spec = self._registry.get(name)
        if spec is None or spec.is_write:
            return {"error": f"Tool '{name}' không được phép chạy tự động."}

        result: dict[str, Any]
        if spec.is_opengym:
            try:
                result = await self._opengym.call_tool(name, args)
            except OpenGymError as exc:
                result = {"error": str(exc)}
        elif name == "get_today_plan":
            result = (
                plan.model_dump(mode="json")
                if plan is not None
                else {"error": "Chưa có hồ sơ để lập kế hoạch. Nhắc người dùng gõ /start."}
            )
        elif name == "get_checklist":
            result = (
                {"items": [c.model_dump(mode="json") for c in plan.checklist]}
                if plan is not None
                else {"items": []}
            )
        elif name == "get_profile":
            result = (
                profile.model_dump(mode="json")
                if profile is not None
                else {"error": "Chưa có hồ sơ người dùng."}
            )
        elif name == "get_garmin_metrics":
            days = max(1, min(28, int(args.get("days", 7))))
            metrics = await list_daily_metrics(
                self._db_path,
                user_id=user_id,
                start_date=today - timedelta(days=days),
                end_date=today,
            )
            result = {"days": days, "metrics": [m.model_dump(mode="json") for m in metrics]}
        elif name == "get_recent_runs":
            days = max(1, min(28, int(args.get("days", 14))))
            runs = await list_run_activities(
                self._db_path,
                user_id=user_id,
                start_date=today - timedelta(days=days),
                end_date=today,
            )
            result = {"days": days, "runs": [r.model_dump(mode="json") for r in runs]}
        elif name == "get_weather":
            hours = max(1, min(48, int(args.get("hours", 12))))
            if self._weather is None:
                result = {"error": "Chưa cấu hình dịch vụ thời tiết."}
            else:
                try:
                    summary = await self._weather.get_forecast(hours=hours)
                    result = {
                        "temp_min_c": summary.temp_min_c,
                        "temp_max_c": summary.temp_max_c,
                        "max_apparent_c": summary.max_apparent_c,
                        "max_rain_prob": summary.max_rain_prob,
                        "total_rain_mm": summary.total_rain_mm,
                        "alert": summary.alert_text,
                    }
                except Exception as exc:
                    result = {"error": f"Không lấy được thời tiết: {exc}"}
        elif name == "get_local_measurements":
            records = await list_body_measurements(self._db_path, user_id=user_id, limit=10)
            latest = await get_latest_measurements(self._db_path, user_id=user_id)
            result = {
                "latest": latest,
                "history": [
                    {
                        "date": r.measured_date.isoformat(),
                        "values": r.values,
                        "notes": r.notes,
                    }
                    for r in records
                ],
            }
        elif name == "save_memory_note":
            category = str(args.get("category") or "preference")
            content = str(args.get("content") or "").strip()
            if not content:
                result = {"error": "Nội dung ghi chú rỗng."}
            else:
                note_id = await save_memory_note(
                    self._db_path, user_id=user_id, category=category, content=content
                )
                result = {"saved": True, "id": note_id}
        else:
            result = {"error": f"Tool nội bộ chưa hỗ trợ: {name}"}

        cache[cache_key] = result
        return result

    async def handle_message(
        self,
        *,
        user_id: int,
        user_text: str,
        today: date,
    ) -> AgentReply:
        """Run the self-controlled agent loop (max 6 tool rounds, ADR-004 write confirmation)."""
        profile, plan, context_card = await self._load_user_context(user_id, today)
        history = self._get_history(user_id)

        contents: list[Any] = []
        for role, msg_text in history:
            contents.append(types.Content(role=role, parts=[types.Part.from_text(text=msg_text)]))

        user_prompt = f"{context_card}\n\nTin nhắn của người dùng:\n{user_text}"
        contents.append(types.Content(role="user", parts=[types.Part.from_text(text=user_prompt)]))

        declarations = [spec.declaration for spec in self._registry.values()]
        read_cache: dict[str, dict[str, Any]] = {}

        for round_idx in range(MAX_TOOL_ROUNDS):
            try:
                turn = await self._gemini.generate(
                    user_id=user_id,
                    day=today,
                    contents=contents,
                    system_instruction=self._system_prompt,
                    model=self._model_fast,
                    function_declarations=declarations,
                )
            except GeminiDailyCapError:
                return AgentReply(
                    text=(
                        "Hôm nay đã chạm giới hạn số lượt AI để giữ chi phí an toàn. "
                        "Bạn vẫn có thể dùng /today, /sync, /profile bình thường nhé!"
                    )
                )
            except GeminiQuotaExceededError:
                return AgentReply(
                    text=(
                        "Gemini API tạm hết hạn mức (429) lúc này. "
                        "Bạn có thể xem kế hoạch an toàn mặc định bằng lệnh /today nhé."
                    )
                )
            except GeminiError as exc:
                logger.warning("agent_gemini_failed", user_id=user_id, error=str(exc))
                return AgentReply(
                    text=(
                        "Mình tạm không gọi được Gemini lúc này. "
                        "Bạn thử lại sau hoặc dùng /today nhé."
                    )
                )

            if not turn.tool_calls:
                reply_text = turn.text or "Mình chưa rõ ý bạn — bạn nói cụ thể hơn giúp mình nhé."
                history.append(("user", user_text))
                history.append(("model", reply_text))
                return AgentReply(text=reply_text)

            # Append model turn (with function calls) to contents
            if turn.raw_content is not None:
                contents.append(turn.raw_content)
            else:
                call_parts = [
                    types.Part.from_function_call(name=c.name, args=c.args)
                    for c in turn.tool_calls
                ]
                contents.append(types.Content(role="model", parts=call_parts))

            # Check if any requested tool is a write tool (ADR-004: NEVER auto-execute)
            retry_parts: list[types.Part] = []
            for call in turn.tool_calls:
                spec = self._registry.get(call.name)
                if spec is not None and spec.is_write:
                    clean_args = {k: v for k, v in call.args.items() if k != "dry_run"}
                    dry_result: dict[str, Any] | None = None
                    if spec.is_opengym:
                        try:
                            dry_result = await self._opengym.call_tool(
                                call.name,
                                {**clean_args, "dry_run": True},
                                is_write=True,
                            )
                        except OpenGymError as exc:
                            logger.warning(
                                "agent_write_dry_run_failed",
                                tool=call.name,
                                error=str(exc),
                            )
                            retry_parts.append(
                                types.Part.from_function_response(
                                    name=call.name,
                                    response={"error": str(exc), "saved": False},
                                )
                            )
                            continue

                        problems = _extract_write_problems(dry_result, is_dry_run=True)
                        if problems:
                            logger.info(
                                "agent_write_dry_run_has_problems",
                                tool=call.name,
                                problems=problems,
                            )
                            retry_parts.append(
                                types.Part.from_function_response(
                                    name=call.name,
                                    response={
                                        **(dry_result or {}),
                                        "saved": False,
                                        "instruction": (
                                            "dry_run failed with problems. Pick exact exercise IDs "
                                            "from candidates or search_exercises and call again."
                                        ),
                                    },
                                )
                            )
                            continue

                    preview = _format_write_preview(call.name, clean_args, dry_result)
                    pending = await create_pending_action(
                        self._db_path,
                        user_id=user_id,
                        tool=call.name,
                        args=clean_args,
                        preview_text=preview,
                    )
                    history.append(("user", user_text))
                    history.append(("model", f"[Đã tạo bản xem trước {call.name}]"))
                    return AgentReply(text=preview, pending_action=pending)

            if retry_parts:
                contents.append(types.Content(role="user", parts=retry_parts))
                continue

            # Execute read tools and send responses back to Gemini
            response_parts: list[types.Part] = []
            for call in turn.tool_calls:
                tool_output = await self._run_read_tool(
                    name=call.name,
                    args=call.args,
                    user_id=user_id,
                    today=today,
                    profile=profile,
                    plan=plan,
                    cache=read_cache,
                )
                response_parts.append(
                    types.Part.from_function_response(name=call.name, response=tool_output)
                )

            contents.append(types.Content(role="user", parts=response_parts))
            logger.debug("agent_tool_round_completed", user_id=user_id, round=round_idx + 1)

        # Max rounds reached -> request a final plain answer without tools
        try:
            final_turn = await self._gemini.generate(
                user_id=user_id,
                day=today,
                contents=contents,
                system_instruction=self._system_prompt,
                model=self._model_fast,
                function_declarations=None,
            )
            final_text = (
                final_turn.text
                or "Mình đã tổng hợp xong dữ liệu, bạn cần hỏi thêm gì không?"
            )
        except GeminiError:
            final_text = "Mình đã tra cứu xong nhưng tạm gặp lỗi khi tổng hợp. Bạn thử /today nhé."

        history.append(("user", user_text))
        history.append(("model", final_text))
        return AgentReply(text=final_text)

    async def execute_pending_action(
        self,
        *,
        user_id: int,
        action_id: str,
        now: datetime | None = None,
    ) -> PendingExecutionResult:
        """Execute a confirmed pending_action (ADR-004) and report ignored_fields if present."""
        record = await get_pending_action(self._db_path, action_id=action_id, user_id=user_id)
        if record is None:
            return PendingExecutionResult(
                ok=False, message="Không tìm thấy thao tác cần xác nhận.", ignored_fields=[]
            )

        if record.status != "pending":
            return PendingExecutionResult(
                ok=False, message="Thao tác này đã được xử lý trước đó rồi.", ignored_fields=[]
            )

        if record.is_expired(now or datetime.now(UTC)):
            await update_pending_action_status(
                self._db_path, action_id=action_id, user_id=user_id, status="expired"
            )
            return PendingExecutionResult(
                ok=False,
                message=(
                    "Bản xem trước đã hết hạn (quá 30 phút). "
                    "Bạn nhắn lại yêu cầu giúp mình nhé."
                ),
                ignored_fields=[],
            )

        spec = self._registry.get(record.tool)
        if spec is None or not spec.is_write:
            await update_pending_action_status(
                self._db_path, action_id=action_id, user_id=user_id, status="failed"
            )
            return PendingExecutionResult(
                ok=False,
                message="Thao tác không nằm trong danh sách được phép ghi.",
                ignored_fields=[],
            )

        if not spec.is_opengym:
            if record.tool == "log_body_measurements":
                raw_vals = record.args.get("values")
                cleaned = (
                    normalize_measurement_values(raw_vals) if isinstance(raw_vals, dict) else {}
                )
                if not cleaned:
                    await update_pending_action_status(
                        self._db_path, action_id=action_id, user_id=user_id, status="failed"
                    )
                    return PendingExecutionResult(
                        ok=False,
                        message="Không có chỉ số đo hợp lệ để lưu.",
                        ignored_fields=[],
                    )
                raw_date = record.args.get("date")
                try:
                    measured_day = (
                        date.fromisoformat(str(raw_date))
                        if raw_date
                        else datetime.now(UTC).date()
                    )
                except ValueError:
                    measured_day = datetime.now(UTC).date()
                await upsert_body_measurements(
                    self._db_path,
                    user_id=user_id,
                    measured_date=measured_day,
                    values=cleaned,
                    notes=str(record.args["notes"]) if record.args.get("notes") else None,
                )
                await update_pending_action_status(
                    self._db_path, action_id=action_id, user_id=user_id, status="confirmed"
                )
                return PendingExecutionResult(
                    ok=True,
                    message="✅ Đã lưu số đo cơ thể vào hồ sơ trợ lý!",
                    ignored_fields=[],
                )
            await update_pending_action_status(
                self._db_path, action_id=action_id, user_id=user_id, status="failed"
            )
            return PendingExecutionResult(
                ok=False,
                message="Thao tác ghi nội bộ chưa được hỗ trợ.",
                ignored_fields=[],
            )

        try:
            result = await self._opengym.call_tool(
                record.tool,
                {**record.args, "dry_run": False},
                is_write=True,
            )
        except OpenGymError as exc:
            await update_pending_action_status(
                self._db_path, action_id=action_id, user_id=user_id, status="failed"
            )
            return PendingExecutionResult(
                ok=False,
                message=f"Không lưu được vào openGym: {html.escape(str(exc))}",
                ignored_fields=[],
            )

        problems = _extract_write_problems(result, is_dry_run=False)
        if problems:
            await update_pending_action_status(
                self._db_path, action_id=action_id, user_id=user_id, status="failed"
            )
            detail = "\n".join(f"• {html.escape(p)}" for p in problems)
            return PendingExecutionResult(
                ok=False,
                message=(
                    "❌ openGym chưa lưu được vì có bài tập chưa khớp tên/tham số:\n"
                    f"{detail}\n\nBạn nhắn lại để mình chọn đúng mã bài tập và tạo lại nhé."
                ),
                ignored_fields=[],
            )

        await update_pending_action_status(
            self._db_path, action_id=action_id, user_id=user_id, status="confirmed"
        )

        raw_ignored = result.get("ignored_fields") if isinstance(result, dict) else None
        ignored_fields = (
            [str(item) for item in raw_ignored] if isinstance(raw_ignored, list) else []
        )

        msg_lines = ["✅ Đã lưu thành công vào openGym!"]
        if ignored_fields:
            msg_lines.append(
                "<i>Lưu ý — các trường openGym không áp dụng: "
                f"{html.escape(', '.join(ignored_fields))}</i>"
            )
        return PendingExecutionResult(
            ok=True,
            message="\n".join(msg_lines),
            ignored_fields=ignored_fields,
        )

    async def cancel_pending_action(self, *, user_id: int, action_id: str) -> str:
        """Cancel a pending_action without calling any write tool."""
        record = await get_pending_action(self._db_path, action_id=action_id, user_id=user_id)
        if record is None:
            return "Không tìm thấy thao tác cần hủy."
        if record.status != "pending":
            return "Thao tác này đã được xử lý trước đó rồi."
        await update_pending_action_status(
            self._db_path, action_id=action_id, user_id=user_id, status="cancelled"
        )
        return "Đã bỏ qua, không ghi gì vào openGym."

    async def personalize_daily_plan(
        self,
        *,
        user_id: int,
        profile: UserProfile,
        base_plan: DailyPlan,
        valid_exercise_ids: set[str] | None = None,
    ) -> DailyPlanDraft | None:
        """Personalize base_plan via structured output + validator + 1 repair round (ADR-003)."""
        memories = await list_active_memories(self._db_path, user_id=user_id, limit=6)
        card = build_context_card(
            profile=profile, plan=base_plan, memories=memories, today=base_plan.day
        )
        prompt = (
            f"{card}\n\n"
            "Hãy cá nhân hóa kế hoạch hôm nay theo đúng schema JSON DailyPlanDraft. "
            "Tuyệt đối không vượt cường độ/thời lượng chạy của planner, mỗi mục checklist có 'why'."
        )
        contents: list[Any] = [
            types.Content(role="user", parts=[types.Part.from_text(text=prompt)])
        ]

        for attempt in range(2):  # 1 initial + 1 repair round
            try:
                turn = await self._gemini.generate(
                    user_id=user_id,
                    day=base_plan.day,
                    contents=contents,
                    system_instruction=self._system_prompt,
                    model=self._model_fast,
                    response_schema=DailyPlanDraft,
                    temperature=0.3,
                )
            except GeminiError as exc:
                logger.warning("personalize_daily_plan_gemini_failed", error=str(exc))
                return None

            try:
                draft = DailyPlanDraft.model_validate_json(turn.text)
                errors = validate_daily_plan_draft(
                    draft, base_plan, valid_exercise_ids=valid_exercise_ids
                )
            except ValidationError as exc:
                errors = [f"JSON không khớp schema DailyPlanDraft: {exc.error_count()} lỗi."]

            if not errors:
                return draft

            logger.info(
                "personalize_daily_plan_validation_failed",
                attempt=attempt + 1,
                errors=errors,
            )
            if attempt == 0:
                contents.append(
                    types.Content(
                        role="model", parts=[types.Part.from_text(text=turn.text or "{}")]
                    )
                )
                repair_msg = (
                    "Bản nháp vừa rồi vi phạm các quy tắc sau, hãy sửa lại toàn bộ JSON:\n"
                    + "\n".join(f"- {err}" for err in errors)
                )
                contents.append(
                    types.Content(role="user", parts=[types.Part.from_text(text=repair_msg)])
                )

        return None
