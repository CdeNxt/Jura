"""Drinks of several steps against the practice machine."""

import asyncio
import time

import pytest
from bleak import BLEDevice

from custom_components.jura.core import brew as brew_module
from custom_components.jura.core import client as client_module
from custom_components.jura.core.bar import DAY, Bar
from custom_components.jura.core.brew import Brewer, RecipeError, check_steps, limits, plan
from custom_components.jura.core.device import Device, get_machine
from custom_components.jura.core.practice import ADVERTISEMENT, PracticeMachine

ESPRESSO = {"k": "espresso", "amt": 45, "str": 8, "tmp": 2}
COFFEE = {"k": "coffee", "amt": 60, "str": 5, "tmp": 1}
WATER = {"k": "water", "amt": 120, "tmp": 1}
FOAM = {"k": "foam", "amt": 14}

SPEED = 60  # an espresso takes a third of a second


def make_device():
    machine = get_machine(ADVERTISEMENT)
    return Device(
        "Jura",
        machine["model"],
        machine["products"],
        machine["alerts"],
        machine["key"],
        BLEDevice("AA:BB:CC:DD:EE:FF", None, {}),
        machine["blocks"],
    )


@pytest.fixture
def fast(monkeypatch):
    """Run every clock of the brewer at the speed of the practice machine."""
    monkeypatch.setattr(client_module, "TICK", 0.002)
    monkeypatch.setattr(client_module, "CONNECT_TIMEOUT", 0.3)
    for name in (
        "START_TIMEOUT WARM_TIMEOUT BLOCK_TIMEOUT LOST_TIMEOUT ASK_TIMEOUT SETTLE POLL"
    ).split():
        monkeypatch.setattr(brew_module, name, getattr(brew_module, name) / SPEED)
    pace = {k: (a / SPEED, b / SPEED) for k, (a, b) in brew_module.PACE.items()}
    monkeypatch.setattr(brew_module, "PACE", pace)


class Kitchen:
    def __init__(self):
        self.machine = PracticeMachine(SPEED)
        self.device = make_device()
        self.device.client.connector = self.machine.connect
        self.phases = []
        self.ended = []
        self.brewer = Brewer(self.device, self.change, self.ended.append)

    def change(self):
        brew = self.brewer.brew
        self.phases.append(brew.phase)

    async def make(self, *steps, during=None):
        assert await self.device.client.wait_connected(2)
        await self.device.read_status()
        brew = self.brewer.start("order-1", {"n": "Test", "s": list(steps)})
        if during:
            await during(self)
        await asyncio.wait_for(self.brewer.task, 20)
        await self.device.client.async_stop()
        return brew

    async def until(self, phase):
        for _ in range(2000):
            if self.brewer.brew.phase == phase:
                return
            await asyncio.sleep(0.005)
        raise AssertionError(f"never {phase}: {self.phases}")


def codes(kitchen):
    return [c[1] for c in kitchen.machine.commands]


def products():
    return get_machine(ADVERTISEMENT)["products"]


def test_limits():
    can = limits(products())
    assert can["espresso"] == {
        "min": 15, "max": 80, "step": 5, "amt": 45, "str": 8, "str_max": 10, "tmp": 2
    }
    assert (can["coffee"]["min"], can["coffee"]["max"]) == (25, 240)
    assert (can["water"]["min"], can["water"]["max"]) == (25, 450)
    assert (can["foam"]["min"], can["foam"]["max"], can["foam"]["step"]) == (1, 120, 1)


@pytest.mark.parametrize(
    "step",
    [
        {"k": "espresso", "amt": 85},
        {"k": "espresso", "amt": 42},
        {"k": "coffee", "amt": 60, "str": 11},
        {"k": "coffee", "amt": 60, "tmp": 3},
        {"k": "water", "amt": 455},
        {"k": "water", "amt": True},
        {"k": "tea", "amt": 60},
    ],
)
def test_refuses_what_the_machine_cannot_pour(step):
    with pytest.raises(RecipeError):
        check_steps(products(), [step])


def test_refuses_empty_and_endless_recipes():
    for steps in ([], [WATER] * 7):
        with pytest.raises(RecipeError):
            check_steps(products(), steps)


@pytest.mark.parametrize(
    "steps, names",
    [
        ([ESPRESSO], ["Espresso"]),
        ([ESPRESSO, WATER], ["Espresso", "Hotwater Portion"]),
        ([FOAM, COFFEE], ["Cappuccino"]),
        ([{**FOAM, "brk": 30}, ESPRESSO], ["Latte Macchiato"]),
        ([{"k": "foam", "amt": 3}, {**ESPRESSO, "amt": 20}], ["Espresso Macchiato"]),
        ([COFFEE, FOAM], ["1 Flat White"]),
        ([ESPRESSO, FOAM, COFFEE], ["Espresso", "Cappuccino"]),
        ([FOAM, WATER], ["Milk Foam", "Hotwater Portion"]),
        ([COFFEE, FOAM, WATER], ["1 Flat White", "Hotwater Portion"]),
    ],
)
def test_plan(steps, names):
    commands = plan(products(), check_steps(products(), steps))
    assert [c.name for c in commands] == names
    assert sorted(i for c in commands for i in c.steps) == list(range(len(steps)))


def test_command_bytes():
    async def make():
        return make_device()

    device = asyncio.run(make())
    command = plan(device.products, [ESPRESSO])[0]
    data = device.command(command.product, command.values)
    # code 02, strength 8, 45 ml as 9 steps of 5, high heat, key at the end
    assert data.hex() == "00020008090000020000000000000000002a"
    assert device.product is None  # what is selected in Home Assistant stays


def test_americano(fast):
    async def main():
        kitchen = Kitchen()
        brew = await kitchen.make(ESPRESSO, WATER)
        assert (brew.phase, brew.text) == ("done", "")
        assert codes(kitchen) == [0x02, 0x0D]
        assert kitchen.machine.cancelled == 0
        assert brew.done == [0, 1]
        assert kitchen.ended == [brew]
        assert [k for k, _ in brew.paces] == ["espresso", "water"]

    asyncio.run(main())


def test_never_a_second_product_while_one_pours(fast):
    async def main():
        kitchen = Kitchen()
        # a machine three times slower than expected
        kitchen.machine.speed = SPEED / 1.8
        brew = await kitchen.make(ESPRESSO, WATER, COFFEE)
        assert brew.phase == "done"
        assert kitchen.machine.cancelled == 0
        assert codes(kitchen) == [0x02, 0x0D, 0x03]

    asyncio.run(main())


def test_asks_when_the_machine_does_not_tell(fast):
    async def main():
        kitchen = Kitchen()
        kitchen.machine.signals = False

        async def answer(k):
            await k.until("asking")
            assert codes(k) == [0x02]  # nothing more before the answer
            k.brewer.go_on()

        brew = await kitchen.make(ESPRESSO, WATER, during=answer)
        assert brew.phase == "done"
        assert codes(kitchen) == [0x02, 0x0D]
        assert kitchen.machine.cancelled == 0

    asyncio.run(main())


def test_nobody_answers(fast):
    async def main():
        kitchen = Kitchen()
        kitchen.machine.signals = False
        brew_module.ASK_TIMEOUT = 0.05
        brew = await kitchen.make(ESPRESSO, WATER)
        assert brew.phase == "stopped"
        assert codes(kitchen) == [0x02]

    asyncio.run(main())


def test_stop_after_the_first_step(fast):
    async def main():
        kitchen = Kitchen()

        async def stop(k):
            await k.until("pouring")
            k.brewer.stop()

        brew = await kitchen.make(ESPRESSO, WATER, during=stop)
        assert brew.phase == "stopped"
        assert brew.done == [0]
        assert codes(kitchen) == [0x02]

    asyncio.run(main())


def test_waits_for_water(fast):
    async def main():
        kitchen = Kitchen()
        kitchen.machine.tank = False

        async def fill(k):
            await k.until("waiting")
            assert k.brewer.brew.text == "Fill the water tank"
            await asyncio.sleep(0.1)
            assert codes(k) == []
            k.machine.tank = True

        brew = await kitchen.make(ESPRESSO, during=fill)
        assert brew.phase == "done"

    asyncio.run(main())


def test_one_drink_at_a_time(fast):
    async def main():
        kitchen = Kitchen()

        async def again(k):
            await k.until("pouring")
            with pytest.raises(RecipeError):
                k.brewer.start("order-2", {"n": "Two", "s": [WATER]})

        await kitchen.make(ESPRESSO, during=again)
        assert codes(kitchen) == [0x02]

    asyncio.run(main())


def test_switched_off_in_the_middle(fast):
    async def main():
        kitchen = Kitchen()

        async def off(k):
            await k.until("pouring")
            k.machine.switched(False)

        brew = await kitchen.make(ESPRESSO, WATER, during=off)
        assert brew.phase == "failed"
        assert brew.text == "Lost touch with the coffee machine."
        assert codes(kitchen) == [0x02]

    asyncio.run(main())


def test_command_that_never_arrives_is_not_repeated(fast):
    async def main():
        kitchen = Kitchen()
        sent = []

        async def broken(uuid, data, response=False):
            if uuid == client_module.UUIDs.START_PRODUCT:
                sent.append(data)
                raise OSError("no answer")

        kitchen.machine.write_gatt_char = broken
        brew = await kitchen.make(ESPRESSO, WATER)
        assert brew.phase == "failed"
        assert brew.text == "The coffee machine didn't start."
        assert len(sent) == 1

    asyncio.run(main())


def test_cup_log():
    bar = Bar()
    bar.log_counts({"Espresso": 500, "Coffee": 300})
    assert bar.data["cups"] == []  # what was there before has no time

    drink = {"id": "Americano", "n": "Americano", "s": [ESPRESSO, WATER]}
    bar.log_brew("order-1", drink, [0], ["Espresso"])
    assert bar.log_counts({"Espresso": 501, "Coffee": 302}) == 2
    cups = [(c["n"], c["w"]) for c in bar.data["cups"]]
    assert cups == [("Americano", "bar"), ("Coffee", "machine"), ("Coffee", "machine")]
    assert bar.data["cups"][0]["s"] == [ESPRESSO]
    assert bar.log_counts({"Espresso": 501, "Coffee": 302}) == 0

    bar.rate("order-1", "sour")
    assert bar.data["cups"][0]["r"] == "sour"
    bar.log_brew("order-2", drink, [], [])
    assert len(bar.data["cups"]) == 3


def test_practice_cups_go_when_the_real_machine_comes():
    bar = Bar()
    bar.begin(True)
    bar.add_bag({"n": "House"})
    bar.log_brew("order-1", {"n": "Coffee", "s": [COFFEE]}, [0], ["Coffee"])
    bar.begin(True)
    assert len(bar.data["cups"]) == 1
    bar.begin(False)
    assert bar.data["cups"] == [] and bar.data["since"] is None
    assert bar.bag["n"] == "House"


def test_two_screens_do_not_overwrite_each_other():
    bar = Bar()
    assert bar.save_drinks(0, {}, [{"id": "a"}])
    assert not bar.save_drinks(0, {}, [])
    assert bar.data["drinks"]["own"] == [{"id": "a"}]


def test_shelf_order_is_kept():
    bar = Bar({"drinks": {"rev": 3, "edits": {}, "own": []}})  # saved before there was one
    assert bar.save_drinks(3, {}, [])
    assert bar.data["drinks"]["order"] == []
    assert bar.save_drinks(4, {}, [], ["b", "a"])
    assert bar.save_drinks(5, {}, [{"id": "c"}])  # a screen that knows no order
    assert bar.data["drinks"]["order"] == ["b", "a"]


def test_pace():
    bar = Bar()
    for _ in range(20):
        bar.learn_pace("water", 1.5)
    assert 1.45 < bar.data["pace"]["water"] <= 1.5
    assert time.time() > 0


def test_bags_wait_for_a_yes():
    bar = Bar()
    first = bar.draft({"n": "A"})
    assert bar.data["bags"] == [] and bar.find_bag(first["id"]) is first
    bar.shelve(first["id"])
    assert bar.bag["opened"] == bar.bag["added"]
    with pytest.raises(ValueError):
        bar.shelve(first["id"])
    second = bar.add_bag({"n": "B"})
    assert bar.bag is second and "ended" not in first  # it went to the pantry
    bar.use_bag(first["id"])
    assert bar.bag is first and "ended" not in second
    bar.remove_bag(first["id"])
    assert bar.bag is None  # an older bag is not put back by itself
    for n in range(9):
        bar.draft({"n": str(n)})
    assert len(bar.drafts) == 5


def test_history_of_bags():
    bar = Bar()
    bag = bar.add_bag({"n": "Joe", "pic": "p", "roasted": "2026-12-01"})
    bar.change_bag(bag["id"], {"stars": 4, "note": "Fine", "opened": 1_790_000_000})
    bar.finish(bag["id"])
    assert bar.bag is None and bag["ended"] and len(bar.data["bags"]) == 1
    second = bar.again(bag["id"])
    assert bar.bag is second and second["id"] != bag["id"] and second["pic"] == "p"
    assert "stars" not in second and "note" not in second and second["roasted"] == ""
    # a new scan of the open bag keeps its day, its rating and its cups
    bar.change_bag(second["id"], {"stars": 5})
    scan = bar.draft({"n": "Joe Medium", "box": None})
    kept = bar.replace(scan["id"], second["id"])
    assert kept is scan and bar.bag is scan  # reviews that come later still land here
    second = kept
    assert (kept["id"], kept["stars"], kept["n"], kept["pic"]) == (second["id"], 5, "Joe Medium", "p")
    assert len(bar.data["bags"]) == 2 and "box" not in kept
    bar.remove_bag(bag["id"])
    assert bar.labels_used() == {"p"}
    for call in (bar.finish, bar.again):
        with pytest.raises(ValueError):
            call("x")


def test_pantry():
    bar = Bar()
    joe = bar.add_bag({"n": "Joe"})
    kona = bar.add_bag({"n": "Kona"}, pantry=True)
    assert bar.bag is joe and "opened" not in kona and kona["bought"]
    bar.use_bag(kona["id"])
    assert bar.bag is kona and kona["opened"] and "ended" not in joe
    bar.to_pantry(kona["id"])
    assert bar.bag is None and kona["opened"]
    bar.finish(joe["id"])
    bar.to_pantry(joe["id"])  # it was not empty after all
    assert "ended" not in joe


def test_a_correction_counts_for_the_coffee():
    bar = Bar()
    old = bar.add_bag({"n": "Joe", "by": "TJ", "guessed": ["roast"], "places": [1]})
    new = bar.again(old["id"], pantry=True)
    bar.change_bag(new["id"], {"n": "Joe Dark", "roast": 3, "best": "2027-06-01"})
    assert old["n"] == "Joe Dark" and old["roast"] == 3 and "roast" not in old["guessed"]
    assert "best" not in old and old["places"] == [1]
    bar.change_bag(old["id"], {"from": "Peru"})
    assert new["from"] == "Peru" and new["places"] == old["places"] == []


def test_dates_of_a_bag():
    bar = Bar()
    bag = bar.add_bag({"n": "Joe"})
    now = bag["opened"]
    bar.change_bag(bag["id"], {"opened": now - 9 * DAY})
    assert bag["bought"] == bag["opened"]
    with pytest.raises(ValueError):
        bar.change_bag(bag["id"], {"bought": now})
    with pytest.raises(ValueError):
        bar.change_bag(bag["id"], {"ended": now - 20 * DAY})
    assert "ended" not in bag and bag["bought"] == now - 9 * DAY
    bar.change_bag(bag["id"], {"roasted": "2026-12-01", "best": "2027-06-01"})
    bar.change_bag(bag["id"], {"roasted": "", "opened": 0})
    assert "roasted" not in bag and "opened" not in bag and bag["best"] == "2027-06-01"


def test_recipes_come_back_with_the_next_bag():
    bar = Bar()
    first = bar.add_bag({"n": "Joe Whole Bean", "by": "Trader Joe's"})
    bar.save_recipe(first["id"], {"id": "latte", "n": "Latte", "s": [1]})
    bar.save_recipe(first["id"], {"id": "latte", "n": "Latte", "s": [2]})
    bar.taste(first["id"], "latte", 5)
    bar.finish(first["id"])
    second = bar.add_bag({"n": "Joe", "by": "Trader Joes"})
    assert second["tastes"] == {"latte": 5}
    bar.taste(second["id"], "latte", 0)
    assert first["tastes"] == {}
    assert [r["s"] for r in second["recipes"]] == [[2]]
    bar.drop_recipe(second["id"], "latte")
    assert first["recipes"] == second["recipes"] == []
    assert "recipes" not in bar.add_bag({"n": "Kona", "by": "Trader Joes"})
