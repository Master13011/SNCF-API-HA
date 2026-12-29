"""Helpers for component."""

import re
import unicodedata
from datetime import datetime
from typing import Any

from homeassistant.util import dt as dt_util


def parse_datetime(dt_str: str | None) -> datetime | None:
    """Parse string to datetime.

    Parameters
    ----------
    dt_str : str | None

    Returns
    -------
    datetime | None
    """
    if not dt_str:
        return None

    try:
        dt = dt_util.parse_datetime(dt_str)
        return dt_util.as_local(dt) if dt else None
    except (ValueError, TypeError):
        return None


def format_time(dt_str: str) -> str:
    """Format a Navitia datetime string as dd/mm/YYYY - HH:MM.

    Parameters
    ----------
    dt_str : str

    Returns
    -------
    str
    """
    dt = parse_datetime(dt_str)
    return dt.strftime("%d/%m/%Y - %H:%M") if dt else "N/A"


def get_train_num(journey: dict[str, Any]) -> str:
    """Extract the commercial train number from a journey.

    Parameters
    ----------
    journey : dict[str | Any]

    Returns
    -------
    str
    """
    # ---------------------------------------------------------
    # 1. Le journey peut directement contenir le numéro
    # ---------------------------------------------------------
    trip_num = journey.get("trip_short_name")

    if trip_num:
        return str(trip_num)

    # ---------------------------------------------------------
    # 2. Cherche dans les sections
    #
    # Les nouveaux trajets peuvent avoir par exemple :
    #
    # section[0] = crow_fly / walking
    # section[1] = public_transport
    # section[2] = crow_fly / walking
    #
    # Il ne faut donc plus supposer que sections[0] est le train.
    # ---------------------------------------------------------
    sections = journey.get("sections", [])

    if not isinstance(sections, list):
        return ""

    # ---------------------------------------------------------
    # 3. Priorité aux sections public_transport
    # ---------------------------------------------------------
    for section in sections:
        if not isinstance(section, dict):
            continue

        if section.get("type") != "public_transport":
            continue

        infos = section.get("display_informations", {})

        if not isinstance(infos, dict):
            continue

        trip_num = infos.get("trip_short_name")

        if trip_num:
            return str(trip_num)

        trip_num = infos.get("num")

        if trip_num:
            return str(trip_num)

    # ---------------------------------------------------------
    # 4. Fallback : chercher dans n'importe quelle section
    #
    # Utile pour conserver la compatibilité avec les anciens
    # formats de réponse API.
    # ---------------------------------------------------------
    for section in sections:
        if not isinstance(section, dict):
            continue

        infos = section.get("display_informations", {})

        if not isinstance(infos, dict):
            continue

        trip_num = infos.get("trip_short_name")

        if trip_num:
            return str(trip_num)

        trip_num = infos.get("num")

        if trip_num:
            return str(trip_num)

    # ---------------------------------------------------------
    # 5. Aucun numéro trouvé
    # ---------------------------------------------------------
    return ""


def get_duration(journey: dict[str, Any]) -> int:
    """Compute journey duration in minutes.

    Parameters
    ----------
    journey : dict[str | Any]

    Returns
    -------
    int
    """
    dep = parse_datetime(journey.get("departure_date_time", ""))

    arr = parse_datetime(journey.get("arrival_date_time", ""))

    if dep and arr:
        return int((arr - dep).total_seconds() / 60)

    return 0


def attach_disruptions(journeys: list, disruptions: list) -> None:
    """Link the response-level disruptions to the journeys they affect.

    Parameters
    ----------
    journeys : list
    disruptions : list

    Returns
    -------
    None
    """
    by_id = {}
    for disruption in disruptions:
        if not isinstance(disruption, dict):
            continue
        for key in ("id", "disruption_id", "impact_id"):
            if disruption.get(key):
                by_id[disruption[key]] = disruption

    for journey in journeys:
        if not isinstance(journey, dict):
            continue
        found = []
        for section in journey.get("sections") or []:
            if not isinstance(section, dict):
                continue
            display = section.get("display_informations")
            links = list(section.get("links") or [])
            if isinstance(display, dict):
                links += display.get("links") or []
            for link in links:
                if not isinstance(link, dict) or link.get("type") != "disruption":
                    continue
                disruption = by_id.get(link.get("id"))
                if disruption is not None and disruption not in found:
                    found.append(disruption)
        journey["disruptions"] = found


def disruption_summary(journey: dict) -> dict:
    """Return the cause, effect and message of a journey's main disruption.

    Cause and message fall back to Gares & Connexions, because the SNCF API
    often leaves them empty since its NeTEx/SIRI switch.

    Parameters
    ----------
    journey : dict

    Returns
    -------
    dict
    """
    summary = {
        "disruption_cause": journey.get("gc_cause"),
        "disruption_effect": None,
        "disruption_message": journey.get("gc_message"),
    }
    disruptions = journey.get("disruptions") or []
    if not disruptions:
        return summary
    main = disruptions[0]
    cause = main.get("cause") or None
    if not cause:
        for impacted in main.get("impacted_objects") or []:
            for stop in impacted.get("impacted_stops") or []:
                if stop.get("cause"):
                    cause = stop["cause"]
                    break
            if cause:
                break
    severity = main.get("severity") or {}
    messages = main.get("messages") or []
    message = messages[0].get("text") if messages else None
    summary["disruption_cause"] = cause or summary["disruption_cause"]
    summary["disruption_effect"] = severity.get("effect")
    summary["disruption_message"] = message or summary["disruption_message"]
    return summary


def gc_train_information(information: Any) -> list[dict[str, Any]]:
    """Return train information without disruption messages.

    Disruption entries are exposed separately as the disruption message.
    """
    if not isinstance(information, list):
        return []
    return [
        {
            key: value
            for key, value in message.items()
            if key
            in (
                "value",
                "source",
                "category",
                "startdate",
                "enddate",
                "typeImpact",
                "LibelTypeMessage",
                "contentLanguage",
            )
            and value not in (None, "")
        }
        for message in information
        if isinstance(message, dict)
        and message.get("value")
        and str(message.get("category", "")).upper() != "PERTURBATION"
    ]


def gc_disruption_info(*sources: Any) -> tuple[str | None, str | None]:
    """Return the (cause, message) published by Gares & Connexions.

    The first source with a French disruption message wins. The cause is the
    text after "Cause :"; it stays None when the message has no such label.

    Parameters
    ----------
    sources : Any

    Returns
    -------
    tuple[str | None | str | None]
    """
    for source in sources:
        if not isinstance(source, dict):
            continue
        infos = source.get("shortTermInformations")
        texts: list[str] = []
        for info in infos if isinstance(infos, list) else []:
            if (
                not isinstance(info, dict)
                or info.get("category") != "PERTURBATION"
                or info.get("contentLanguage") not in (None, "fr")
                or not isinstance(info.get("value"), str)
            ):
                continue
            # split() also collapses the non-breaking spaces used by the feed.
            text = " ".join(info["value"].split())
            if text and text not in texts:
                texts.append(text)
        if not texts:
            continue
        causes = (text.partition("Cause :")[2].strip(" .") for text in texts)
        return next(filter(None, causes), None), " ".join(texts)
    return None, None


# ---------------------------------------------------------------------------
# UIC des gares
#
# Depuis le nouveau référentiel SNCF (NeTEx), les identifiants ressemblent à
#   stop_point:SNC:VSP:FR::LMU:6c1a3b10-cb0a-11e8-8bfa-f784c1c7c611:
# et ne contiennent plus le code UIC. Celui-ci est fourni dans la liste
# ``codes`` de l'objet : {"type": "UIC", "value": "87756056"}.
# ---------------------------------------------------------------------------

_UIC_CODE_TYPES = {"uic", "uic8", "uic_code"}
# Ni lettre ni chiffre avant, ni lettre/chiffre/tiret après : accepte les anciens
# IDs ("stop_area:SNCF:87686006", "...Train-87686006") mais pas le début d'un UUID
# NeTEx ("91653280-cb0a-...", suivi d'un tiret).
_UIC_IN_ID = re.compile(r"(?<![0-9A-Za-z])([0-9]{8}|00[0-9]{8})(?![0-9A-Za-z-])")


def _normalize_uic(value: Any) -> str | None:
    """Return the UIC as 7-8 digits without leading zeros, or None.

    Parameters
    ----------
    value : Any

    Returns
    -------
    str | None
    """
    digits = re.sub(r"\D", "", str(value or "")).lstrip("0")
    return digits if 7 <= len(digits) <= 8 else None


def uic_from_codes(codes: Any) -> str | None:
    """Return the UIC found in a Navitia ``codes`` list.

    Parameters
    ----------
    codes : Any

    Returns
    -------
    str | None
    """
    if not isinstance(codes, list):
        return None
    for code in codes:
        if not isinstance(code, dict):
            continue
        if str(code.get("type", "")).casefold() in _UIC_CODE_TYPES:
            uic = _normalize_uic(code.get("value"))
            if uic:
                return uic
    return None


def stop_identifiers(place: Any) -> list[str]:
    """Return every stop_point / stop_area / place id carried by a place.

    Parameters
    ----------
    place : Any

    Returns
    -------
    list[str]
    """
    if not isinstance(place, dict):
        return []
    ids: list[str] = []
    for obj in (
        place,
        place.get("stop_point"),
        place.get("stop_area"),
    ):
        if (
            isinstance(obj, dict)
            and isinstance(obj.get("id"), str)
            and obj["id"] not in ids
        ):
            ids.append(obj["id"])
    return ids


# Gares dont l'API SNCF ne fournit pas de code UIC (gares hors France, p. ex.
# Monaco). Clé : identifiant NeTEx (partie UUID) ou nom de gare normalisé.
_UIC_FALLBACK_BY_NETEX = {
    "91653280-cb0a-11e8-8bfa-f784c1c7c611": "87756403",  # Monaco-Monte-Carlo
}
_UIC_FALLBACK_BY_NAME = {
    "monaco monte carlo": "87756403",
    "ventimiglia": "83045013",
    "vintimille": "83045013",
    "geneve cornavin": "85010082",
    "geneve": "85010082",
    "basel sbb": "85000109",
    "bale sbb": "85000109",
    "bale cff": "85000109",
    "basel st johann": "87187930",
}


def _normalize_name(name: str) -> str:
    """Normalize a station name: no accents, case, dots, hyphens or '(City)'.

    Parameters
    ----------
    name : str

    Returns
    -------
    str
    """
    text = unicodedata.normalize("NFKD", name)
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = re.sub(r"\s*\(.*?\)\s*", " ", text)
    text = text.replace("-", " ").replace(".", " ")
    return " ".join(text.casefold().split())


def _fallback_uic(place: dict) -> str | None:
    """Return a known UIC for stations that carry none in the API.

    Parameters
    ----------
    place : dict

    Returns
    -------
    str | None
    """
    for identifier in stop_identifiers(place):
        for uuid, uic in _UIC_FALLBACK_BY_NETEX.items():
            if uuid in identifier:
                return uic
    for obj in (place.get("stop_point"), place):
        name = obj.get("name") if isinstance(obj, dict) else None
        if isinstance(name, str):
            key = _normalize_name(name)
            if key in _UIC_FALLBACK_BY_NAME:
                return _UIC_FALLBACK_BY_NAME[key]
    return None


def get_stop_uic(place: Any) -> str | None:
    """Extract the UIC of a journey section ``from`` / ``to`` place.

    Order: ``codes`` of the stop_point, of the stop_area, of the place itself,
    then (legacy IDs) an 8-digit UIC embedded in one of the identifiers.

    Parameters
    ----------
    place : Any

    Returns
    -------
    str | None
    """
    if not isinstance(place, dict):
        return None
    for obj in (place.get("stop_point"), place.get("stop_area"), place):
        if isinstance(obj, dict):
            uic = uic_from_codes(obj.get("codes"))
            if uic:
                return uic
    known = _fallback_uic(place)
    if known:
        return known
    for identifier in stop_identifiers(place):
        found = _UIC_IN_ID.search(identifier)
        if found:
            return found.group(1).lstrip("0")
    return None


# ---------------------------------------------------------------------------
# Config flow : gares uniquement, heures HH:MM
# ---------------------------------------------------------------------------


def is_station_place(place: Any) -> bool:
    """Return whether a search result represents a station.

    L'API renvoie aussi des communes (admin:), adresses et lieux d'intérêt,
    même quand on demande ``type[]=stop_point``.

    Parameters
    ----------
    place : Any

    Returns
    -------
    bool
    """
    if not isinstance(place, dict):
        return False
    identifier = place.get("id")
    if not isinstance(identifier, str):
        return False
    if place.get("embedded_type") in ("stop_point", "stop_area"):
        return True
    return identifier.startswith(("stop_point:", "stop_area:"))


def station_label(place: dict) -> str:
    """Libellé lisible d'une gare : « Nom (Ville) – UIC 8775xxxx ».

    Parameters
    ----------
    place : dict

    Returns
    -------
    str
    """
    name = str(place.get("name") or place.get("id") or "")
    uic = get_stop_uic(place)
    return f"{name} – UIC {uic}" if uic else name


def parse_hhmm(value: Any) -> tuple[int, int]:
    """Parse "HH:MM" ou "HH:MM:SS" en (heure, minute).

    Parameters
    ----------
    value : Any

    Returns
    -------
    tuple[int | int]

    Raises
    ------
    ValueError
        If len(parts) < 2
    ValueError
        If not (0 <= hour <= 23 and 0 <= minute <= 59)
    """
    parts = str(value).strip().split(":")
    if len(parts) < 2:
        raise ValueError(f"Heure invalide : {value!r}")
    hour, minute = int(parts[0]), int(parts[1])
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError(f"Heure invalide : {value!r}")
    return hour, minute


def normalize_hhmm(value: Any) -> str:
    """Normalise une heure en "HH:MM" (format stocké dans la configuration).

    Parameters
    ----------
    value : Any

    Returns
    -------
    str
    """
    hour, minute = parse_hhmm(value)
    return f"{hour:02d}:{minute:02d}"


_LEGACY_ID = re.compile(r"^stop_(?:area|point):SNCF:([0-9]{8})(?::|$)")


def legacy_uic(station_id: Any) -> str | None:
    """Return the UIC of a station identifier in the former SNCF format.

    Parameters
    ----------
    station_id : Any

    Returns
    -------
    str | None
    """
    match = _LEGACY_ID.match(str(station_id or ""))
    return match.group(1) if match else None


def get_transport_section(journey: dict[str, Any]) -> dict[str, Any]:
    """Return the public transport section of a journey.

    Parameters
    ----------
    journey : dict[str | Any]

    Returns
    -------
    dict[str | Any]
        The first public transport section, else the first section, else empty.
    """
    sections = journey.get("sections", [])
    if not isinstance(sections, list):
        return {}
    for section in sections:
        if isinstance(section, dict) and section.get("type") == "public_transport":
            return section
    for section in sections:
        if isinstance(section, dict):
            return section
    return {}


def journey_delay_minutes(journey: dict[str, Any]) -> int:
    """Return the delay at arrival, in minutes.

    Parameters
    ----------
    journey : dict[str | Any]

    Returns
    -------
    int
    """
    arrival = parse_datetime(journey.get("arrival_date_time", ""))
    planned = parse_datetime(
        get_transport_section(journey).get("base_arrival_date_time", "")
    )
    if not arrival or not planned:
        return 0
    return int((arrival - planned).total_seconds() / 60)


def is_cancelled(journey: dict[str, Any]) -> bool:
    """Return whether the journey is cancelled.

    Parameters
    ----------
    journey : dict[str | Any]

    Returns
    -------
    bool
    """
    return (
        str(journey.get("status", "")).upper()
        in {"NO_SERVICE", "CANCELLED", "CANCELED"}
        or disruption_summary(journey)["disruption_effect"] == "NO_SERVICE"
    )
