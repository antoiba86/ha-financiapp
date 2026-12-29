import pytest

from check_version import find_problems, read_version

OLD_CONFIG = 'name: X\nversion: "0.9.0"\n'
NEW_CONFIG = 'name: X\nversion: "0.10.0"\n'
OLD_LOG = "# Changelog\n\n## 0.9.0\n\n- Old.\n"
NEW_LOG = "# Changelog\n\n## 0.10.0\n\n- New.\n\n## 0.9.0\n\n- Old.\n"
CODE = {"home_finance/app/main.py"}


@pytest.mark.parametrize(
    ("changed", "config", "changelog", "problems"),
    [
        (set(), OLD_CONFIG, OLD_LOG, []),
        (CODE, NEW_CONFIG, NEW_LOG, []),
        ({"home_finance/DOCS.md"}, OLD_CONFIG, OLD_LOG, []),
        (
            CODE,
            OLD_CONFIG,
            OLD_LOG,
            ["The app changed, but the version is still 0.9.0: home_finance/app/main.py"],
        ),
        (CODE, NEW_CONFIG, OLD_LOG, ["The first CHANGELOG section must be 0.10.0."]),
        (
            CODE,
            NEW_CONFIG,
            NEW_LOG.replace("- Old.", "- Old.\n- Late."),
            ["CHANGELOG section 0.9.0 is already on the base branch."],
        ),
    ],
)
def test_find_problems(changed, config, changelog, problems):
    assert find_problems(changed, OLD_CONFIG, config, OLD_LOG, changelog) == problems


def test_a_lower_version_is_a_problem():
    assert find_problems(CODE, NEW_CONFIG, OLD_CONFIG, OLD_LOG, OLD_LOG) == [
        "Version 0.9.0 is lower than the one on the base branch."
    ]


def test_a_missing_version_is_an_error():
    with pytest.raises(ValueError, match=r"^config\.yaml has no version like 1\.2\.3$"):
        read_version("name: X\n")
