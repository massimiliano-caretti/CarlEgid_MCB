import pytest

from cli import main
from geo.routes import total_km


def test_route_and_cli():
    assert total_km([(0, 0), (0, 1), (0, 2)]) == pytest.approx(2 * 111.19, abs=0.5)
    assert main(["0", "0", "0", "1"]) == "111.2 km"
