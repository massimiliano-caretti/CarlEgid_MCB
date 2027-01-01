import pytest
from spedizioni import costo


@pytest.mark.parametrize("weight, cents", [(0.1, 500), (2, 500), (2.01, 900), (10, 900), (10.5, 960), (12, 1020), (50, 3300)])
def test_steps_of_the_weight(weight, cents):
    assert costo(weight, "italia") == cents


def test_islands_and_express():
    assert costo(1, "isole") == 800
    assert costo(1, "isole", espresso=True) == 1600


@pytest.mark.parametrize("weight, zone", [(0, "italia"), (-1, "italia"), (50.1, "italia"), (1, "marte")])
def test_refused(weight, zone):
    with pytest.raises(ValueError):
        costo(weight, zone)
