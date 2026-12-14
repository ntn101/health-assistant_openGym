"""Rate-limited consecutive error alert tracker (max 1 Telegram alert per 6 hours, Phase 10)."""

from __future__ import annotations

import html
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

DEFAULT_COOLDOWN_HOURS: int = 6
DEFAULT_FAILURE_THRESHOLD: int = 2


@dataclass
class _ServiceState:
    consecutive_failures: int = 0
    last_error: str = ""


@dataclass
class ErrorAlertTracker:
    """Tracks repeated integration failures and throttles user alerts to max 1 per 6 hours."""

    cooldown_hours: int = DEFAULT_COOLDOWN_HOURS
    failure_threshold: int = DEFAULT_FAILURE_THRESHOLD
    _services: dict[str, _ServiceState] = field(default_factory=dict)
    _last_alert_at: dict[int, datetime] = field(default_factory=dict)

    def record_success(self, service: str) -> None:
        """Reset consecutive failure count when a service succeeds."""
        self._services.pop(service, None)

    def record_failure(
        self,
        *,
        user_id: int,
        service: str,
        detail: str,
        now: datetime | None = None,
    ) -> str | None:
        """Record a failure; return a batched Vietnamese HTML alert if threshold & cooldown pass."""
        state = self._services.setdefault(service, _ServiceState())
        state.consecutive_failures += 1
        state.last_error = detail

        failing = {
            name: st
            for name, st in self._services.items()
            if st.consecutive_failures >= self.failure_threshold
        }
        if not failing:
            return None

        ref = now or datetime.now(UTC)
        last_sent = self._last_alert_at.get(user_id)
        if last_sent is not None and (ref - last_sent) < timedelta(hours=self.cooldown_hours):
            return None

        self._last_alert_at[user_id] = ref
        lines = ["⚠️ <b>Cảnh báo kết nối dịch vụ:</b>"]
        for name, st in sorted(failing.items()):
            lines.append(
                f"• <b>{html.escape(name)}</b> lỗi {st.consecutive_failures} lần liên tiếp: "
                f"{html.escape(st.last_error)}"
            )
        lines.append("")
        lines.append(
            "<i>Thông báo này chỉ gửi tối đa 1 lần mỗi 6 giờ. "
            "Kế hoạch mặc định (/today) vẫn hoạt động bình thường.</i>"
        )
        return "\n".join(lines)
