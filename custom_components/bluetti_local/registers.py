"""Elite 300 register map (read only).

Addresses come from BLUETTI's other protocol-v2 units and from readings taken
from an Elite 300. Fields marked confirmed=False have not been checked against
the unit yet; their entities start disabled.
"""

from __future__ import annotations

from dataclasses import dataclass

# Blocks read on every poll: (start, count)
POLL_BLOCKS: tuple[tuple[int, int], ...] = (
    (100, 10),
    (140, 10),
    (1300, 20),
    (1510, 2),
    (2005, 1),  # working mode
    (2010, 14),
    (2072, 1),  # child lock
    (11018, 1),  # Wi-Fi status
    (6000, 10),
)

# Ranges that answered on the Elite 300, read in full now and then so the
# diagnostics can list every register that isn't mapped yet: (start, end)
SCAN_RANGES: tuple[tuple[int, int], ...] = (
    (100, 200),
    (1100, 1180),
    (1200, 1340),
    (1400, 1470),
    (1500, 1560),
    (2000, 2200),
    (2200, 2400),
    (3000, 3100),
    (6000, 6040),
    (7000, 7100),
    (6100, 6200),
    (12000, 12050),
)
SCAN_BLOCK = 10


@dataclass(frozen=True)
class Field:
    key: str
    address: int
    scale: float = 1.0
    confirmed: bool = False
    signed32: bool = False  # two registers, low word first


FIELDS: tuple[Field, ...] = (
    Field("battery_level", 102, confirmed=True),
    # Minutes to full while charging, to empty while discharging
    Field("time_remaining", 104, confirmed=True),
    Field("dc_output_power", 140),
    Field("ac_output_power", 142, confirmed=True),
    Field("dc_input_power", 144),
    Field("ac_input_power", 146, confirmed=True),
    # Negative while charging
    Field("battery_power", 148, confirmed=True, signed32=True),
    Field("grid_frequency", 1300, 0.1, confirmed=True),
    Field("ac_input_voltage", 1314, 0.1, confirmed=True),
    Field("ac_input_current", 1315, 0.1, confirmed=True),
    Field("ac_output_voltage", 1511, 0.1, confirmed=True),
    Field("ac_output", 2011, confirmed=True),
    Field("dc_output", 2012, confirmed=True),
    Field("dc_eco", 2014),
    Field("ac_eco", 2017),
    Field("ac_eco_hours", 2018),
    Field("ac_eco_watts", 2019),
    Field("working_mode", 2005, confirmed=True),
    Field("sleep", 2013, confirmed=True),
    Field("charging_mode", 2020, confirmed=True),
    Field("power_lifting", 2021, confirmed=True),
    Field("charge_window_lower", 2022, confirmed=True),
    Field("child_lock", 2072, confirmed=True),
    Field("wifi", 11018, confirmed=True),
    Field("charge_window_upper", 2023, confirmed=True),
    Field("battery_health", 6006),
    # 0 idle, 1 charging, 2 discharging: matched the battery power in 18 of 19 readouts.
    Field("battery_state", 6009, confirmed=True),
)

# Registers that repeat a mapped value or are known identifiers
KNOWN_OTHER: frozenset[int] = frozenset(
    {105, 1313, 6005, *range(110, 120), *range(1101, 1110), *range(6101, 6110)}
)


# Charge speed values, as the unit's screen shows them (P03)
CHARGE_SPEEDS: dict[int, str] = {0: "standard", 1: "silent", 2: "turbo"}
CHARGE_SPEED_ADDRESS = 2020

# Working mode (register 2005), as read off the unit for each mode set in the
# official integration.
WORKING_MODES: dict[int, str] = {
    1: "customised_ups",
    2: "pv_priority_ups",
    4: "standard_ups",
    5: "time_control_ups",
}
WORKING_MODE_ADDRESS = 2005


def mapped_addresses() -> set[int]:
    out = set(KNOWN_OTHER)
    for f in FIELDS:
        out.add(f.address)
        if f.signed32:
            out.add(f.address + 1)
    return out


def flatten(blocks: dict[int, list[int]]) -> dict[int, int]:
    regs: dict[int, int] = {}
    for start, values in blocks.items():
        for i, value in enumerate(values):
            regs[start + i] = value
    return regs


def decode(blocks: dict[int, list[int]]) -> dict[str, float | int]:
    """Turn raw blocks into field values. Missing registers are left out."""
    regs = flatten(blocks)
    out: dict[str, float | int] = {}
    for field in FIELDS:
        if field.address not in regs:
            continue
        raw = regs[field.address]
        if field.signed32:
            if field.address + 1 not in regs:
                continue
            raw = raw + (regs[field.address + 1] << 16)
            if raw >= 1 << 31:
                raw -= 1 << 32
        out[field.key] = round(raw * field.scale, 1) if field.scale != 1 else raw
    return out


def unknown(blocks: dict[int, list[int]]) -> dict[str, int]:
    """Every non-zero register that isn't mapped yet, keyed by address."""
    known = mapped_addresses()
    return {
        str(addr): value
        for addr, value in sorted(flatten(blocks).items())
        if value and addr not in known
    }
