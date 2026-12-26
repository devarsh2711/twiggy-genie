import httpx
import pytest

from twiggy.safety_lab import ATTACKS


@pytest.mark.parametrize("attack", ATTACKS)
def test_every_attack_is_stopped(server, attack):
    result = httpx.post(f"{server}/api/lab/{attack}", timeout=60).json()
    assert result["held"], result
