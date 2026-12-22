"""A minimal real Home Assistant core, without the third-party test plugin."""
import asyncio
from pathlib import Path

import homeassistant  # noqa: F401 - must come before anything that imports httpx
import pytest
from homeassistant import bootstrap, config_entries, loader
from homeassistant.core import HomeAssistant


@pytest.fixture
async def hass(tmp_path):
    (tmp_path / "custom_components").symlink_to(Path(__file__).parents[1] / "custom_components")
    hass = HomeAssistant(str(tmp_path))
    hass.config.skip_pip = True
    errors = []
    asyncio.get_running_loop().set_exception_handler(lambda _l, c: errors.append(c))
    loader.async_setup(hass)
    hass.config_entries = config_entries.ConfigEntries(hass, {})
    await bootstrap.async_load_base_functionality(hass)
    hass.config_entries._initialized.set()
    await hass.async_start()
    yield hass
    await hass.async_stop(force=True)
    assert not errors
