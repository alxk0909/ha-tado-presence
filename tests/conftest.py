import pytest

# Import first, so the test harness's own custom_components does not shadow ours.
import custom_components.tado_presence  # noqa: F401


@pytest.fixture(autouse=True)
def _custom(enable_custom_integrations, hass_storage):
    yield
