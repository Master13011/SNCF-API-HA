"""Tests for disruption and composition helpers."""

from custom_components.sncf_trains.helpers import (
    attach_disruptions,
    disruption_summary,
    gc_disruption_info,
)
from custom_components.sncf_trains.rolling_stock import analyser_composition


def test_attach_and_summarize_disruption():
    journey = {
        "sections": [
            {"display_informations": {"links": [{"type": "disruption", "id": "d1"}]}}
        ]
    }
    attach_disruptions(
        [journey],
        [
            {
                "id": "d1",
                "severity": {"effect": "SIGNIFICANT_DELAYS"},
                "messages": [{"text": "Trafic perturbe"}],
                "impacted_objects": [
                    {
                        "impacted_stops": [
                            {"cause": ""},
                            {"cause": "Sortie tardive du depot"},
                        ]
                    }
                ],
            }
        ],
    )
    assert disruption_summary(journey) == {
        "disruption_cause": "Sortie tardive du depot",
        "disruption_effect": "SIGNIFICANT_DELAYS",
        "disruption_message": "Trafic perturbe",
    }


def test_no_disruption():
    journey = {"sections": []}
    attach_disruptions([journey], [])
    assert disruption_summary(journey)["disruption_cause"] is None


def test_repeated_trainset_counted_once():
    result = analyser_composition([{"numeroAffectation": "0SSCA-B85075"}] * 4)
    assert result["train_units"] == 1
    assert result["train_cars"] == 6


def test_two_distinct_trainsets():
    result = analyser_composition(
        [
            {"numeroAffectation": "0SSCA-B85075"},
            {"numeroAffectation": "0SSCA-B85077"},
        ]
    )
    assert result["train_units"] == 2
    assert result["train_cars"] == 12


def test_get_stop_uic_from_codes_new_netex_ids():
    from custom_components.sncf_trains.helpers import get_stop_uic

    place = {
        "id": "stop_point:SNC:VSP:FR::LMU:6c1a3b10-cb0a-11e8-8bfa-f784c1c7c611:",
        "stop_point": {
            "id": "stop_point:SNC:VSP:FR::LMU:6c1a3b10-cb0a-11e8-8bfa-f784c1c7c611:",
            "codes": [
                {"type": "UIC", "value": "87756056"},
                {"type": "source", "value": "FR::LMU:6c1a3b10:"},
            ],
        },
    }
    assert get_stop_uic(place) == "87756056"


def test_get_stop_uic_legacy_id_and_missing():
    from custom_components.sncf_trains.helpers import get_stop_uic

    assert get_stop_uic({"id": "stop_point:SNCF:87756056:Train"}) == "87756056"
    assert (
        get_stop_uic({"id": "stop_point:SNC:VSP:FR::LMU:6c1a3b10-cb0a-11e8:"}) is None
    )
    assert get_stop_uic(None) is None


def test_get_stop_uic_monaco_fallback():
    from custom_components.sncf_trains.helpers import get_stop_uic

    place = {
        "id": "stop_point:SNC:VSP:FR::LMO:91653280-cb0a-11e8-8bfa-f784c1c7c611:",
        "name": "Monaco-Monte-Carlo (Monaco)",
        "stop_point": {
            "id": "stop_point:SNC:VSP:FR::LMO:91653280-cb0a-11e8-8bfa-f784c1c7c611:",
            "name": "Monaco-Monte-Carlo",
            "codes": [{"type": "source", "value": "FR::LMO:91653280:"}],
        },
    }
    assert get_stop_uic(place) == "87756403"
    assert get_stop_uic({"name": "Monaco-Monte-Carlo (Monaco)"}) == "87756403"


def test_get_stop_uic_ignores_uuid_digits():
    from custom_components.sncf_trains.helpers import get_stop_uic

    assert (
        get_stop_uic(
            {"id": "stop_point:SNC:VSP:FR::LMU:69967660-cb0a-11e8-8bfa-f784c1c7c611:"}
        )
        is None
    )


def test_get_stop_uic_ventimiglia_fallback():
    from custom_components.sncf_trains.helpers import get_stop_uic

    assert get_stop_uic({"name": "Ventimiglia (Ventimiglia)"}) == "83045013"
    assert get_stop_uic({"stop_point": {"name": "Vintimille"}}) == "83045013"


def test_get_stop_uic_border_stations_by_name():
    from custom_components.sncf_trains.helpers import get_stop_uic

    assert get_stop_uic({"name": "Genève-Cornavin (Genève)"}) == "85010082"
    assert get_stop_uic({"name": "Basel SBB"}) == "85000109"
    assert get_stop_uic({"name": "Bâle SBB (Bâle)"}) == "85000109"
    assert get_stop_uic({"name": "Basel St. Johann"}) == "87187930"
    assert get_stop_uic({"name": "Nice-Ville (Nice)"}) is None


def test_get_stop_uic_legacy_ids_with_prefix():
    from custom_components.sncf_trains.helpers import get_stop_uic

    assert get_stop_uic({"id": "stop_point:OCE:SP:Train-87686006"}) == "87686006"
    assert get_stop_uic({"id": "stop_area:SNCF:87391003"}) == "87391003"


def test_is_station_place_filters_communes_addresses_and_poi():
    from custom_components.sncf_trains.helpers import is_station_place

    assert is_station_place(
        {"id": "stop_point:SNC:VSP:FR::LMU:6c1a3b10:", "embedded_type": "stop_point"}
    )
    assert is_station_place({"id": "stop_area:x"})
    assert not is_station_place(
        {"id": "admin:fr:06083", "embedded_type": "administrative_region"}
    )
    assert not is_station_place({"id": "3.04;42.55", "embedded_type": "address"})
    assert not is_station_place({"id": "poi:osm:1", "embedded_type": "poi"})
    assert not is_station_place(None)


def test_station_label_with_and_without_uic():
    from custom_components.sncf_trains.helpers import station_label

    with_uic = {
        "id": "stop_point:SNC:VSP:FR::LMU:69967660-cb0a-11e8-8bfa-f784c1c7c611:",
        "name": "Menton (Menton)",
        "stop_point": {"codes": [{"type": "UIC", "value": "87756486"}]},
    }
    assert station_label(with_uic) == "Menton (Menton) – UIC 87756486"
    assert station_label({"id": "stop_area:x", "name": "Lyon"}) == "Lyon"


def test_parse_and_normalize_hhmm():
    import pytest

    from custom_components.sncf_trains.helpers import normalize_hhmm, parse_hhmm

    assert parse_hhmm("07:05") == (7, 5)
    assert parse_hhmm("07:05:00") == (7, 5)
    assert normalize_hhmm("7:05:30") == "07:05"
    with pytest.raises(ValueError):
        parse_hhmm("25:00")
    with pytest.raises(ValueError):
        parse_hhmm("abc")


def _gc_info(value, category="PERTURBATION", language="fr"):
    return {"value": value, "category": category, "contentLanguage": language}


def test_gc_train_information_excludes_disruption_messages():
    from custom_components.sncf_trains.helpers import gc_train_information

    information = [
        {
            "value": "Un train en panne sur la ligne perturbe actuellement la circulation.",
            "category": "PERTURBATION",
            "contentLanguage": "fr",
        },
        {
            "value": "Le train dispose d'un service de restauration.",
            "category": "INFORMATION",
            "contentLanguage": "fr",
        },
    ]

    assert gc_train_information(information) == [
        {
            "value": "Le train dispose d'un service de restauration.",
            "category": "INFORMATION",
            "contentLanguage": "fr",
        }
    ]


def test_gc_disruption_info_extracts_the_labelled_cause():
    source = {
        "shortTermInformations": [
            _gc_info(
                "Votre train est retardé.\xa0 Cause : un défaut a été détecté\xa0à AGEN."
            )
        ]
    }
    assert gc_disruption_info(None, source) == (
        "un défaut a été détecté à AGEN",
        "Votre train est retardé. Cause : un défaut a été détecté à AGEN.",
    )


def test_gc_disruption_info_without_label_only_gives_the_message():
    source = {
        "shortTermInformations": [
            _gc_info("Le train est supprimé."),
            _gc_info("Le train est supprimé."),
            _gc_info("L'équipe à bord n'est pas complète."),
        ]
    }
    assert gc_disruption_info(source) == (
        None,
        "Le train est supprimé. L'équipe à bord n'est pas complète.",
    )


def test_gc_disruption_info_ignores_unusable_entries():
    source = {
        "shortTermInformations": [
            "bad",
            _gc_info(None),
            _gc_info("  "),
            _gc_info("Bar fermé", category="INFORMATION"),
            _gc_info("Cause: late train", language="en"),
        ]
    }
    assert gc_disruption_info(source, {"shortTermInformations": None}, {}) == (
        None,
        None,
    )


def test_summary_falls_back_to_gares_et_connexions():
    journey = {
        "gc_cause": "panne",
        "gc_message": "Cause : panne.",
        "disruptions": [
            {"severity": {"effect": "SIGNIFICANT_DELAYS"}, "cause": "", "messages": []}
        ],
    }
    assert disruption_summary(journey) == {
        "disruption_cause": "panne",
        "disruption_effect": "SIGNIFICANT_DELAYS",
        "disruption_message": "Cause : panne.",
    }
    assert disruption_summary({"gc_cause": "panne"})["disruption_cause"] == "panne"


def test_summary_prefers_the_sncf_api():
    journey = {
        "gc_cause": "panne",
        "gc_message": "Cause : panne.",
        "disruptions": [{"cause": "Régulation", "messages": [{"text": "Retard"}]}],
    }
    summary = disruption_summary(journey)
    assert summary["disruption_cause"] == "Régulation"
    assert summary["disruption_message"] == "Retard"
