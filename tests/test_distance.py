from traffic_oracle.fetch import commute_plus_work, latest_at_or_before


def test_latest_duration_at_or_before():
    values = [(100, 10), (200, 20), (300, 30)]
    assert latest_at_or_before(values, 250) == 20
    assert latest_at_or_before(values, 50) is None


def test_commute_plus_work_needs_reverse_history():
    assert commute_plus_work(600, 10_000, []) is None


def test_commute_plus_work_sums_duration_work_and_return():
    eight_hours = 8 * 60 * 60
    now = eight_hours + 600 + 500
    reverse = [(now - eight_hours - 600 - 400, 400)]
    assert commute_plus_work(600, now, reverse) == 600 + eight_hours + 400
