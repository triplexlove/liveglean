from datetime import date, datetime, time as t

import pytest

from app.util import (
    Window,
    active_window,
    describe_days,
    describe_windows,
    in_window,
    next_window_start,
    parse_out_time,
    sanitize_filename,
    window_end,
)

WEEKDAY_MORNING = Window(frozenset({0, 1, 2, 3, 4}), t(9, 55), t(12, 0))
TUE = date(2026, 12, 15)  # 周二


def test_inside_window():
    assert in_window([WEEKDAY_MORNING], datetime.combine(TUE, t(10, 0)))
    assert in_window([WEEKDAY_MORNING], datetime.combine(TUE, t(9, 55)))


def test_outside_window_by_time_or_day():
    assert not in_window([WEEKDAY_MORNING], datetime.combine(TUE, t(12, 0)))  # 结束时间不含
    assert not in_window([WEEKDAY_MORNING], datetime.combine(TUE, t(9, 54)))
    assert not in_window([WEEKDAY_MORNING], datetime.combine(date(2026, 12, 13), t(10, 0)))  # 周日


def test_no_windows_means_always_on():
    assert in_window([], datetime.combine(date(2026, 12, 13), t(3, 0)))


def test_cross_midnight_window():
    night = Window(frozenset({4}), t(22, 0), t(1, 0))  # 周五 22:00 到次日 01:00
    fri_evening = datetime(2026, 12, 18, 23, 30)
    sat_early = datetime(2026, 12, 19, 0, 30)
    assert in_window([night], fri_evening)
    assert in_window([night], sat_early)
    assert not in_window([night], datetime(2026, 12, 19, 22, 30))  # 周六晚上不在范围内
    assert active_window([night], sat_early) == night
    assert window_end(night, fri_evening) == datetime(2026, 12, 19, 1, 0)
    assert window_end(night, sat_early) == datetime(2026, 12, 19, 1, 0)


def test_next_window_start_skips_to_matching_weekday():
    friday = Window(frozenset({4}), t(20, 0), t(21, 0))
    assert next_window_start([friday], datetime(2026, 12, 15, 10, 0)) == datetime(2026, 12, 18, 20, 0)
    assert next_window_start([friday], datetime(2026, 12, 18, 20, 30)) == datetime(2026, 12, 25, 20, 0)
    assert next_window_start([], datetime(2026, 12, 15, 10, 0)) is None


def test_describe_days():
    assert describe_days({0, 1, 2, 3, 4}) == "工作日"
    assert describe_days(set(range(7))) == "每天"
    assert describe_days({5, 6}) == "周末"
    assert describe_days({0, 2, 4}) == "周一、周三、周五"
    assert describe_days(set()) == "未选择"


def test_describe_windows_marks_hard_stop():
    text = describe_windows([Window(frozenset({0, 1}), t(9, 0), t(10, 30), hard_stop=True)])
    assert text == "周一、周二 09:00–10:30（到点停）"
    assert describe_windows([]) == "全天候监控"


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("00:00:20.032000", 20.032),
        ("01:02:03.500000", 3723.5),
        ("N/A", None),
        ("", None),
    ],
)
def test_parse_out_time(raw, expected):
    assert parse_out_time(raw) == expected


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("期末复习/冲刺：压轴题", "期末复习冲刺压轴题"),  # 半角/全角斜杠和冒号都会被去掉
        ("直播✨🎉 中", "直播 中"),
        ("​零宽​字符", "零宽字符"),
        ("", "直播"),
        ("  ...  ", "直播"),
        ("x" * 100, "x" * 40),
    ],
)
def test_sanitize_filename(raw, expected):
    assert sanitize_filename(raw) == expected
