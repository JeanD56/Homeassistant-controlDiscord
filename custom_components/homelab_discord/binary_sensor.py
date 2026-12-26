"""État du bot : connecté à Discord ou non ; indisponible quand le bot ne répond pas."""
from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.const import CONF_URL, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import CoordinateurBot, EntreeBot


async def async_setup_entry(hass: HomeAssistant, entree: EntreeBot, ajouter: AddConfigEntryEntitiesCallback) -> None:
    ajouter([ConnexionDiscord(entree.runtime_data)])


class ConnexionDiscord(CoordinatorEntity[CoordinateurBot], BinarySensorEntity):
    _attr_has_entity_name = True
    _attr_translation_key = "connexion_discord"
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinateur: CoordinateurBot) -> None:
        super().__init__(coordinateur)
        entree = coordinateur.config_entry
        self._attr_unique_id = f"{entree.entry_id}_connexion_discord"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entree.entry_id)},
            name="Bot Discord",
            entry_type=DeviceEntryType.SERVICE,
            configuration_url=entree.data[CONF_URL],
        )

    @property
    def is_on(self) -> bool:
        return self.coordinator.data["pret"]
