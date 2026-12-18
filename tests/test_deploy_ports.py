import pytest

from deploy.stack import service_ports


def test_service_ports_keep_existing_defaults(monkeypatch):
    monkeypatch.delenv("WEB_PORT", raising=False)
    monkeypatch.delenv("WEB_API_PORT", raising=False)
    assert service_ports() == (3000, 8000)


def test_service_ports_allow_shared_host_values(monkeypatch):
    monkeypatch.setenv("WEB_PORT", "3100")
    monkeypatch.setenv("WEB_API_PORT", "8100")
    assert service_ports() == (3100, 8100)


def test_service_ports_must_be_distinct(monkeypatch):
    monkeypatch.setenv("WEB_PORT", "8100")
    monkeypatch.setenv("WEB_API_PORT", "8100")
    with pytest.raises(RuntimeError, match="must differ"):
        service_ports()


@pytest.mark.parametrize("value", ["zero", "0", "65536"])
def test_service_ports_reject_invalid_values(monkeypatch, value):
    monkeypatch.setenv("WEB_PORT", value)
    monkeypatch.setenv("WEB_API_PORT", "8100")
    with pytest.raises(RuntimeError):
        service_ports()
