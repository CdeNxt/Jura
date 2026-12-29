"""What the coffee bar remembers: drinks, bags of beans and every cup.

Kept in Home Assistant's storage, so all screens show the same bar.
"""

import time
import uuid
from copy import deepcopy
from typing import Callable

KEEP_CUPS = 20000
MAX_DRINKS = 60
OWN = ("id", "added", "opened", "ended", "stars", "note")  # of one bag, not of the coffee


def empty() -> dict:
    return {
        "demo": False,  # pretend without a machine added in Home Assistant
        "practice": False,  # the cups are from the practice machine
        "since": None,  # when the first cup could be logged
        "drinks": {"rev": 0, "edits": {}, "own": [], "order": []},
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
        self.drafts: dict[str, dict] = {}  # scanned, but not on the shelf yet

    # ---- drinks ----

    def save_drinks(
        self, rev: int, edits: dict, own: list, order: list | None = None
    ) -> bool:
        """False: another screen saved in the meantime, nothing is changed.

        `order` holds the ids as they stand on the shelf. Without it the order stays.
        """
        now = self.data["drinks"]
        if rev != now["rev"]:
            return False
        if len(own) > MAX_DRINKS:
            raise ValueError("Too many drinks.")
        order = now.get("order", []) if order is None else order
        self.data["drinks"] = {
            "rev": rev + 1,
            "edits": edits,
            "own": own,
            "order": order,
        }
        self.on_change()
        return True

    # ---- beans ----

    @property
    def bag(self) -> dict | None:
        return next((b for b in self.data["bags"] if b["id"] == self.data["bag"]), None)

    def add_bag(self, bag: dict) -> dict:
        return self.shelve(self.draft(bag)["id"])

    def draft(self, bag: dict) -> dict:
        """A scanned bag that waits for a yes. Only the last few are kept."""
        bag = {**bag, "id": uuid.uuid4().hex[:8]}
        self.drafts[bag["id"]] = bag
        for old in list(self.drafts)[:-5]:
            del self.drafts[old]
        return bag

    def shelve(self, bag_id: str) -> dict:
        """Onto the shelf and into the machine. It counts as opened now."""
        if (bag := self.drafts.pop(bag_id, None)) is None:
            raise ValueError("That scan is gone. Scan the bag again.")
        bag["added"] = bag["opened"] = int(time.time())
        bag.pop("box", None)
        self._put_away()
        self.data["bags"].append(bag)
        self.data["bag"] = bag["id"]
        self.on_change()
        return bag

    def _put_away(self) -> None:
        if self.bag:
            self.bag["ended"] = int(time.time())

    def replace(self, draft_id: str, bag_id: str) -> dict:
        """A new scan of a bag that is on the shelf already."""
        bag = next((b for b in self.data["bags"] if b["id"] == bag_id), None)
        if bag is None or draft_id not in self.drafts:
            raise ValueError("That scan is gone. Scan the bag again.")
        # The scan itself goes on the shelf, it may still be getting its reviews.
        new = self.drafts.pop(draft_id)
        new.pop("box", None)
        new.update({k: bag[k] for k in (*OWN, "pic") if k in bag})
        self.data["bags"] = [new if b is bag else b for b in self.data["bags"]]
        self.on_change()
        return new

    def finish(self, bag_id: str) -> None:
        """The bag is empty. It stays in the history."""
        if not (bag := next((b for b in self.data["bags"] if b["id"] == bag_id), None)):
            raise ValueError("That bag is not here any more.")
        bag["ended"] = int(time.time())
        if self.data["bag"] == bag_id:
            self.data["bag"] = None
        self.on_change()

    def again(self, bag_id: str) -> dict:
        """Another bag of the same coffee."""
        if not (bag := next((b for b in self.data["bags"] if b["id"] == bag_id), None)):
            raise ValueError("That bag is not here any more.")
        new = {k: v for k, v in bag.items() if k not in OWN}
        return self.add_bag({**deepcopy(new), "roasted": ""})

    def labels_used(self) -> set[str]:
        return {b["pic"] for b in self.data["bags"] if b.get("pic")}

    def find_bag(self, bag_id: str) -> dict | None:
        """On the shelf or still a draft."""
        for bag in self.data["bags"]:
            if bag["id"] == bag_id:
                return bag
        return self.drafts.get(bag_id)

    def checked(self, bag: dict, found: dict) -> None:
        """Take over what a second look online found. What the label said stays."""
        for key, guess in (
            ("from", "origin"),
            ("notes", "notes"),
            ("process", "process"),
            ("variety", "variety"),
        ):
            if found[key] and (not bag.get(key) or guess in bag["guessed"]):
                bag[key] = found[key]
                if key == "from":
                    bag["places"] = found["places"]
                bag["guessed"] = [g for g in bag["guessed"] if g != guess]
        for key in ("since", "text"):
            bag["maker"][key] = bag["maker"][key] or found["maker"][key]
        if found["url"]:
            bag["url"], bag["found"] = found["url"], True
        bag["reviews"] = found["reviews"]
        bag["checked"] = int(time.time())
        if any(b is bag for b in self.data["bags"]):
            self.on_change()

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
        if bag_id != self.data["bag"]:
            self._put_away()
        self.data["bag"] = bag_id
        self.bag.pop("ended", None)
        self.on_change()

    def remove_bag(self, bag_id: str) -> None:
        self.data["bags"] = [b for b in self.data["bags"] if b["id"] != bag_id]
        if self.data["bag"] == bag_id:
            self.data["bag"] = None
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
