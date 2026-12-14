"""Pure context state planning (specs/phone-signals/prd.md section 4)."""

import datetime as dt
import logging

import pytest

from app.bus import Event
from app.context import state
from app.context.config import parse_context_config
from app.context.state import ContextChange, ContextError, StateRow, Write

NOW = dt.datetime(2026, 12, 14, 8, 0, tzinfo=dt.UTC)
H = dt.timedelta(hours=1)

CONFIG = parse_context_config(
    """
networks:
  - {ssid: MiCasa_5G, name: casa, location: casa}
  - {ssid: Oficina, name: oficina-wifi}
places: [casa, oficina]
modes:
  casa: {}
  trabajo: {min_priority: default}
  no-molestar: {min_priority: high}
ttl_hours: {location: 6, network: 3}
override_max_hours: 4
"""
)


def ev(type_, data):
    return Event(type_, NOW, 7, data)


def row(key, value, *, expires=None, set_at=NOW, device=None, origin="api"):
    return StateRow(key, value, set_at, expires, device, origin)


def rows(*rs):
    return {r.key: r for r in rs}


# --- effective -----------------------------------------------------------------------------------


def test_empty_state():
    snap = state.effective({}, CONFIG, NOW)
    assert snap.as_vars() == {"mode": None, "location": None, "network": None}
    assert snap.location.stale is False and snap.location.last_value is None
    assert snap.mode.source is None and snap.mode.min_priority == "min"


def test_key_state_fresh_and_stale():
    r = rows(row("location", "casa", expires=NOW + H, set_at=NOW - H, device=3, origin="x"))
    ks = state.effective(r, CONFIG, NOW).location
    assert (ks.value, ks.last_value, ks.stale, ks.device_id, ks.origin) == ("casa", "casa", False, 3, "x")
    assert ks.set_at == NOW - H and ks.expires_at == NOW + H
    ks = state.effective(r, CONFIG, NOW + H).location  # expires_at <= now
    assert (ks.value, ks.last_value, ks.stale) == (None, "casa", True)


def test_left_place_is_none_but_not_stale():
    ks = state.effective(rows(row("location", None)), CONFIG, NOW).location
    assert (ks.value, ks.last_value, ks.stale) == (None, None, False)


def test_mode_auto_only():
    snap = state.effective(rows(row("mode_auto", "trabajo")), CONFIG, NOW)
    assert (snap.mode.value, snap.mode.source, snap.mode.min_priority) == ("trabajo", "auto", "default")
    assert snap.mode.override is None and snap.mode.auto.value == "trabajo"


def test_override_beats_auto():
    r = rows(row("mode_auto", "casa"), row("mode_manual", "no-molestar", expires=NOW + H))
    snap = state.effective(r, CONFIG, NOW)
    assert (snap.mode.value, snap.mode.source, snap.mode.min_priority) == ("no-molestar", "manual", "high")
    assert snap.mode.auto.value == "casa"


def test_override_expiry_restores_auto():
    r = rows(row("mode_auto", "casa"), row("mode_manual", "no-molestar", expires=NOW + H))
    snap = state.effective(r, CONFIG, NOW + H)
    assert (snap.mode.value, snap.mode.source) == ("casa", "auto")
    assert snap.mode.override is None


def test_unknown_mode_id_has_min_priority():
    snap = state.effective(rows(row("mode_auto", "viejo")), CONFIG, NOW)
    assert (snap.mode.value, snap.mode.min_priority) == ("viejo", "min")


# --- plan_event ----------------------------------------------------------------------------------


def test_wifi_known_sets_network_and_location():
    w = state.plan_event(ev("context.wifi_connected", {"ssid": "MiCasa_5G"}), {}, CONFIG, NOW)
    assert w == [
        Write("network", "casa", NOW + 3 * H),
        Write("location", "casa", NOW + 6 * H),
    ]


def test_wifi_known_without_location_leaves_location():
    w = state.plan_event(ev("context.wifi_connected", {"ssid": "Oficina"}), {}, CONFIG, NOW)
    assert w == [Write("network", "oficina-wifi", NOW + 3 * H)]


def test_wifi_unknown_is_otra():
    w = state.plan_event(ev("context.wifi_connected", {"ssid": "Cafe"}), {}, CONFIG, NOW)
    assert w == [Write("network", "otra", NOW + 3 * H)]


def test_geofence_enter_known_and_unknown(caplog):
    w = state.plan_event(ev("context.geofence_enter", {"place": "oficina"}), {}, CONFIG, NOW)
    assert w == [Write("location", "oficina", NOW + 6 * H)]
    with caplog.at_level(logging.WARNING):
        assert state.plan_event(ev("context.geofence_enter", {"place": "playa"}), {}, CONFIG, NOW) == []
    assert "playa" in caplog.text


def test_geofence_exit_matching_place_clears_even_if_stale():
    for expires in (NOW + H, NOW - H):
        r = rows(row("location", "oficina", expires=expires))
        w = state.plan_event(ev("context.geofence_exit", {"place": "oficina"}), r, CONFIG, NOW)
        assert w == [Write("location", None, None)]


def test_geofence_exit_other_place_is_noop():
    r = rows(row("location", "casa", expires=NOW + H))
    assert state.plan_event(ev("context.geofence_exit", {"place": "oficina"}), r, CONFIG, NOW) == []
    assert state.plan_event(ev("context.geofence_exit", {"place": "oficina"}), {}, CONFIG, NOW) == []


@pytest.mark.parametrize(
    "type_,data",
    [
        ("context.wifi_connected", {}),
        ("context.wifi_connected", {"ssid": 5}),
        ("context.wifi_connected", {"ssid": ""}),
        ("context.wifi_connected", {"ssid": "x" * 65}),
        ("context.geofence_enter", {"place": None}),
        ("context.geofence_enter", {"place": "x" * 65}),
        ("context.geofence_exit", {}),
    ],
)
def test_invalid_data_writes_nothing_and_warns(caplog, type_, data):
    r = rows(row("location", "oficina", expires=NOW + H))
    with caplog.at_level(logging.WARNING):
        assert state.plan_event(ev(type_, data), r, CONFIG, NOW) == []
    assert caplog.records


@pytest.mark.parametrize("type_", ["context.alarm_dismissed", "context.other", "email.received"])
def test_other_events_have_no_effect(type_):
    assert state.plan_event(ev(type_, {}), {}, CONFIG, NOW) == []


# --- mode writes ---------------------------------------------------------------------------------


def test_auto_mode_plan_and_unknown_mode():
    assert state.plan_auto_mode("casa", CONFIG) == [Write("mode_auto", "casa", None)]
    with pytest.raises(ContextError) as exc:
        state.plan_auto_mode("x", CONFIG)
    assert str(exc.value) == "No conozco el modo «x». Modos: casa, trabajo, no-molestar."


def test_auto_mode_deletes_expired_override_only():
    expired = rows(row("mode_manual", "casa", expires=NOW - H))
    assert state.plan_auto_mode("casa", CONFIG, expired, NOW) == [
        Write("mode_auto", "casa", None),
        Write("mode_manual", None, None, delete=True),
    ]
    active = rows(row("mode_manual", "casa", expires=NOW + H))
    assert state.plan_auto_mode("casa", CONFIG, active, NOW) == [Write("mode_auto", "casa", None)]


def test_manual_mode_default_until_is_cap():
    writes, until, capped = state.plan_manual_mode("trabajo", None, CONFIG, NOW)
    assert writes == [Write("mode_manual", "trabajo", NOW + 4 * H)]
    assert (until, capped) == (NOW + 4 * H, False)


def test_manual_mode_until_within_cap():
    _, until, capped = state.plan_manual_mode("trabajo", NOW + 2 * H, CONFIG, NOW)
    assert (until, capped) == (NOW + 2 * H, False)


def test_manual_mode_capped():
    writes, until, capped = state.plan_manual_mode("trabajo", NOW + 10 * H, CONFIG, NOW)
    assert (until, capped) == (NOW + 4 * H, True)
    assert writes == [Write("mode_manual", "trabajo", NOW + 4 * H)]


def test_manual_mode_errors():
    with pytest.raises(ContextError):
        state.plan_manual_mode("x", None, CONFIG, NOW)
    with pytest.raises(ContextError):
        state.plan_manual_mode("casa", NOW, CONFIG, NOW)
    with pytest.raises(ContextError):
        state.plan_manual_mode("casa", NOW - H, CONFIG, NOW)


def test_no_modes_message():
    with pytest.raises(ContextError, match="ninguno"):
        state.plan_auto_mode("x", state.EMPTY_CONTEXT_CONFIG)


def test_clear_override():
    assert state.plan_clear_override({}, NOW) == []
    assert state.plan_clear_override(rows(row("mode_manual", "casa", expires=NOW - H)), NOW) == []
    r = rows(row("mode_manual", "casa", expires=NOW + H))
    assert state.plan_clear_override(r, NOW) == [Write("mode_manual", None, None, delete=True)]


def test_clear_override_restores_auto():
    r = rows(row("mode_auto", "casa"), row("mode_manual", "trabajo", expires=NOW + H))
    before = state.effective(r, CONFIG, NOW)
    after = state.effective({"mode_auto": r["mode_auto"]}, CONFIG, NOW)
    assert state.diff(before, after) == [ContextChange("mode", "trabajo", "casa")]


# --- diff ----------------------------------------------------------------------------------------


def test_diff_reports_only_changed_effective_keys():
    a = state.effective(rows(row("location", "casa", expires=NOW + H), row("network", "casa")), CONFIG, NOW)
    b = state.effective(
        rows(row("location", "oficina", expires=NOW + H), row("network", "casa")), CONFIG, NOW
    )
    assert state.diff(a, b) == [ContextChange("location", "casa", "oficina")]
    assert state.diff(a, a) == []


def test_diff_auto_during_override_is_no_change():
    ov = row("mode_manual", "no-molestar", expires=NOW + H)
    a = state.effective(rows(ov), CONFIG, NOW)
    b = state.effective(rows(ov, row("mode_auto", "casa")), CONFIG, NOW)
    assert state.diff(a, b) == []


def test_diff_stale_value_is_a_change_to_none():
    r = rows(row("network", "casa", expires=NOW + H))
    a = state.effective(r, CONFIG, NOW)
    b = state.effective(r, CONFIG, NOW + 2 * H)
    assert state.diff(a, b) == [ContextChange("network", "casa", None)]
