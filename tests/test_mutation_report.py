import pytest

from mutation.report import summarise

RESULTS = "    app.a.x_f__mutmut_1: killed\n    app.a.x_f__mutmut_2: survived\n"


@pytest.mark.parametrize(("minimum", "passed"), [(50, True), (51, False)])
def test_the_score_must_reach_the_minimum(minimum, passed):
    report, result = summarise(RESULTS, minimum)
    assert result is passed
    assert f"**1 of 2** small breaks in the app: **50%** (minimum {minimum}%)" in report
    assert report.endswith("| `app.a.x_f` | 1 |")


@pytest.mark.parametrize(
    ("results", "message"),
    [("", "There are no mutants"), ("a: not checked", "Unexpected result: a: not checked")],
)
def test_an_incomplete_run_is_an_error(results, message):
    with pytest.raises(ValueError) as error:
        summarise(results, 0)
    assert str(error.value) == message
