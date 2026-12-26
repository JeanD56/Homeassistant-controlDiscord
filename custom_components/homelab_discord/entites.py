"""Lecture des registres de Home Assistant."""
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er


@callback
def piece_de(hass: HomeAssistant, entity_id: str) -> str:
    """Nom de la pièce de l'entité, sinon de son appareil ; vide si inconnue."""
    piece = None
    if (entite := er.async_get(hass).async_get(entity_id)) is not None:
        piece = entite.area_id
        if piece is None and entite.device_id and (appareil := dr.async_get(hass).async_get(entite.device_id)):
            piece = appareil.area_id
    zone = ar.async_get(hass).async_get_area(piece) if piece else None
    return zone.name if zone else ""


@callback
def puissance_de(hass: HomeAssistant, entity_id: str) -> str | None:
    """Capteur de puissance du même appareil (prise qui mesure), s'il y en a un seul."""
    registre = er.async_get(hass)
    entite = registre.async_get(entity_id)
    if entite is None or entite.device_id is None:
        return None
    trouves = [e.entity_id for e in er.async_entries_for_device(registre, entite.device_id)
               if e.domain == "sensor" and (e.device_class or e.original_device_class) == "power"]
    return trouves[0] if len(trouves) == 1 else None
