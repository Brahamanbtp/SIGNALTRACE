"""Scaffold smoke tests for SIGNALTRACE."""

import signaltrace


def test_package_version() -> None:
    """Verify the package imports and exposes a semantic version string."""
    assert isinstance(signaltrace.__version__, str)
    assert signaltrace.__version__ == "0.1.0"
