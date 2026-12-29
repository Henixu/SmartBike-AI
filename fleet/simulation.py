"""Simulated position of the bikes being ridden, for the administrators' live map.

SmartBike bikes have no GPS. Each ride follows an invented loop around the stations close to its start, at a
steady city speed, sped up so the bikes visibly move on the map. The position depends only on the rental and on the time elapsed, so nothing is stored and
every administrator sees the bike at the same place.
"""
import math
import random

SPEED_KMH = 12
SPEEDUP = 10
KM_PER_DEGREE = 111.32
NEARBY_STATIONS = 5
STOPS = 3
MIN_RIDE_MINUTES, MAX_RIDE_MINUTES = 15, 60
DETOUR_KM = 0.4  # stops are near the stations, not exactly on them


def _km(a, b) -> float:
    """Distance between two (lat, lng) points; the flat approximation is fine at city scale."""
    x = (b[1] - a[1]) * math.cos(math.radians((a[0] + b[0]) / 2))
    return math.hypot(b[0] - a[0], x) * KM_PER_DEGREE


def route(rental_id: int | str, start, stations) -> list[tuple[float, float]]:
    """Closed loop of (lat, lng) points that starts and ends at ``start``."""
    rng = random.Random(rental_id)
    nearby = sorted((p for p in stations if p != start), key=lambda p: (_km(start, p), p))[:NEARBY_STATIONS]
    stops = rng.sample(nearby, min(STOPS, len(nearby)))
    stops += [start] * (STOPS - len(stops))
    shift = DETOUR_KM / KM_PER_DEGREE
    detours = [(lat + rng.uniform(-shift, shift), lng + rng.uniform(-shift, shift)) for lat, lng in stops]
    return [start, *detours, start]


def position(path, elapsed_seconds: float) -> tuple[float, float]:
    """Where a bike that follows ``path`` in a loop is after ``elapsed_seconds``."""
    legs = [(a, b, _km(a, b)) for a, b in zip(path, path[1:])]
    total = sum(length for *_, length in legs)
    if total == 0:
        return path[0]
    left = (max(0.0, elapsed_seconds) / 3600 * SPEED_KMH * SPEEDUP) % total
    for a, b, length in legs:
        if left < length:
            share = left / length
            return a[0] + (b[0] - a[0]) * share, a[1] + (b[1] - a[1]) * share
        left -= length
    return path[-1]


def pick_bikes(bikes, count: int) -> list:
    """``count`` bikes for the simulated rides: always the same ones, even when another bike comes or goes."""
    return sorted(bikes, key=lambda bike: random.Random(bike.pk).random())[:count]


def current_ride(bike_id: int, timestamp: float) -> tuple[int, float]:
    """``(ride number, seconds since it started)`` of a bike that is ridden again and again.

    Each bike has its own ride length and its own shift, so rides start and end at different moments.
    """
    rng = random.Random(f"ride-{bike_id}")
    length = rng.randint(MIN_RIDE_MINUTES, MAX_RIDE_MINUTES) * 60
    number, elapsed = divmod(timestamp + rng.uniform(0, length), length)
    return int(number), elapsed
