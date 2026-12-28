"""What the coffee bar remembers: drinks, bags of beans and every cup.

Kept in Home Assistant's storage, so all screens show the same bar.
"""

import time
import uuid
from typing import Callable

KEEP_CUPS = 20000
MAX_DRINKS = 60


def empty() -> dict:
    return {
        "demo": False,  # pretend without a machine added in Home Assistant
        "practice": False,  # the cups are from the practice machine
        "since": None,  # when the first cup could be logged
        "drinks": {"rev": 0, "edits": {}, "own": []},
        "bags": [],
        "bag": None,
        "cups": [],
        "counts": {},
        "owed": {},
        "pace": {},
    }


class Bar:
    def __init__(self, data: dict | None = None):
        self.data = {**empty(), **(data or {})}
        self.on_change: Callable = lambda: None

    # ---- drinks ----

    def save_drinks(self, rev: int, edits: dict, own: list) -> bool:
        """False: another screen saved in the meantime, nothing is changed."""
        now = self.data["drinks"]
        if rev != now["rev"]:
            return False
        if len(own) > MAX_DRINKS:
            raise ValueError("Too many drinks.")
        self.data["drinks"] = {"rev": rev + 1, "edits": edits, "own": own}
        self.on_change()
        return True

    # ---- beans ----

    @property
    def bag(self) -> dict | None:
        return next((b for b in self.data["bags"] if b["id"] == self.data["bag"]), None)

    def add_bag(self, bag: dict) -> dict:
        bag = {**bag, "id": uuid.uuid4().hex[:8], "added": int(time.time())}
        self.data["bags"].append(bag)
        self.data["bag"] = bag["id"]
        self.on_change()
        return bag

    def change_bag(self, bag_id: str, changes: dict) -> None:
        for bag in self.data["bags"]:
            if bag["id"] == bag_id:
                bag.update({k: v for k, v in changes.items() if k not in ("id", "added")})
                self.on_change()
                return
        raise ValueError("That bag is not here any more.")

    def use_bag(self, bag_id: str) -> None:
        if not any(b["id"] == bag_id for b in self.data["bags"]):
            raise ValueError("That bag is not here any more.")
        self.data["bag"] = bag_id
        self.on_change()

    def remove_bag(self, bag_id: str) -> None:
        self.data["bags"] = [b for b in self.data["bags"] if b["id"] != bag_id]
        if self.data["bag"] == bag_id:
            self.data["bag"] = self.data["bags"][-1]["id"] if self.data["bags"] else None
        self.on_change()

    # ---- cups ----

    def set_demo(self, on: bool) -> None:
        if self.data["demo"] != on:
            self.data["demo"] = on
            self.on_change()

    def begin(self, practice: bool) -> None:
        """Cups that were never poured are dropped when the pretending ends."""
        if self.data["practice"] and not practice:
            fresh = empty()
            for key in ("since", "cups", "counts", "owed", "pace"):
                self.data[key] = fresh[key]
        if self.data["practice"] != practice:
            self.data["practice"] = practice
            self.on_change()

    def _cup(self, name: str, **more) -> dict:
        cup = {"t": int(time.time()), "n": name, "bag": self.data["bag"], **more}
        self.data["cups"].append(cup)
        del self.data["cups"][:-KEEP_CUPS]
        return cup

    def log_brew(
        self, key: str, drink: dict, done: list[int], products: list[str]
    ) -> None:
        """A drink from the bar. Only what really poured counts."""
        if not done:
            return
        for name in products:  # the machine's own counter goes up as well
            self.data["owed"][name] = self.data["owed"].get(name, 0) + 1
        steps = [s for i, s in enumerate(drink["s"]) if i in done]
        self._cup(drink["n"], b=key, d=drink.get("id"), s=steps, w="bar")
        self.on_change()

    def rate(self, key: str, verdict: str) -> None:
        for cup in reversed(self.data["cups"][-50:]):
            if cup.get("b") == key:
                cup["r"] = verdict
                self.on_change()
                return

    def log_counts(self, counts: dict[str, int]) -> int:
        """Finds the cups made with the buttons on the machine.

        The machine keeps a count for every product, but no times. What it
        counted since the last look, and the bar didn't make, was made there.
        """
        if not counts:
            return 0
        before = self.data["counts"]
        self.data["counts"] = dict(counts)
        if not before:
            self.data["since"] = self.data["since"] or int(time.time())
            self.data["owed"] = {}
            self.on_change()
            return 0

        found = 0
        for name, count in counts.items():
            new = count - before.get(name, count)
            if new <= 0:
                continue
            own = min(new, self.data["owed"].get(name, 0))
            if own:
                self.data["owed"][name] -= own
            # a big jump is a misread or a long time without connection
            for _ in range(min(new - own, 20)):
                self._cup(name, w="machine")
                found += 1
        if before != counts:
            self.on_change()
        return found

    def learn_pace(self, kind: str, factor: float) -> None:
        """How long this machine really takes, next to the built-in guess."""
        old = self.data["pace"].get(kind, 1)
        self.data["pace"][kind] = round(old * 0.7 + min(2, max(0.5, factor)) * 0.3, 3)
        self.on_change()

    def as_dict(self) -> dict:
        """For the screens; the cups are asked for separately."""
        keys = ("since", "drinks", "bags", "bag")
        return {k: self.data[k] for k in keys} | {"cups": len(self.data["cups"])}
