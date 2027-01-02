"""Recipes of several steps on a machine that only knows single products.

The machine takes one product at a time and has no "queue the next one". This
module turns a recipe into as few machine commands as it can, sends the first,
watches the machine until it is done, and only then sends the next.

It never guesses: when it can't tell that a pour has ended, it stops and asks.
Starting a product while another one runs is reported to cancel it.
"""

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Callable

from .device import Device

_LOGGER = logging.getLogger(__name__)

# machine product names for the kinds of step a recipe can have
KINDS = {
    "espresso": ("Espresso",),
    "coffee": ("Coffee",),
    "water": ("Hotwater Portion", "Hotwater Portion(normal)", "Hotwater"),
    "foam": ("Milk Foam",),
}
AMOUNT = {"foam": "milk_foam_amount"}  # all others: water_amount
MAX_STEPS = 6

POLL = 1.0
START_TIMEOUT = 25  # no sign of life from the machine after the command
WARM_TIMEOUT = 180  # wait this long for a machine that is heating or rinsing
BLOCK_TIMEOUT = 600  # wait this long for water, the tray or the grounds
LOST_TIMEOUT = 60  # give up after this long without a connection
ASK_TIMEOUT = 600  # nobody answered whether the pour has ended
SETTLE = 2.5  # quiet time between two products

# progress values (PROGRESS_STATE_INTAKE in the machine files)
PROGRESS_ENJOY = 0x3E

# seconds before the first drop, and seconds per ml (or per second of foam)
PACE = {
    "espresso": (12, 0.35),
    "coffee": (12, 0.28),
    "water": (4, 0.16),
    "foam": (9, 1.0),
}


class RecipeError(ValueError):
    """The recipe can't be made on this machine; the text is for people."""


@dataclass
class Command:
    """One product for the machine, covering one or more recipe steps."""

    product: dict
    values: dict[str, int]
    steps: list[int]
    seconds: float
    rest: float = 0  # pause after it, for a milk break
    parts: list = field(default_factory=list)  # per step: seconds before, pouring

    @property
    def name(self) -> str:
        return self.product["@Name"]


def find_product(products: list[dict], names) -> dict | None:
    for name in names:
        for product in products:
            if product["@Name"] == name and product.get("@Active") != "false":
                return product
    return None


def limits(products: list[dict]) -> dict[str, dict]:
    """What this machine can pour for every kind of step."""
    result = {}
    for kind, names in KINDS.items():
        if not (product := find_product(products, names)):
            continue
        amount = product[AMOUNT.get(kind, "water_amount").upper()]
        info = {
            "min": int(amount["@Min"]),
            "max": int(amount["@Max"]),
            "step": int(amount["@Step"]),
            "amt": int(amount["@Value"]),
        }
        if strength := product.get("COFFEE_STRENGTH"):
            info["str"] = int(strength["@Default"], 16)
            info["str_max"] = max(int(i["@Value"], 16) for i in strength["ITEM"])
        if temperature := product.get("TEMPERATURE"):
            info["tmp"] = int(temperature["@Default"], 16)
        result[kind] = info
    return result


def check_steps(products: list[dict], steps: list[dict]) -> list[dict]:
    """Return clean steps, or raise with the reason in plain words."""
    if not isinstance(steps, list) or not 1 <= len(steps) <= MAX_STEPS:
        raise RecipeError(f"A drink needs 1 to {MAX_STEPS} steps.")

    can = limits(products)
    clean = []
    for step in steps:
        kind = step.get("k")
        if kind not in can:
            raise RecipeError(f"This machine can't pour {kind}.")
        limit = can[kind]
        amount = step.get("amt")
        if (
            not isinstance(amount, int)
            or isinstance(amount, bool)
            or not limit["min"] <= amount <= limit["max"]
            or amount % limit["step"]
        ):
            raise RecipeError(
                f"{kind} can be {limit['min']} to {limit['max']}, not {amount}."
            )
        new = {"k": kind, "amt": amount}
        for key, low, high in (("str", 1, limit.get("str_max")), ("tmp", 0, 2)):
            if key not in limit:
                continue
            value = step.get(key, limit[key])
            if not isinstance(value, int) or not low <= value <= high:
                raise RecipeError(f"{kind} can't have {key} {value}.")
            new[key] = value
        if kind == "foam" and step.get("brk"):
            new["brk"] = max(0, min(60, int(step["brk"])))
        clean.append(new)
    return clean


def _fits(product: dict | None, attr: str, value: int) -> bool:
    limit = product and product.get(attr.upper())
    return bool(limit) and int(limit["@Min"]) <= value <= int(limit["@Max"])


def seconds(step: dict, pace: dict | None = None) -> tuple[float, float]:
    """How long a step usually takes: before the first drop, and pouring."""
    first, each = PACE[step["k"]]
    factor = (pace or {}).get(step["k"], 1)
    return first * factor, each * step["amt"] * factor


def plan(products: list[dict], steps: list[dict], pace: dict | None = None):
    """Turn recipe steps into machine commands.

    Milk and coffee next to each other are one product on the machine
    (cappuccino, latte macchiato, flat white), so they go out as one command:
    the machine then does the change-over itself.
    """
    latte = find_product(products, ("Latte Macchiato",))
    cappuccino = find_product(products, ("Cappuccino",))
    flat_white = find_product(products, ("1 Flat White", "Flat White"))
    macchiato = find_product(products, ("Espresso Macchiato",))

    commands = []
    i = 0
    while i < len(steps):
        step = steps[i]
        after = steps[i + 1] if i + 1 < len(steps) else None
        product, foam, brew = None, None, None

        if after and step["k"] == "foam" and after["k"] in ("espresso", "coffee"):
            foam, brew = step, after
            if foam.get("brk") and latte and latte.get("MILK_BREAK"):
                options = (latte,)
            else:
                options = (cappuccino, macchiato)
        elif after and after["k"] == "foam" and step["k"] in ("espresso", "coffee"):
            # a foam step that starts the next pair stays with that pair
            third = steps[i + 2] if i + 2 < len(steps) else None
            if not (third and third["k"] in ("espresso", "coffee")):
                foam, brew = after, step
            options = (flat_white,)

        if foam:
            product = next(
                (
                    p
                    for p in options
                    if _fits(p, "water_amount", brew["amt"])
                    and _fits(p, "milk_foam_amount", foam["amt"])
                ),
                None,
            )

        if product:
            values = {
                "coffee_strength": brew["str"],
                "water_amount": brew["amt"],
                "temperature": brew["tmp"],
                "milk_foam_amount": foam["amt"],
            }
            rest = 0
            if product.get("MILK_BREAK"):
                values["milk_break"] = foam.get("brk", 0)
            # after coffee, a break belongs before whatever comes next
            elif foam is after:
                rest = foam.get("brk", 0)
            one, two = seconds(step, pace), seconds(after, pace)
            two = (two[0] + values.get("milk_break", 0), two[1])
            commands.append(
                Command(
                    product, values, [i, i + 1], sum(one + two), rest, [one, two]
                )
            )
            i += 2
            continue

        product = find_product(products, KINDS[step["k"]])
        values = {AMOUNT.get(step["k"], "water_amount"): step["amt"]}
        if "str" in step:
            values["coffee_strength"] = step["str"]
        if "tmp" in step:
            values["temperature"] = step["tmp"]
        one = seconds(step, pace)
        commands.append(
            Command(product, values, [i], sum(one), step.get("brk", 0), [one])
        )
        i += 1

    return commands


class Watch:
    """Decides from what the machine reports whether one product has ended."""

    def __init__(self, before: dict, expected: float, now: float):
        self.before = before
        self.expected = expected
        self.begin = now
        self.blocked = 0.0
        self.last = now
        self.started = False
        self.quiet = 0

    def poured(self, now: float) -> float:
        return now - self.begin - self.blocked

    def look(self, status: dict, now: float) -> str:
        """Returns pouring, blocked, done or unsure."""
        step, self.last = now - self.last, now
        if status["block"]:
            self.blocked += step
            self.started = True  # it reports a problem with this product
            self.quiet = 0
            return "blocked"

        poured = self.poured(now)
        ready, progress = status["ready"], status["progress"]
        changed = progress is not None and progress != self.before["progress"]
        if (self.before["ready"] and not ready) or changed:
            self.started = True

        # never sooner than half the usual time, whatever the machine says
        if self.started and poured > self.expected * 0.5:
            if progress is not None and progress[:1] == bytes([PROGRESS_ENJOY]):
                return "done"
            if status["enjoy"] and not self.before["enjoy"]:
                return "done"
            self.quiet = self.quiet + 1 if ready else 0
            if self.quiet >= 3 and self.before["ready"]:
                return "done"

        if not self.started and poured > START_TIMEOUT:
            return "unsure"
        if poured > self.expected * 2 + 20:
            return "unsure"
        return "pouring"


@dataclass
class Brew:
    """One drink being made."""

    id: str
    drink: dict
    commands: list[Command]
    at: int = 0
    phase: str = "starting"
    text: str = ""
    begun: float = field(default_factory=time.time)
    step_begun: float = 0
    done: list[int] = field(default_factory=list)  # finished recipe steps
    products: list[str] = field(default_factory=list)  # finished products
    paces: list = field(default_factory=list)  # kind, how long against the guess
    stop: bool = False
    trace: list = field(default_factory=list)

    @property
    def active(self) -> bool:
        return self.phase not in ("done", "stopped", "failed")

    def as_dict(self) -> dict:
        command = self.commands[min(self.at, len(self.commands) - 1)]
        return {
            "id": self.id,
            "drink": self.drink,
            "phase": self.phase,
            "text": self.text,
            "steps": command.steps,
            "parts": [[round(t, 1) for t in part] for part in command.parts],
            "since": round(time.time() - self.step_begun, 1)
            if self.phase == "pouring"
            else 0,
            "done": self.done,
            "more": self.at < len(self.commands) - 1 and not self.stop,
        }


class Brewer:
    """Makes one drink at a time on one machine."""

    def __init__(self, device: Device, on_change: Callable, on_end: Callable):
        self.device = device
        self.on_change = on_change
        self.on_end = on_end
        self.brew: Brew | None = None
        self.task: asyncio.Task | None = None
        self.answer: asyncio.Event = asyncio.Event()

    @property
    def busy(self) -> bool:
        return bool(self.brew and self.brew.active)

    def start(self, brew_id: str, drink: dict, pace: dict | None = None) -> Brew:
        if self.busy:
            raise RecipeError("Another drink is being made.")
        steps = check_steps(self.device.products, drink["s"])
        drink = {**drink, "s": steps}
        commands = plan(self.device.products, steps, pace)
        self.brew = Brew(brew_id, drink, commands)
        self.answer.clear()
        self.task = asyncio.get_running_loop().create_task(self._run(self.brew))
        return self.brew

    def stop(self) -> None:
        """No next product. What pours now has to be stopped at the machine."""
        if self.busy:
            self.brew.stop = True
            self.answer.set()
            self.on_change()

    def go_on(self) -> None:
        """A person says that the pour has ended."""
        if self.busy and self.brew.phase == "asking":
            self.answer.set()

    async def async_shutdown(self) -> None:
        if self.task and not self.task.done():
            self.task.cancel()
            try:
                await self.task
            except asyncio.CancelledError:
                pass

    def _phase(self, phase: str, text: str = "") -> None:
        if (self.brew.phase, self.brew.text) != (phase, text):
            self.brew.phase, self.brew.text = phase, text
            _LOGGER.debug("brew %s: %s %s", self.brew.id, phase, text)
            self.on_change()

    async def _status(self) -> dict | None:
        status = await self.device.read_status()
        if status:
            self.brew.trace.append(
                [
                    round(time.time() - self.brew.begun, 1),
                    status["raw"].hex(),
                    status["progress"].hex() if status["progress"] else None,
                ]
            )
            del self.brew.trace[:-600]
        return status

    async def _wait_ready(self) -> dict | None:
        """Wait until the machine takes a product. None: stopped or given up."""
        begin = time.monotonic()
        while not self.brew.stop:
            waited = time.monotonic() - begin
            if not (status := await self._status()):
                if waited > LOST_TIMEOUT:
                    raise RecipeError("The coffee machine doesn't answer.")
                self._phase("waiting", "Reaching the coffee machine")
            elif status["block"]:
                if waited > BLOCK_TIMEOUT:
                    raise RecipeError(f"{status['block']} and start again.")
                self._phase("waiting", status["block"])
            elif status["wait"]:
                if waited > WARM_TIMEOUT:
                    raise RecipeError("The coffee machine didn't get ready.")
                self._phase("waiting", status["wait"])
            elif self.device.seen_ready and not status["ready"]:
                if waited > WARM_TIMEOUT:
                    raise RecipeError("The coffee machine didn't get ready.")
                self._phase("waiting", "Waiting for the coffee machine")
            else:
                return status
            await asyncio.sleep(POLL)
        return None

    async def _pour(self, command: Command, before: dict) -> bool:
        """Send one product and watch it. False: nobody knows if it ended."""
        brew = self.brew
        sent = True
        try:
            await self.device.start(command.product, command.values)
        except Exception as e:  # may have reached the machine anyway
            _LOGGER.info("no answer to the start command", exc_info=e)
            sent = False
        brew.step_begun = begun = time.time()
        self._phase("pouring")

        watch = Watch(before, command.seconds, time.monotonic())
        lost = 0.0
        while True:
            await asyncio.sleep(POLL)
            now = time.monotonic()
            if not (status := await self._status()):
                lost = lost or now
                if now - lost > LOST_TIMEOUT:
                    raise RecipeError("Lost touch with the coffee machine.")
                continue
            lost = 0.0
            state = watch.look(status, now)
            if state == "done":
                if len(command.steps) == 1:
                    step = brew.drink["s"][command.steps[0]]
                    brew.paces.append((step["k"], watch.poured(now) / sum(seconds(step))))
                return True
            if state == "blocked":
                brew.step_begun = begun + watch.blocked  # the pour stands still
                self._phase("blocked", status["block"])
            elif state == "unsure":
                if not sent and not watch.started:
                    raise RecipeError("The coffee machine didn't start.")
                return False
            else:
                self._phase("pouring")

    async def _ask(self) -> None:
        """Wait for a person when the machine leaves it open."""
        self.answer.clear()
        self._phase("asking", "Has it stopped pouring?")
        try:
            await asyncio.wait_for(self.answer.wait(), ASK_TIMEOUT)
        except TimeoutError:
            self.brew.stop = True

    async def _run(self, brew: Brew) -> None:
        end, text = "failed", "Something went wrong."
        try:
            for i, command in enumerate(brew.commands):
                if not (before := await self._wait_ready()):
                    break
                brew.at = i
                sure = await self._pour(command, before)
                last = i == len(brew.commands) - 1
                if not sure and not last and not brew.stop:
                    await self._ask()
                brew.done += command.steps
                brew.products.append(command.name)
                if last or brew.stop:
                    break
                self._phase("between")
                await asyncio.sleep(max(SETTLE, command.rest))
            whole = len(brew.done) == len(brew.drink["s"])
            end, text = ("done" if whole else "stopped"), ""
        except RecipeError as e:
            text = str(e)
        except asyncio.CancelledError:
            text = "Home Assistant stopped while it was pouring."
            raise
        except Exception as e:
            _LOGGER.exception("brewing failed", exc_info=e)
        finally:
            self._phase(end, text)
            self.on_end(brew)
