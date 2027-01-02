"""What the coffee bar remembers: drinks, bags of beans and every cup.

Kept in Home Assistant's storage, so all screens show the same bar.
"""

import re
import time
import unicodedata
import uuid
from copy import deepcopy
from typing import Callable

KEEP_CUPS = 20000
DAY = 86400
MAX_DRINKS = 60
MAX_RECIPES = 80
# Of one bag, not of the coffee
DATES = ("bought", "opened", "ended", "roasted", "best")
OWN = ("id", "added", "stars", "note", *DATES)
# Of the coffee: a correction is meant for every bag of it. The value is what was guessed.
COFFEE = {
    "n": "name",
    "by": "roaster",
    "roast": "roast",
    "form": "form",
    "decaf": "decaf",
    "flavored": "flavored",
    "from": "origin",
    "notes": "notes",
}
GONE = "That bag is not here any more."
# Words that say nothing about which coffee it is
PLAIN = set(
    "coffee coffees whole bean beans ground roast roasted roasting roasters the co "
    "company".split()
)


def coffee_key(bag: dict) -> str:
    """The same for every bag of a coffee, also if a label was read a bit differently."""
    text = unicodedata.normalize("NFD", f"{bag.get('by', '')} {bag.get('n', '')}".lower())
    words = re.sub(r"[^a-z0-9 ]", "", text).split()
    return " ".join(sorted(w for w in words if w not in PLAIN))

LOG = ("since", "cups", "counts", "owed", "pace")  # what belongs to one machine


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
        "real": None,  # the log of the real machine while the demo runs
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

    # A bag is in the machine (data["bag"]), finished ("ended"), or in the pantry.
    # One that was never in the machine has no "opened".

    def _bag(self, bag_id: str) -> dict:
        for bag in self.data["bags"]:
            if bag["id"] == bag_id:
                return bag
        raise ValueError(GONE)

    def _same(self, bag: dict) -> list[dict]:
        """All bags of this coffee."""
        key = coffee_key(bag)
        return [b for b in self.data["bags"] if b is bag or coffee_key(b) == key]

    def add_bag(self, bag: dict, pantry: bool = False) -> dict:
        return self.shelve(self.draft(bag)["id"], pantry)

    def draft(self, bag: dict) -> dict:
        """A scanned bag that waits for a yes. Only the last few are kept."""
        bag = {**bag, "id": uuid.uuid4().hex[:8]}
        self.drafts[bag["id"]] = bag
        for old in list(self.drafts)[:-5]:
            del self.drafts[old]
        return bag

    def shelve(self, bag_id: str, pantry: bool = False) -> dict:
        """Into the machine, which opens it, or into the pantry as it is."""
        if (bag := self.drafts.pop(bag_id, None)) is None:
            raise ValueError("That scan is gone. Scan the bag again.")
        bag["added"] = bag["bought"] = int(time.time())
        bag.pop("box", None)
        self._keep_recipes(bag)
        self.data["bags"].append(bag)
        if not pantry:
            bag["opened"] = bag["added"]
            self.data["bag"] = bag["id"]
        self.on_change()
        return bag

    def _keep_recipes(self, bag: dict) -> None:
        """What was liked with the last bag of this coffee comes back with the next, and its label."""
        for old in reversed(self._same(bag)):
            for key in ("recipes", "tastes"):
                if old is not bag and old.get(key) and key not in bag:
                    bag[key] = deepcopy(old[key])
            if old is not bag and old.get("printed") and not bag.get("printed"):
                bag["pic"], bag["printed"] = old["pic"], True

    def save_recipe(self, bag_id: str, recipe: dict) -> None:
        """A drink as it is liked with this coffee."""
        bag = self._bag(bag_id)
        kept = [r for r in bag.get("recipes", []) if r["id"] != recipe["id"]]
        if len(kept) >= MAX_RECIPES:
            raise ValueError("That's all the recipes one coffee can keep.")
        for b in self._same(bag):
            b["recipes"] = deepcopy([*kept, recipe])
        self.on_change()

    def drop_recipe(self, bag_id: str, drink_id: str) -> None:
        bag = self._bag(bag_id)
        kept = [r for r in bag.get("recipes", []) if r["id"] != drink_id]
        for b in self._same(bag):
            b["recipes"] = deepcopy(kept)
        self.on_change()

    def taste(self, bag_id: str, drink_id: str, stars: int) -> None:
        """How a drink tastes with this coffee. 0 takes the stars away."""
        bag = self._bag(bag_id)
        tastes = {**bag.get("tastes", {}), drink_id: stars}
        tastes = {k: v for k, v in tastes.items() if v}
        for b in self._same(bag):
            b["tastes"] = dict(tastes)
        self.on_change()

    def replace(self, draft_id: str, bag_id: str) -> dict:
        """A new scan of a bag that is on the shelf already."""
        bag = next((b for b in self.data["bags"] if b["id"] == bag_id), None)
        if bag is None or draft_id not in self.drafts:
            raise ValueError("That scan is gone. Scan the bag again.")
        # The scan itself goes on the shelf, it may still be getting its reviews.
        new = self.drafts.pop(draft_id)
        new.pop("box", None)
        read = {k: new[k] for k in ("roasted", "best") if new.get(k)}
        new.update({k: bag[k] for k in (*OWN, "pic", "printed", "recipes", "tastes") if k in bag})
        new.update(read)  # a date on the label is newer than what was kept
        self.data["bags"] = [new if b is bag else b for b in self.data["bags"]]
        self.on_change()
        return new

    def finish(self, bag_id: str) -> None:
        """The bag is empty. It stays in the history."""
        self._bag(bag_id)["ended"] = int(time.time())
        if self.data["bag"] == bag_id:
            self.data["bag"] = None
        self.on_change()

    def to_pantry(self, bag_id: str) -> None:
        """Set aside, to be used later. An opened bag stays an opened one."""
        self._bag(bag_id).pop("ended", None)
        if self.data["bag"] == bag_id:
            self.data["bag"] = None
        self.on_change()

    def again(self, bag_id: str, pantry: bool = False) -> dict:
        """Another bag of the same coffee."""
        bag = self._bag(bag_id)
        new = deepcopy({k: v for k, v in bag.items() if k not in OWN})
        new |= {"roasted": "", "best": ""}
        return self.add_bag(new, pantry)

    def set_label(self, bag: dict, pic: str) -> None:
        """A redrawn label. Other bags of this coffee without one get it too."""
        for b in self._same(bag):
            if b is bag or not b.get("printed"):
                b["pic"], b["printed"] = pic, True
        bag["pic"], bag["printed"] = pic, True  # also a bag not on the shelf yet

    def plain_label(self, bag_id: str) -> None:
        """The drawn label didn't turn out well."""
        for b in self._same(self._bag(bag_id)):
            b.pop("pic", None)
            b.pop("printed", None)
        self.on_change()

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
        maker = bag["maker"]
        for key in ("since", "city", "at"):
            maker[key] = maker.get(key) or found["maker"].get(key) or maker.get(key, "")
        # written with the page of this very coffee at hand, so better than the first
        maker["text"] = found["maker"]["text"] or maker["text"]
        bag["about"] = found.get("about") or bag.get("about", "")
        if found["url"]:  # facts about a coffee that was only typed in
            for key in ("roast", "flavored", "decaf"):
                if key in bag["guessed"] and found.get(key) is not None:
                    bag[key] = found[key]
                    bag["guessed"] = [g for g in bag["guessed"] if g != key]
        if found["url"]:
            bag["url"], bag["found"] = found["url"], True
        bag["reviews"] = found["reviews"]
        bag["checked"] = int(time.time())
        if any(b is bag for b in self.data["bags"]):
            self.on_change()

    def change_bag(self, bag_id: str, changes: dict) -> None:
        """0 or an empty text takes a date away."""
        bag = self._bag(bag_id)
        new = {**bag, **{k: v for k, v in changes.items() if k not in ("id", "added")}}
        for key in DATES:
            if key in changes and not changes[key]:
                new.pop(key, None)
        if new.get("ended") and new["ended"] < new.get("opened", 0) - DAY:
            raise ValueError("That is before the bag was opened.")
        if "bought" in changes and new.get("bought", 0) > new.get("opened", 1e11) + DAY:
            raise ValueError("That is after the bag was opened.")
        if "opened" in changes and new.get("opened"):
            new["bought"] = min(new.get("bought", new["opened"]), new["opened"])
        for key in DATES:
            if key not in new:
                bag.pop(key, None)
        about = {k: changes[k] for k in COFFEE if k in changes}
        if about.get("from", bag.get("from")) != bag.get("from"):
            about["places"] = []  # the map only knows what was looked up
        same = self._same(bag)  # by the name as it was
        bag.update(new)
        for b in same if about else []:
            b.update(deepcopy(about))
            known = {COFFEE[k] for k in about if k in COFFEE}
            b["guessed"] = [g for g in b.get("guessed", []) if g not in known]
        self.on_change()

    def use_bag(self, bag_id: str) -> None:
        """Into the machine. The bag that was in it goes to the pantry."""
        bag = self._bag(bag_id)
        self.data["bag"] = bag_id
        bag.pop("ended", None)
        bag.setdefault("opened", int(time.time()))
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
        """Cups that were never poured are dropped when the pretending ends.

        What was logged before it waits, and comes back then.
        """
        if self.data["practice"] == practice:
            return
        fresh = empty()
        log = None if practice else self.data["real"]
        self.data["real"] = {k: self.data[k] for k in LOG} if practice else None
        for key in LOG:
            self.data[key] = (log or fresh)[key]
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
