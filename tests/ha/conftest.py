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


@pytest.fixture(autouse=True)
def no_real_dns_port():
    """Der Mini-DNS bindet in Tests an einen freien Port statt an Port 53."""
    from custom_components.reef_factory.ato import dns

    original = dns.DnsHelper.start

    async def start(self, host="127.0.0.1", port=0):
        return await original(self, "127.0.0.1", 0)

    with patch.object(dns.DnsHelper, "start", start):
        yield
