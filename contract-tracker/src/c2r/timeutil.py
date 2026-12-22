"""시각 도우미. 저장은 모두 UTC 'YYYY-MM-DDTHH:MM:SSZ'.

Windows 파이썬에는 시간대 자료가 없을 수 있어 뉴욕 서머타임을 직접 계산한다.
"""
import datetime as dt

UTC = dt.timezone.utc


def now_utc() -> str:
    return dt.datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _nth_sunday(year, month, n):
    first = dt.date(year, month, 1)
    return first + dt.timedelta(days=(6 - first.weekday()) % 7 + 7 * (n - 1))


def _ny_offset(d):
    return 4 if _nth_sunday(d.year, 3, 2) <= d < _nth_sunday(d.year, 11, 1) else 5


def ny_date(stamp: str) -> str:
    """UTC 시각이 뉴욕에서 며칠인지."""
    t = dt.datetime.fromisoformat(stamp.replace("Z", "+00:00")).replace(tzinfo=None)
    return (t - dt.timedelta(hours=_ny_offset(t.date()))).date().isoformat()


def day_before(stamp: str) -> str:
    """공표 시각의 뉴욕 날짜 하루 전."""
    return (dt.date.fromisoformat(ny_date(stamp)) - dt.timedelta(days=1)).isoformat()


def ny_day_end(day: str) -> str:
    """뉴욕 시각으로 그날 23:59:59를 UTC로. 날짜만 아는 공표일을 미리 안 것으로 치지 않으려고 쓴다."""
    d = dt.date.fromisoformat(day)
    t = dt.datetime(d.year, d.month, d.day, 23, 59, 59) + dt.timedelta(hours=_ny_offset(d))
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def to_cutoff(as_of: str | None) -> str:
    """as_of_date를 비교용 UTC 시각으로. 없으면 지금."""
    if not as_of:
        return now_utc()
    if len(as_of) == 10:
        return ny_day_end(as_of)
    t = dt.datetime.fromisoformat(as_of.replace("Z", "+00:00"))
    if t.tzinfo is None:
        raise ValueError(f"시각에 시간대가 없습니다: {as_of}")
    return t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def add_months(day: str, months: int) -> str:
    d = dt.date.fromisoformat(day)
    y, m = divmod(d.year * 12 + d.month - 1 + months, 12)
    last = (dt.date(y + (m == 11), (m + 1) % 12 + 1, 1) - dt.timedelta(days=1)).day
    return dt.date(y, m + 1, min(d.day, last)).isoformat()
