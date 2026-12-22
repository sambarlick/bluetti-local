"""Elite 300 register map (read only).

Addresses come from BLUETTI's other protocol-v2 units and one dump from an
Elite 300. Those marked confirmed=False have not been checked against the
unit's own screen or app yet; their entities start disabled.
"""

from __future__ import annotations

from dataclasses import dataclass

# Blocks read on every poll: (start, count)
POLL_BLOCKS: tuple[tuple[int, int], ...] = (
    (100, 10),
    (140, 10),
    (1300, 20),
    (1510, 2),
    (2020, 4),
    (6000, 10),
)


@dataclass(frozen=True)
class Field:
    key: str
    address: int
    scale: float = 1.0
    confirmed: bool = False


FIELDS: tuple[Field, ...] = (
    # Three separate registers agreed with each other on the Elite 300.
    Field("battery_level", 102, confirmed=True),
    Field("dc_output_power", 140),
    Field("ac_output_power", 142),
    Field("dc_input_power", 144),
    Field("ac_input_power", 146),
    Field("grid_frequency", 1300, 0.1),
    Field("ac_input_voltage", 1314, 0.1),
    Field("ac_output_voltage", 1511, 0.1),
    Field("charging_mode", 2020),
    Field("charge_window_lower", 2022),
    Field("charge_window_upper", 2023),
    Field("battery_health", 6006),
)


def decode(blocks: dict[int, list[int]]) -> dict[str, float | int]:
    """Turn raw blocks into field values. Missing registers are left out."""
    regs: dict[int, int] = {}
    for start, values in blocks.items():
        for i, value in enumerate(values):
            regs[start + i] = value
    out: dict[str, float | int] = {}
    for field in FIELDS:
        if field.address in regs:
            raw = regs[field.address]
            out[field.key] = round(raw * field.scale, 1) if field.scale != 1 else raw
    return out
