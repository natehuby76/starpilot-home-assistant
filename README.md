# StarPilot for Home Assistant

Connects a comma running [StarPilot](https://github.com/StarPilotHQ/StarPilot) to your home.

- **Coming home.** A few minutes out, the heat goes up and the outside lights come on after dark. Your phone offers the garage with one tap.
- **Left-behind check.** If you drive off with the garage open or lights on, you are asked whether to close them.
- **Morning briefing.** Before you usually leave: drive time, weather, and whether to plug in or scrape the windshield.
- **Where the car is.** Its parked spot, last drive and whether it is home, with a dashboard card.
- **Drive cards.** Drive time, distance, assisted share, takeovers and estimated fuel after each trip.
- **Car and comma health.** Alerts for overheating, low storage, or a draining car battery.
- **Log copies.** Optionally copies new drive logs when you park at home, then runs a script of yours.

The garage never moves by itself. It opens or closes only when someone taps.

## What you need

- Home Assistant 2026.10 or newer. It does not need to be reachable from the internet.
- A comma running StarPilot with Galaxy, on the same network as Home Assistant when it is parked at home.
- To act before you arrive: Galaxy paired on the comma, and internet for the comma in the car. Without them, the house gets ready when the car reaches your Wi-Fi.
- Optional: the StarPilot iPhone app, or the Home Assistant app for notifications.

## Install

[![Open StarPilot in HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=natehuby76&repository=starpilot-home-assistant&category=integration)

1. Tap the button above, download **StarPilot** and restart Home Assistant. (New to HACS? [Install it first](https://hacs.xyz/docs/use/).)
2. Wake the comma. Home Assistant finds it by itself under **Settings > Devices & services**. Choose **Add**.
3. Check the garage, lights, thermostat and phones it picked for you.
4. Scan the code with your iPhone to link the StarPilot app. The page moves on by itself once it is linked. No iPhone app? Just close it.

[![Set up StarPilot](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=starpilot)

If the button for HACS does not work, open HACS, choose **Custom repositories** in the three-dot menu and add `https://github.com/natehuby76/starpilot-home-assistant` as an **Integration**. If the comma is not found, check that it is awake and on the same network, then use the second button.

## The iPhone app

Once linked, your car and garage show on the app's Car page, and the garage offer appears over whatever you have open. To add another phone later, open **Configure** on StarPilot and choose **Link a phone**. Everything picked during setup can be changed there too.

## Dashboard card

Edit a dashboard, add a card and search for **StarPilot**, or use:

```yaml
type: custom:starpilot-card
```

## Automations

These events can start your own automations:

| Event | When | What you can adjust |
| --- | --- | --- |
| `starpilot_arriving` | The car is close to home | How many minutes before |
| `starpilot_home` | The car got home | How close counts as home |
| `starpilot_left` | The car left home | How far counts as left |
| `starpilot_drive_finished` | A drive ended, with its details | The shortest drive that counts |
| `starpilot_offload_finished` | New drive logs were copied, with `folder` and `drives` | How long to wait after parking |

Adjust them under **Configure > When events happen**.

## Privacy

Home Assistant talks to the comma directly at home, and through your own Galaxy tunnel while you are out. Nothing is sent anywhere else. What a linked phone and your home say to each other is encrypted between the two, so the comma and the tunnel only pass it along. Unlinking a phone under **Configure** ends its access at once.

## Good to know

- Fuel use is an estimate from the average you enter. The comma cannot read the fuel gauge.
- The usual leave time is learned from about three trips. You can also set it.
- Takeovers are counted for drives analyzed by a StarPilot version that supports it.
- On older StarPilot versions the car, trips and alerts work, but linked phones can only reach your home over your own network or remote address.
