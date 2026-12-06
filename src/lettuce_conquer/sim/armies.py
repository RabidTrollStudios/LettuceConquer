"""Strategies: which behavior tree each army's planner and each of its unit kinds runs.

A strategy is plain JSON, so students can write their own without touching code:

    {"name": "Blitz", "description": "...",
     "trees": {"planner": "planner_blitz", "spud": "unit_worker", "cabbage": "unit_fighter", ...}}

Each tree is either the name of a built-in tree (a file in lettuce_conquer/trees/) or a whole tree
object written inline. Kinds a strategy leaves out use the default trees. Built-in strategies live in
lettuce_conquer/trees/strategies/; any other strategy file can be loaded by its path.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path

from lettuce_conquer.sim import bt, data
from lettuce_conquer.sim import trees as tree_lib

STRATEGY_DIR = tree_lib.TREE_DIR / "strategies"
KINDS = ("planner",) + tuple(data.UNIT_SPEED)   # what a strategy can set a tree for
MAX_STRATEGY_BYTES = 1_000_000                  # a strategy file is data; refuse anything this large


@dataclass
class Strategy:
    name: str
    trees: dict = field(default_factory=dict)   # kind -> tree name or inline tree object
    description: str = ""
    source: str = ""                             # where it was loaded from (display only)

    def resolved(self) -> dict:
        """kind -> (key, tree): every kind filled in, defaults where the strategy says nothing."""
        out = {}
        for kind in KINDS:
            ref = self.trees.get(kind, data.DEFAULT_TREES[kind])
            out[kind] = resolve_tree(ref)
        return out

    def embedded(self) -> dict:
        """The strategy with every tree written inline: a self-contained copy for match files, so a
        replay still works after the built-in trees change."""
        return {"name": self.name, "description": self.description,
                "trees": {kind: tree for kind, (_, tree) in self.resolved().items()}}

    def fingerprint(self) -> str:
        """A short hash of exactly what this strategy runs (its resolved trees)."""
        text = json.dumps(self.embedded()["trees"], sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def tree_key(tree: dict) -> str:
    """A tree's key: a fingerprint of its content. The same tree gets the same key however it was
    referenced (by a built-in name or written out inline, as in a match file), so games that run the same
    trees hash the same."""
    text = json.dumps(tree, sort_keys=True, separators=(",", ":"))
    return "t" + hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def resolve_tree(ref) -> tuple[str, dict]:
    """A tree reference (a built-in name or an inline tree) as (key, validated tree)."""
    if isinstance(ref, str):
        if ref not in tree_lib.names():
            raise ValueError(f"no built-in tree named {ref!r} (there are: {', '.join(tree_lib.names())})")
        tree = tree_lib.load(ref)
        return tree_key(tree), tree
    if not isinstance(ref, dict):
        raise ValueError(f"a tree must be a built-in tree's name or a tree object, not {type(ref).__name__}")
    errors = bt.validate(ref)
    if errors:
        raise ValueError("inline tree is invalid:\n  " + "\n  ".join(errors))
    return tree_key(ref), ref


def from_dict(raw, source: str = "") -> Strategy:
    """Check a strategy's JSON and build it. Raises ValueError with a readable message."""
    if not isinstance(raw, dict):
        raise ValueError("a strategy must be a JSON object")
    trees = raw.get("trees", {})
    if not isinstance(trees, dict):
        raise ValueError("'trees' must be an object mapping kinds to trees")
    unknown = sorted(set(trees) - set(KINDS))
    if unknown:
        raise ValueError(f"unknown kinds {unknown}; a strategy can set trees for {list(KINDS)}")
    name = raw.get("name") or Path(source).stem or "unnamed"
    if not isinstance(name, str):
        raise ValueError("'name' must be text")
    strategy = Strategy(name, dict(trees), str(raw.get("description", "")), source)
    for kind, (key, tree) in strategy.resolved().items():  # fail now, not mid-match
        scope = tree.get("scope", "unit")
        want = "team" if kind == "planner" else "unit"
        if scope != want:
            raise ValueError(f"the {kind} tree {key!r} is a {scope} tree; it needs to be a {want} tree")
    return strategy


def builtin_names() -> list[str]:
    return sorted(p.stem for p in STRATEGY_DIR.glob("*.json"))


def load(ref) -> Strategy:
    """A strategy from a built-in name, a file path, a dict, or an existing Strategy."""
    if isinstance(ref, Strategy):
        return ref
    if isinstance(ref, dict):
        return from_dict(ref, "inline")
    ref = str(ref)
    path = STRATEGY_DIR / f"{ref}.json" if ref in builtin_names() else Path(ref)
    if not path.is_file():
        raise ValueError(f"no strategy {ref!r}: not a built-in ({', '.join(builtin_names())}) or a file")
    if path.stat().st_size > MAX_STRATEGY_BYTES:
        raise ValueError(f"{path} is too large to be a strategy")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as err:
        raise ValueError(f"{path} is not valid JSON: {err}") from None
    return from_dict(raw, str(path))


def default() -> Strategy:
    return load("default")


# Actions that only do something for some unit kinds (they fail for any other).
ONLY_FOR = {"tend": ("spud",), "dig": ("spud",), "attack": tuple(data.ATTACK)}


def _leaves(node: dict):
    if node.get("type") in ("action", "condition"):
        yield node
    for child in node.get("children", ()):
        yield from _leaves(child)
    if "child" in node:
        yield from _leaves(node["child"])


def warnings(strategy: Strategy) -> list[str]:
    """Things that are valid but can't work: a kind running a tree with actions only other kinds can do."""
    out = []
    for kind, (_, tree) in strategy.resolved().items():
        if kind == "planner":
            continue
        for leaf in _leaves(tree["root"]):
            allowed = ONLY_FOR.get(leaf.get("name"))
            if allowed and kind not in allowed:
                out.append(f"the {kind} tree uses '{leaf['name']}', which only works for {', '.join(allowed)}; "
                           f"for a {kind} it always fails")
    return sorted(set(out))
