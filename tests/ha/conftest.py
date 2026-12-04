from unittest.mock import patch

import pytest


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


@pytest.fixture(autouse=True)
def no_network_scan():
    """Kein echter Netzwerkscan in Tests; einzelne Tests ersetzen dies selbst."""
    with patch("custom_components.reef_factory.flare.scan.find_flares", return_value=[]):
        yield
