# Jura Coffee Machines for Home Assistant

[Home Assistant](https://www.home-assistant.io/) custom component for control [Jura Coffee Machines](https://us.jura.com/) via [Bluetooth module](https://us.jura.com/en/homeproducts/accessories/SmartConnect-Main-72167).

Tested with the following coffee machines, but should support others: 

- [Jura D4](https://github.com/AlexxIT/Jura/issues/49)
- [Jura E4](https://github.com/AlexxIT/Jura/issues/47)
- [Jura E6](https://github.com/AlexxIT/Jura/issues/13)
- [Jura E8](https://us.jura.com/en/homeproducts/machines/E8-Piano-Black-NAA-15400)
- [Jura ENA8](https://us.jura.com/en/homeproducts/machines/ENA-8-Metropolitan-Black-NA-15281) (with physical buttons)
- [Jura S8](https://github.com/AlexxIT/Jura/issues/20)
- [Jura Z8](https://github.com/AlexxIT/Jura/issues/15)

![](demo.png)

## Installation

[![](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=AlexxIT&repository=Jura&category=Integration)

[HACS](https://hacs.xyz/) > Menu > Custom repositories > URL: `AlexxIT/Jura`, Category: Integration > Add > Install

Or manually copy `jura` folder from [latest release](https://github.com/AlexxIT/Jura/releases/latest) to `custom_components` folder in your config folder.

## Configuration

[![](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=jura)

1. Add default [Bluetooth](https://www.home-assistant.io/integrations/bluetooth/) integration. 

2. Configuration > [Integrations](https://my.home-assistant.io/redirect/integrations/) > Add Integration > [JURA Coffee Machines](https://my.home-assistant.io/redirect/config_flow_start/?domain=jura)

*If you have no MAC address in the setup window, then your HA server can't currently discover any coffee machine nearby. Check that the machine is on, bluetooth is working correctly (can you connect using the JURA smartphone application) and close enough.*

If the machine is discovered but the device is not added, please check that you don't have protected the machine with a PIN code. PIN codes are not currently supported.

## Coffee bar

This fork adds a coffee bar on top of the usual entities, for a dashboard of your own:

- **Recipes of several steps.** An americano is an espresso, then hot water. Each step is sent only after the machine has finished the one before. If the machine doesn't show that clearly, the bar asks before it goes on.
- **Drinks shared by all screens.** Changed and own drinks are kept in Home Assistant.
- **Cup log.** Every cup made from the bar, with time, drink and beans.
- **Beans.** A photo of the bag is read with an [AI Task](https://www.home-assistant.io/integrations/ai_task/). Choose which one under *Configure* of the device, otherwise one with web search switched on is used, or the default one. With web search it also looks the coffee up online, and it warns about ground or flavored coffee, which harms the grinder. A second look finds the roaster's own page and reviews. The bag is added after a yes, the day it was opened, your stars and a note, and every bag stays in a history. Bags can wait in a pantry, a bag can also be typed in, and the recipes you like are kept with a coffee and come back with its next bag.
- **Bags.** Everything about a bag can be corrected (`jura/bar/bag` with `do: change`). What belongs to the coffee (name, roaster, roast, origin, taste, ratings, recipes) counts for all bags of it, dates belong to the one bag. Recipes kept with a coffee come back with its next bag.
- **Labels.** If there is an AI Task named exactly `Label artist`, the label of a new bag is drawn again as clean, flat print: the photo is pulled straight, the AI writes down shapes, words and inks, and looks at the proof up to two times. It needs a strong model with enough output tokens, and it costs more than a scan. Photos are not kept. Without it every bag has a plain label with its name.
- **Practice machine.** Choose it in the setup window to try everything without a coffee machine. Its cups are dropped when you add a real one.
- **Demo mode.** With `jura:` in `configuration.yaml`, dashboards can switch the practice machine on and off by themselves (`jura/bar/demo`), without anything added under Devices. If a practice machine was added there, the same switch enables and disables it.

Dashboards talk to it over the websocket commands `jura/bar/*` in [api.py](custom_components/jura/api.py). No dashboard card is included.

The machine can only be switched on by hand, and the Bluetooth module has no power while it is off.

## Demo

Video with Yandex voice assistant (Alice) and english subtitles:

[![](https://img.youtube.com/vi/NzvDjmDLbJE/mqdefault.jpg)](https://www.youtube.com/watch?v=NzvDjmDLbJE)

## Bluetooth

It is highly recommended to have a good bluetooth adapter. Check list [here](https://www.home-assistant.io/integrations/bluetooth/).

For example, I had unstable control with **five** different adapters (*Unbranded CSR clone detected*):

```
# dmesg | grep Bluetooth
[ 1285.821799] Bluetooth: hci0: CSR: Setting up dongle with HCI ver=9 rev=0001; LMP ver=9 subver=0001; manufacturer=2279
[ 1285.821832] Bluetooth: hci0: CSR: Unbranded CSR clone detected; adding workarounds and force-suspending once...
[ 1285.821846] Bluetooth: hci0: CSR: Couldn't suspend the device for our Barrot 8041a02 receive-issue workaround
```

It was only the sixth adapter with the `CSR8510A10` chip that fixed the situation.

It is also possible to use a [Bluetooth Proxy](https://esphome.io/components/bluetooth_proxy.html) with [active](https://esphome.io/components/bluetooth_proxy.html#configuration) mode supported.

Currently tested with an M5Stack Atom Lite device.

## Wi-Fi

I have NO plans to support a [Wi-Fi module](https://us.jura.com/en/homeproducts/accessories/WiFi-Connect-24160). This requires the purchase of such a module, researching the protocol and write new code. Do all those things that have already been done with the Bluetooth module. And maybe even a lot more work. Without any sense and hope of success.

If you want support for your coffee machine and can't find a working solution, just buy a Bluetooth module.

## Useful links

- https://lunarius.fe80.eu/blog/tag/bluetooth.html
- https://github.com/Jutta-Proto/protocol-cpp
- https://github.com/Jutta-Proto/protocol-bt-cpp
- https://github.com/franfrancisco9/Jura-Python-BT
