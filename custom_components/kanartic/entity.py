"""What every Kanartic entity shares."""

from __future__ import annotations

from homeassistant.helpers.device_registry import CONNECTION_NETWORK_MAC, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .coordinator import KanarticCoordinator


class KanarticEntity(CoordinatorEntity[KanarticCoordinator]):
    _attr_has_entity_name = True

    def __init__(self, coordinator: KanarticCoordinator, key: str) -> None:
        super().__init__(coordinator)
        entry = coordinator.config_entry
        base = entry.unique_id or entry.entry_id
        self._attr_unique_id = f"{base}-{key}"
        self._attr_translation_key = key
        self._attr_device_info = DeviceInfo(
            identifiers={("kanartic", base)},
            name=entry.title,
            manufacturer="Kanartic",
            configuration_url=f"http://{coordinator.client.host}/",
        )
        if base.startswith("c6-"):
            mac = base[3:].lower()
            self._attr_device_info["connections"] = {
                (CONNECTION_NETWORK_MAC, ":".join(mac[i : i + 2] for i in range(0, 12, 2)))
            }

    @property
    def available(self) -> bool:
        # err is -1 until the heat pump has answered the dongle at least once.
        return super().available and self.coordinator.data.get("err", -1) >= 0
