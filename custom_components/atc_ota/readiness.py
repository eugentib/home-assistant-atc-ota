"""User-facing OTA readiness summary (advisory; the OTA re-checks everything)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Readiness:
    state: str
    reason: str


def evaluate_readiness(
    *,
    in_progress: bool,
    battery: int | None,
    low_battery_threshold: int,
    proxy: str | None,
    rssi: int | None,
) -> Readiness:
    """Summarise whether an OTA is likely to start now."""
    if in_progress:
        return Readiness("busy", "An OTA update is running")
    if battery is not None and battery < low_battery_threshold:
        return Readiness(
            "low_battery",
            f"Battery {battery}% is below the {low_battery_threshold}% OTA minimum",
        )
    if proxy is None:
        return Readiness(
            "no_route", "No connectable Bluetooth adapter or proxy currently hears it"
        )
    if rssi is not None and rssi <= -90:
        return Readiness("poor_signal", f"Signal at {proxy} is very weak ({rssi} dBm)")
    if rssi is not None and rssi <= -85:
        return Readiness("weak_signal", f"Signal at {proxy} is weak ({rssi} dBm)")
    return Readiness(
        "ready",
        f"Reachable through {proxy}; battery is read again at OTA start",
    )
