# Ideal Halo for Home Assistant

Control an [Ideal Heating](https://www.idealheating.com) Halo smart thermostat from Home Assistant: central heating as a thermostat and hot water as a water heater, with live updates.

This is an unofficial integration. It is not affiliated with or endorsed by Ideal Heating, and it relies on the same cloud service as the Ideal Halo app, which Ideal could change at any time.

## Installation

1. In Home Assistant, open the Marketplace (HACS) and add `https://github.com/josephsmith0705/ideal-halo-ha` as a custom repository of type **Integration**.
2. Download **Ideal Halo** and restart Home Assistant.
3. Go to **Settings > Devices & services > Add integration**, choose **Ideal Halo** and sign in with your Halo app email and password.

Your password is not stored; only a refresh token is kept. If it expires, Home Assistant asks you to sign in again.

## Entities

| Entity | Modes |
| --- | --- |
| Thermostat (`climate`), one per heating zone | **Auto** follows your schedule, **Heat** holds a temperature, **Off**, plus a **Boost** preset |
| Hot water (`water_heater`) | **Off**, **On**, **Auto** and **Boost** |
| Schedules (`calendar`), one per heating zone and one for hot water | Read-only view of the weekly schedule |
| Thermostat battery level and signal strength (`sensor`) | Diagnostics; battery is the cloud's coarse level such as "high", not a percentage |
| Connection (`binary_sensor`) for the boiler controller, thermostat and smart wiring centre | Diagnostics; they read off, not unavailable, when the hardware is offline |

Changing the target temperature switches the zone to Heat (hold), as the app does.

The schedule calendars show each heating block with its temperature, and the times the hot water is on, in Home Assistant's time zone. They follow changes made in the Halo app. Home Assistant's own Schedule helper can't be created by an integration, so a calendar is used instead.

## Services

- `ideal_halo.boost_heating` boosts heating for a duration (minutes) at a temperature.
- `ideal_halo.boost_hot_water` boosts hot water for a duration (minutes).

## Troubleshooting

To see what the integration is doing, add this to `configuration.yaml`:

```yaml
logger:
  logs:
    custom_components.ideal_halo: debug
```
