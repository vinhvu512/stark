import pytest

from arf.workers.harness.claude_code.container.docker_client import is_supported_version


@pytest.mark.parametrize(
    ("version", "is_supported"),
    [
        ("28.0.0", True),
        ("28.5.2", True),
        ("28.0.0-rc.1", True),
        ("29.0.1+dfsg", True),
        ("27.5.1", False),
        ("5.2.0", False),
        ("28", False),
        ("", False),
        ("dev", False),
    ],
)
def test_only_engine_28_or_newer_is_supported(version: str, is_supported: bool) -> None:
    assert is_supported_version(version) is is_supported
