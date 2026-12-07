from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch
import pytest

import config
import warera_client
from warera_client import WarEraClient


REPO_ROOT = Path(__file__).resolve().parent.parent
API_DIR = REPO_ROOT / "api"
SUITE_DIR = REPO_ROOT / "warera_suite"


def test_market_proxy_always_used_even_when_proxy_market_only_enabled(monkeypatch):
    monkeypatch.setenv("WARERA_PROXY", "socks5://127.0.0.1:1080")
    monkeypatch.setenv("PROXY_MARKET_ONLY", "true")

    assert config.get_market_proxy() == "socks5://127.0.0.1:1080"
    assert config.get_api_proxy() is None

    monkeypatch.setenv("PROXY_MARKET_ONLY", "false")
    assert config.get_market_proxy() == "socks5://127.0.0.1:1080"
    assert config.get_api_proxy() == "socks5://127.0.0.1:1080"


@pytest.mark.anyio
async def test_equip_client_uses_market_proxy_and_disables_trust_env(monkeypatch):
    monkeypatch.setenv("WARERA_PROXY", "socks5://127.0.0.1:1080")
    monkeypatch.setenv("PROXY_MARKET_ONLY", "true")

    captured_kwargs = []

    def fake_async_client(**kwargs):
        captured_kwargs.append(kwargs)
        mock_instance = MagicMock()
        mock_instance.is_closed = False
        mock_instance.aclose = AsyncMock()
        return mock_instance

    with patch.object(warera_client.httpx, "AsyncClient", side_effect=fake_async_client):
        client = WarEraClient(api_key="test_key")

        await client.get_equip_client()
        equip_kwargs = captured_kwargs[-1]
        assert equip_kwargs["proxy"] == "socks5://127.0.0.1:1080"
        assert equip_kwargs["trust_env"] is False

        await client.get_client()
        api_kwargs_market_only = captured_kwargs[-1]
        assert api_kwargs_market_only["proxy"] is None
        assert api_kwargs_market_only["trust_env"] is False

        monkeypatch.setenv("PROXY_MARKET_ONLY", "false")
        client2 = WarEraClient(api_key="test_key")
        await client2.get_client()
        api_kwargs_full_proxy = captured_kwargs[-1]
        assert api_kwargs_full_proxy["proxy"] == "socks5://127.0.0.1:1080"
        assert api_kwargs_full_proxy["trust_env"] is False


@pytest.mark.anyio
async def test_get_equipment_offers_routes_strictly_through_equip_client(monkeypatch):
    monkeypatch.setenv("WARERA_PROXY", "socks5://127.0.0.1:1080")
    client = WarEraClient(api_key="test_key")

    mock_resp = MagicMock()
    mock_resp.raise_for_status = MagicMock()
    mock_resp.json.return_value = {"result": {"data": {"items": [], "nextCursor": None}}}

    mock_equip_http = MagicMock()
    mock_equip_http.post = AsyncMock(return_value=mock_resp)

    client.get_equip_client = AsyncMock(return_value=mock_equip_http)
    client.get_client = AsyncMock(side_effect=AssertionError("Market offers must NEVER use get_client()"))

    offers = await client.get_equipment_offers("sniper", allow_on_demand=True)
    assert offers == []
    client.get_equip_client.assert_awaited_once()
    mock_equip_http.post.assert_awaited_once()

    # When scanner is disabled and allow_on_demand=False, no HTTP call should happen
    monkeypatch.setenv("ENABLE_EQUIPMENT_SCANNER", "false")
    client2 = WarEraClient(api_key="test_key")
    client2.get_equip_client = AsyncMock(side_effect=AssertionError("Should not open equip client when disabled"))
    client2.get_client = AsyncMock(side_effect=AssertionError("Should not open api client when disabled"))
    assert await client2.get_equipment_offers("sniper", allow_on_demand=False) == []


@pytest.mark.anyio
async def test_equipment_offers_and_equip_client_fail_closed_without_proxy(monkeypatch):
    monkeypatch.setenv("WARERA_PROXY", "")
    monkeypatch.setenv("ENABLE_EQUIPMENT_SCANNER", "true")

    with patch.object(
        warera_client.httpx,
        "AsyncClient",
        side_effect=AssertionError("Must NEVER instantiate AsyncClient for market without proxy"),
    ):
        client = WarEraClient(api_key="test_key")
        with pytest.raises(RuntimeError, match="WARERA_PROXY"):
            await client.get_equip_client()

        offers = await client.get_equipment_offers("sniper", allow_on_demand=True)
        assert offers == []


def test_no_production_module_bypasses_equip_client_for_market():
    for py_file in sorted(API_DIR.glob("*.py")):
        if py_file.name.startswith("test_") or py_file.name == "warera_client.py":
            continue
        text = py_file.read_text(encoding="utf-8")
        assert "itemOffer.getItemOffers" not in text, (
            f"{py_file.name} must not call itemOffer.getItemOffers directly; use WarEraClient.get_equipment_offers()"
        )
        if py_file.name != "config.py":
            assert "api6.warera.io" not in text, (
                f"{py_file.name} must not hardcode api6.warera.io; use WarEraClient.get_equipment_offers()"
            )

    sync_history_text = (API_DIR / "sync_history.py").read_text(encoding="utf-8")
    assert "proxy=config.get_api_proxy()" in sync_history_text
    assert "trust_env=False" in sync_history_text


def test_ha_addon_proxy_config_warp_and_kill_switch_intact():
    config_yaml = (SUITE_DIR / "config.yaml").read_text(encoding="utf-8")
    for key in ("use_warp_proxy", "warera_proxy", "proxy_market_only", "require_proxy"):
        assert key in config_yaml, f"Missing {key} in warera_suite/config.yaml"

    run_sh = (SUITE_DIR / "run.sh").read_text(encoding="utf-8")
    assert 'WARERA_PROXY="socks5://127.0.0.1:1080"' in run_sh
    assert "wireproxy" in run_sh

    ha_launcher = (SUITE_DIR / "ha_launcher.py").read_text(encoding="utf-8")
    assert "require_proxy" in ha_launcher
    assert "sys.exit(1)" in ha_launcher
    assert "outbound_ip == direct_ip" in ha_launcher

    dockerfile = (SUITE_DIR / "Dockerfile").read_text(encoding="utf-8")
    assert "wgcf" in dockerfile
    assert "wireproxy" in dockerfile

    for req_path in (API_DIR / "requirements.txt", SUITE_DIR / "requirements.txt"):
        req_text = req_path.read_text(encoding="utf-8")
        assert "httpx[socks]" in req_text, f"Missing httpx[socks] in {req_path}"
