"""The database-latency diagnostic (scripts/db_latency.py): the thresholds that turn numbers into a verdict, the safety rules, and one real measurement on SQLite."""

import time

import pytest

from scripts import db_latency as dl


def _result(new: float = 0.005, warm: float = 0.001, concurrent: int = 10, wall: float | None = None, each: float | None = None) -> dl.Result:
    """A synthetic measurement: every fresh connection takes `new`, every query `warm`; `concurrent` people take `each` each and `wall` together."""
    each = new if each is None else each
    wall = each * 1.2 if wall is None else wall  # default: opened in parallel
    return dl.Result([new] * 5, [warm] * 5, concurrent, wall, [each] * concurrent)


def _text(result: dl.Result) -> str:
    return "\n".join(dl.verdict(result))


def test_a_healthy_path_is_reported_as_healthy():
    assert "not in the database path" in _text(_result())


def test_a_slow_new_connection_is_named_as_the_slowness_and_explained():
    text = _text(_result(new=1.9, wall=2.5))

    assert "Opening a connection takes 1900.0 ms" in text
    assert "while the pool fills" in text
    assert "one after another" not in text  # opened in parallel: no accusation of a queue


def test_slow_connections_opened_one_after_another_are_called_out():
    text = _text(_result(new=1.2, each=1.2, wall=12.0, concurrent=10))  # ten people, twelve seconds: a queue

    assert "Opening a connection takes" in text and "one after another" in text


def test_one_slow_outlier_does_not_make_connecting_the_problem():
    """The verdict goes by the median: a single 2 s connection among fast ones is noise (a garbage collection, a cold cache), not a slow path."""
    result = dl.Result([0.01, 0.01, 0.01, 0.01, 2.0], [0.001] * 5, 2, 0.03, [0.01, 0.01])

    text = "\n".join(dl.verdict(result))

    assert "Opening a connection takes" not in text
    assert "median 10.0 ms, slowest 2000.0 ms" in text  # the outlier is still shown, just not blamed


def test_a_slow_round_trip_is_reported_when_connecting_itself_is_fast():
    text = _text(_result(new=0.05, warm=0.08))

    assert "Every round trip costs 80.0 ms" in text and "Opening a connection takes" not in text


def test_a_queue_for_new_connections_is_reported_even_when_a_single_one_is_fast():
    text = _text(_result(new=0.05, each=0.05, wall=0.5, concurrent=10))  # 10 x 50 ms in 500 ms: serial, and slow enough to matter

    assert "several at once take as long as one after another" in text


def test_a_queue_that_is_too_short_to_matter_is_not_reported():
    assert "not in the database path" in _text(_result(new=0.002, each=0.002, wall=0.02, concurrent=10))  # serial but 20 ms in total


def test_one_person_cannot_queue_behind_himself():
    assert "one after another" not in _text(_result(new=1.0, each=1.0, wall=1.0, concurrent=1))


def test_a_measurement_on_a_real_database_has_the_asked_number_of_samples(tmp_path):
    result = dl.measure(f"sqlite:///{tmp_path / 'x.db'}", connections=3, queries=4, concurrent=2)

    assert (len(result.new_connection), len(result.warm_query), result.concurrent_count, len(result.concurrent_each)) == (3, 4, 2, 2)
    assert all(value >= 0 for value in result.new_connection + result.warm_query + result.concurrent_each) and result.concurrent_wall > 0
    assert result.concurrent_wall >= max(result.concurrent_each)  # everybody had to finish within the wall time


def test_the_wall_time_covers_the_whole_wait(monkeypatch, tmp_path):
    """With a path that needs 50 ms per connection, three people arriving together cannot all be done in less than that."""
    monkeypatch.setattr(dl, "_open_and_ping", lambda engine: (time.sleep(0.05), 0.05)[1])

    result = dl.measure(f"sqlite:///{tmp_path / 'x.db'}", connections=1, queries=1, concurrent=3)

    assert result.concurrent_wall >= 0.05 and result.concurrent_each == [0.05] * 3


def test_a_database_on_another_machine_is_refused(capsys):
    with pytest.raises(SystemExit) as stopped:
        dl.main(["--url", "postgresql+psycopg://u:p@db.example.com:5432/x"])

    assert stopped.value.code == 2
    assert "only runs against this machine" in capsys.readouterr().err


def test_the_password_is_never_printed(monkeypatch, capsys):
    monkeypatch.setattr(dl, "measure", lambda *args: _result())

    assert dl.main(["--url", "postgresql+psycopg://gamepicker:topsecret@127.0.0.1:6432/gamepicker"]) == 0

    out = capsys.readouterr().out
    assert "topsecret" not in out and "127.0.0.1:6432/gamepicker" in out


@pytest.mark.parametrize("flag", ["--connections", "--queries", "--concurrent"])
def test_a_count_below_one_is_refused(flag, capsys):
    assert dl.main(["--url", "sqlite:///:memory:", flag, "0"]) == 2
    assert "at least 1" in capsys.readouterr().err