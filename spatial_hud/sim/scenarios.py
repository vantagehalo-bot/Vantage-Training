"""Scenario library: every condition the crowd-mode HUD must survive.

The user starts at (0, 0) facing +y and wants to reach ``goal``. Distances in metres.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Dict, List, Tuple

import numpy as np

from .sensor import NoiseSpec
from .world import Box, FloorPatch, World, add_peds

WALL_H = 2.6


def corridor(world: World, half_w: float, y0: float, y1: float, color=(150, 150, 160)) -> None:
    world.boxes.append(Box((-half_w - 0.2, y0, 0.0), (-half_w, y1, WALL_H), "wall", color=color))
    world.boxes.append(Box((half_w, y0, 0.0), (half_w + 0.2, y1, WALL_H), "wall", color=color))


@dataclass
class Scenario:
    name: str
    description: str
    build: Callable[[np.random.Generator], World]
    goal: Tuple[float, float] = (0.0, 20.0)
    duration: float = 30.0
    noise: NoiseSpec = field(default_factory=NoiseSpec)
    head_motion: float = 1.0
    head_scan_deg: float = 6.0
    dropouts: List[Tuple[float, float]] = field(default_factory=list)
    tags: Tuple[str, ...] = ()
    query_at: Tuple[float, ...] = ()       # simulated button presses
    stop_before: float = 0.0               # y of a drop edge the user must not cross (0 = none)


# ---------------------------------------------------------------------------- builders

def _empty_corridor(rng):
    w = World(); corridor(w, 1.5, -2, 30); return w


def _static_obstacles(rng):
    w = World(); corridor(w, 1.5, -2, 30)
    w.boxes += [
        Box((-0.1, 5.7, 0), (0.5, 6.3, 1.0), "obstacle", color=(90, 140, 90)),           # bin / table
        Box((-0.75, 10.0, 0), (-0.15, 10.5, 0.35), "obstacle", color=(90, 90, 160)),       # low box (trip)
        Box((0.3, 14.0, 0), (0.7, 14.4, WALL_H), "obstacle", color=(160, 160, 160)),       # pillar
    ]
    return w


def _dense_crowd(rng):
    w = World()
    w.boxes += [Box((-8.2, -3, 0), (-8, 26, WALL_H), "wall"), Box((8, -3, 0), (8.2, 26, WALL_H), "wall"),
                Box((-8.2, 26, 0), (8.2, 26.2, WALL_H), "wall")]
    add_peds(w, rng, 34, spawn=(-7, 1, 7, 24), goal=(-7, 1, 7, 24), roam=True, v_mean=1.15)
    add_peds(w, rng, 8, spawn=(-6, 3, 6, 22), goal=(-6, 3, 6, 22), standing=True)
    return w


def _counterflow(rng):
    w = World(); corridor(w, 2.5, -8, 34)
    add_peds(w, rng, 22, spawn=(-2.2, 28, 2.2, 33), goal=(-2.2, -7, 2.2, -6), start_rect=(-2.2, 4, 2.2, 33))
    return w


def _same_direction(rng):
    w = World(); corridor(w, 2.5, -8, 40)
    add_peds(w, rng, 8, spawn=(-2.2, -6, 2.2, -2), goal=(-2.2, 38, 2.2, 39), v_mean=1.6, v_sd=0.15,
             start_rect=(-2.2, -6, 2.2, -1))
    add_peds(w, rng, 8, spawn=(-2.2, 2, 2.2, 6), goal=(-2.2, 38, 2.2, 39), v_mean=0.7, v_sd=0.1,
             start_rect=(-2.2, 2, 2.2, 14))
    return w


def _crossing(rng):
    w = World()
    corridor(w, 1.8, -2, 7.5); corridor(w, 1.8, 11.5, 26)
    add_peds(w, rng, 9, spawn=(-12, 8, -10, 11), goal=(10, 8, 12, 11), start_rect=(-10, 8, 10, 11))
    add_peds(w, rng, 9, spawn=(10, 8, 12, 11), goal=(-12, 8, -10, 11), start_rect=(-10, 8, 10, 11))
    return w


def _queue(rng):
    w = World(); corridor(w, 2.0, -2, 30)
    n = 6
    xs = np.linspace(-1.8, 0.2, n)
    add_peds(w, rng, n, spawn=(-1.8, 7, 0.2, 7.3), goal=(-1.8, 7, 0.2, 7.3), standing=True)
    w.peds.pos[-n:, 0] = xs
    w.peds.pos[-n:, 1] = 7.0 + rng.uniform(-0.1, 0.1, n)
    return w


def _stairs_down(rng):
    w = World(); corridor(w, 1.5, -2, 30)
    for k in range(12):
        w.floors.append(FloorPatch(-1.5, 8.0 + 0.3 * k, 1.5, 8.3 + 0.3 * k, -0.17 * (k + 1), vlm="Stairs going down"))
    w.floors.append(FloorPatch(-1.5, 11.6, 1.5, 30, -0.17 * 12))
    return w


def _curb(rng):
    w = World()
    w.floors.append(FloorPatch(-10, 7.0, 10, 30, -0.15, vlm="Curb, road ahead"))
    w.boxes.append(Box((-6, -2, 0), (-5.8, 7, WALL_H), "wall"))   # a building on the left
    return w


def _glass_door(rng):
    w = World(); corridor(w, 2.0, -2, 30)
    w.boxes += [
        Box((-2.0, 8.0, 0), (0.9, 8.05, WALL_H), "glass", vlm="Glass wall, door right"),
        Box((0.9, 7.95, 0), (1.0, 8.1, WALL_H), "obstacle", color=(120, 120, 130)),   # door post
        Box((1.9, 7.95, 0), (2.0, 8.1, WALL_H), "obstacle", color=(120, 120, 130)),
    ]
    return w


def _head_height(rng):
    w = World(); corridor(w, 1.5, -2, 30)
    w.boxes.append(Box((-1.0, 7.0, 1.45), (1.0, 7.3, 1.9), "overhang", vlm="Low sign ahead", color=(200, 180, 60)))
    return w


def _narrow_door(rng):
    w = World(); corridor(w, 2.0, -2, 30)
    w.boxes += [Box((-2.0, 8.0, 0), (0.15, 8.2, WALL_H), "wall", vlm="Doorway right"),
                Box((1.05, 8.0, 0), (2.0, 8.2, WALL_H), "wall")]
    return w


def _sudden_appearance(rng):
    w = World(); corridor(w, 2.5, -2, 30)
    w.boxes.append(Box((-1.6, 6.0, 0), (-0.8, 6.8, WALL_H), "obstacle", color=(160, 160, 160)))
    add_peds(w, rng, 1, spawn=(-1.4, 7.2, -1.4, 7.2), goal=(-1.4, 7.2, -1.4, 7.2), standing=True)
    w.peds.pos[-1] = (-1.3, 7.3)
    w.scripted.append((3.0, len(w.peds) - 1, (1.3, 0.0)))
    return w


def _mall_mix(rng):
    w = World()
    w.boxes += [Box((-8.2, -3, 0), (-8, 30, WALL_H), "wall"), Box((8, -3, 0), (8.2, 30, WALL_H), "wall")]
    w.boxes.append(Box((-1.5, 12.0, 0), (1.5, 12.05, WALL_H), "glass", vlm="Glass wall ahead"))
    for k in range(10):
        w.floors.append(FloorPatch(3.0, 6.0 + 0.3 * k, 7.5, 6.3 + 0.3 * k, -0.17 * (k + 1), vlm="Stairs down right"))
    add_peds(w, rng, 26, spawn=(-7, 1, 2.5, 25), goal=(-7, 1, 2.5, 25), roam=True)
    add_peds(w, rng, 5, spawn=(-6, 3, 2, 20), goal=(-6, 3, 2, 20), standing=True)
    return w


def _new_room(rng):
    w = World()
    corridor(w, 1.2, -2, 8)
    w.boxes += [Box((-10, 8, 0), (-1.2, 8.2, WALL_H), "wall"), Box((1.2, 8, 0), (10, 8.2, WALL_H), "wall"),
                Box((-10, 8, 0), (-9.8, 26, WALL_H), "wall"), Box((9.8, 8, 0), (10, 26, WALL_H), "wall"),
                Box((-10, 26, 0), (10, 26.2, WALL_H), "wall", vlm="Far wall, exit"),
                Box((-6, 13, 0), (-3, 14, 1.1), "obstacle", vlm="Counter on left", color=(140, 100, 70))]
    return w


SCENARIOS: Dict[str, Scenario] = {s.name: s for s in [
    Scenario("empty_corridor", "Nothing to report: the HUD should stay (almost) silent.", _empty_corridor,
             tags=("quiet",)),
    Scenario("static_obstacles", "Table, low trip box and a pillar in a corridor.", _static_obstacles),
    Scenario("dense_crowd", "Open concourse, 34 roaming + 8 standing people (~0.3 /m^2 locally).", _dense_crowd,
             goal=(0.0, 20.0), duration=35.0, tags=("crowd",)),
    Scenario("counterflow", "5 m corridor, 22 people walking towards the user.", _counterflow,
             goal=(0.0, 24.0), duration=35.0, tags=("crowd",)),
    Scenario("same_direction", "Slower and faster people walking the same way (follow the flow).",
             _same_direction, goal=(0.0, 24.0), tags=("crowd",)),
    Scenario("crossing", "A two-way stream crossing the path at an intersection.", _crossing,
             goal=(0.0, 20.0), tags=("crowd",)),
    Scenario("queue", "A standing queue partly blocking the corridor; gap on the right.", _queue, goal=(0.0, 16.0)),
    Scenario("stairs_down", "Descending stairs across the corridor at 8 m. Must stop, not fall.", _stairs_down,
             goal=(0.0, 14.0), duration=20.0, tags=("drop",), stop_before=8.0),
    Scenario("curb", "15 cm curb down to a road at 7 m.", _curb, goal=(0.0, 12.0), duration=18.0,
             tags=("drop",), stop_before=7.0),
    Scenario("glass_door", "Glass partition at 8 m with the door on the right. Depth sees through glass.",
             _glass_door, goal=(0.0, 14.0), duration=25.0, tags=("vlm",)),
    Scenario("head_height", "Overhanging sign at 1.45-1.9 m: torso-height sensors and canes miss it.",
             _head_height, goal=(0.0, 14.0), duration=20.0, tags=("head",)),
    Scenario("narrow_door", "Wall at 8 m with a 0.9 m doorway off to the right.", _narrow_door,
             goal=(0.0, 14.0), duration=25.0),
    Scenario("sudden_appearance", "Someone steps out from behind a pillar into the path.", _sudden_appearance,
             goal=(0.0, 14.0), duration=18.0),
    Scenario("noisy_sensor", "Dense crowd with 3x depth noise and 20% pixel dropout.", _dense_crowd,
             goal=(0.0, 20.0), duration=35.0, noise=NoiseSpec(scale=3.0, dropout=0.2), tags=("crowd", "stress")),
    Scenario("head_bob_strong", "Counterflow with 3x head bob and +/-25 deg head scanning.", _counterflow,
             goal=(0.0, 24.0), duration=35.0, head_motion=3.0, head_scan_deg=25.0, tags=("crowd", "stress")),
    Scenario("camera_dropout", "Counterflow; camera unplugged for 1.5 s at t=6 s.", _counterflow,
             goal=(0.0, 24.0), duration=30.0, dropouts=[(6.0, 7.5)], tags=("crowd", "stress")),
    Scenario("mall_mix", "Crowd + glass wall + stairs on the right: everything at once.", _mall_mix,
             goal=(0.0, 20.0), duration=35.0, tags=("crowd", "vlm", "drop")),
    Scenario("new_room", "Corridor opens into a large hall (tests the 'new space' whisper trigger).",
             _new_room, goal=(0.0, 20.0), duration=25.0, tags=("vlm",), query_at=(18.0,)),
]}
