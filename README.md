# Bluetti Local

Reads a BLUETTI Elite 300 over Bluetooth in Home Assistant, with no cloud account.

It works through Home Assistant's Bluetooth, so it uses whichever adapter or ESPHome Bluetooth proxy hears the unit best. The link is encrypted the same way the BLUETTI app does it, and it's held open between polls.

**Read only.** It only sends MODBUS read commands. Nothing on the unit is changed.

## Status

Early. Sensors marked confirmed have been checked against live readings from an Elite 300. The rest use addresses from BLUETTI's similar models and start disabled until they're checked.

| Sensor | Confirmed |
|---|---|
| Battery, time remaining | Yes |
| AC input power, voltage and current | Yes |
| AC output power and voltage | Yes |
| Battery power (negative while charging) | Yes |
| Grid frequency | Yes |
| DC input power (solar), DC output power | No |
| Charging mode, charge window limits, battery health | No |

A **Bluetooth link** sensor shows whether the link is up, and why not when it isn't.

## Known behaviour

The Elite 300 can stop accepting Bluetooth connections (it still advertises, but as non-connectable). Switching it off and on again brings connections back. Holding the link open may keep it accepting; this is still being tested.

## Install

Copy `custom_components/bluetti_local` into your Home Assistant `custom_components` folder, restart, then add **Bluetti Local** from Settings > Devices & services. Discovered units are offered automatically.

## Diagnostics

Every 15 minutes the integration reads every register range the unit answers. Download diagnostics from the integration's page to see:

- each mapped sensor, its register and whether it's confirmed
- every non-zero register that isn't mapped yet
- the raw blocks, and which blocks the unit refused

Comparing two downloads, taken before and after changing one setting, shows which register holds that setting.
