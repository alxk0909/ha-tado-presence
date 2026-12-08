# Tado Presence Sync

A Home Assistant integration that switches your tado home between Home and Away, based on who Home Assistant says is home. It is built for tado accounts limited to 100 API calls a day.

Not affiliated with tado.

## Install

Needs Home Assistant 2025.8 or newer.

1. In HACS, open the three-dot menu and choose **Custom repositories**.
2. Add `https://github.com/alxk0909/ha-tado-presence` with type **Integration**.
3. Search for **Tado Presence Sync**, download it, and restart Home Assistant.
4. Go to **Settings → Devices & services → Add integration** and choose **Tado Presence Sync**.
5. Open the tado link, log in and approve, then return and press **Submit**.
6. Choose your tado home, the persons to track, and the delays.

Each person needs a device tracker, such as the mobile app, under **Settings → People**.

To install without HACS, copy `custom_components/tado_presence` into the `custom_components` folder of your Home Assistant config and restart.

## Behaviour

- **Home** is set when any selected person is home (no delay by default).
- **Away** is set when all of them have been away for 10 minutes (configurable).
- If nobody is home and someone's location is unknown, nothing changes.
- Changes made in the tado app are not detected. They stay until the next change this integration sends.

## API usage

There is no polling: each Home/Away change is normally one API call. Failed calls are retried with increasing delays, and the integration stops at 40 calls in any 24 hours.

## Entities

- `sensor.tado_presence_sent`: the last state tado accepted, with recent API calls, the last error and whether a manual choice is active as attributes.
- `button.tado_presence_set_home` and `button.tado_presence_set_away`: set tado by hand (one call). The choice holds until the real presence matches it; after that, syncing is automatic again.
- `button.tado_presence_sync_now`: sends the real presence right away and ends a manual choice (one call).

## Tests

```sh
pip install pytest-homeassistant-custom-component
python -m pytest --asyncio-mode=auto tests
```
