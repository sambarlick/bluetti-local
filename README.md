# Bluetti Local

Reads a BLUETTI Elite 300 over Bluetooth in Home Assistant, with no cloud account.

It works through Home Assistant's Bluetooth, so it uses whichever adapter or ESPHome Bluetooth proxy hears the unit best. The link is encrypted the same way the BLUETTI app does it, and it's held open between polls.

**Writes only when you ask.** Settings change only when you change them in Home Assistant, and each change is read back to check it took. Nothing is written on install, startup or polling.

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
| Charge speed (Standard, Silent, Turbo) | Yes |
| Charge window limits, battery health | No |

| Control | Confirmed |
|---|---|
| Charge speed (P03) | Yes |
| AC output on/off | Reading yes, writing being tested |
| AC ECO, DC ECO | No |
| AC ECO switch-off time (1 to 4 h) and level (10 to 40 W) | No |
| Power lifting (P04) | No |

Bluetooth (P06) and DC output stay read-only: turning either off could cut the Bluetooth link the integration relies on.

A **Charge speed** picker sets Standard, Silent or Turbo (P03 on the unit's screen). After writing, it reads the setting back to check it took.

A **Bluetooth link** sensor shows whether the link is up, and why not when it isn't.

## Known behaviour

The Elite 300 can stop accepting Bluetooth connections (it still advertises, but as non-connectable). Switching it off and on again brings connections back. Holding the link open may keep it accepting; this is still being tested.

## Bluetti cloud account (optional)

You can also sign in to a Bluetti cloud account: Settings > Devices & services > Add integration > Bluetti Local > Bluetti cloud account. For now this only checks the sign-in. A **Cloud: Account** sensor shows how many devices the account holds, and lists them. Nothing is read from the devices or changed through the cloud yet.

The sign-in uses the same Bluetti server details as Bluetti's own Home Assistant integration.

## Install

Copy `custom_components/bluetti_local` into your Home Assistant `custom_components` folder, restart, then add **Bluetti Local** from Settings > Devices & services. Discovered units are offered automatically.

## Diagnostics

Every 15 minutes the integration reads every register range the unit answers. Download diagnostics from the integration's page to see:

- each mapped sensor, its register and whether it's confirmed
- every non-zero register that isn't mapped yet
- the raw blocks, and which blocks the unit refused

Comparing two downloads, taken before and after changing one setting, shows which register holds that setting.
