"""
Route + fuel stop planning.

External calls per request (cached in memory afterwards):
  - Nominatim to geocode the start and finish strings (2 calls)
  - OSRM for the driving route (1 call)
Fuel stations come from our own database, so no extra API calls are needed.
"""
import math
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache

import requests

from .models import FuelStation

NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
OSRM_URL = "https://router.project-osrm.org/route/v1/driving"
HEADERS = {"User-Agent": "fuel-route-assessment"}

MAX_RANGE_MILES = 500
MPG = 10
DETOUR_MILES = 10  # how far off the route a station can be
METERS_PER_MILE = 1609.34


class RoutingError(Exception):
    pass


@lru_cache(maxsize=256)
def geocode(place):
    resp = requests.get(
        NOMINATIM_URL,
        params={"q": place, "format": "json", "countrycodes": "us", "limit": 1},
        headers=HEADERS,
        timeout=10,
    )
    resp.raise_for_status()
    results = resp.json()
    if not results:
        raise RoutingError(f"Could not find '{place}' in the USA")
    return float(results[0]["lat"]), float(results[0]["lon"])


@lru_cache(maxsize=256)
def get_route(start, finish):
    """One OSRM call. Returns (geometry, total_miles)."""
    with ThreadPoolExecutor(max_workers=2) as pool:
        # geocode start and finish at the same time
        f1, f2 = pool.submit(geocode, start), pool.submit(geocode, finish)
        (lat1, lon1), (lat2, lon2) = f1.result(), f2.result()
    resp = requests.get(
        f"{OSRM_URL}/{lon1},{lat1};{lon2},{lat2}",
        params={"overview": "full", "geometries": "geojson"},
        headers=HEADERS,
        timeout=20,
    )
    resp.raise_for_status()
    data = resp.json()
    if data.get("code") != "Ok" or not data.get("routes"):
        raise RoutingError("No driving route found between these points")
    route = data["routes"][0]
    coords = route["geometry"]["coordinates"]  # [[lon, lat], ...]
    points = [(lat, lon) for lon, lat in coords]
    return points, route["distance"] / METERS_PER_MILE


def miles_between(p1, p2):
    """Fast flat-earth approximation, accurate enough at this scale."""
    dlat = p2[0] - p1[0]
    dlon = (p2[1] - p1[1]) * math.cos(math.radians((p1[0] + p2[0]) / 2))
    return 69.0 * math.sqrt(dlat * dlat + dlon * dlon)


def sample_route(points, step_miles):
    """Thin out the route polyline, keeping cumulative mileage per point."""
    samples = [(points[0], 0.0)]
    travelled = 0.0
    last_kept = 0.0
    for prev, cur in zip(points, points[1:]):
        travelled += miles_between(prev, cur)
        if travelled - last_kept >= step_miles:
            samples.append((cur, travelled))
            last_kept = travelled
    samples.append((points[-1], travelled))
    return samples


def stations_along_route(points, total_miles):
    """Stations within DETOUR_MILES of the route, tagged with their mile marker."""
    samples = sample_route(points, step_miles=5)
    # the simplified polyline cuts corners, so stretch its mile markers to
    # match the real road distance reported by OSRM
    polyline_miles = samples[-1][1]
    scale = total_miles / polyline_miles if polyline_miles else 1.0
    lats = [p[0] for p, _ in samples]
    lons = [p[1] for p, _ in samples]
    pad = 0.3  # ~20 miles
    candidates = FuelStation.objects.filter(
        lat__gte=min(lats) - pad, lat__lte=max(lats) + pad,
        lon__gte=min(lons) - pad, lon__lte=max(lons) + pad,
    )

    # coarse pass first so we don't compare every station against every point
    coarse = samples[::10] or samples
    found = []
    for st in candidates:
        pos = (st.lat, st.lon)
        if min(miles_between(pos, p) for p, _ in coarse) > DETOUR_MILES + 60:
            continue
        dist, marker = min(
            (miles_between(pos, p), mile) for p, mile in samples
        )
        if dist <= DETOUR_MILES:
            found.append({"station": st, "mile": marker * scale})
    found.sort(key=lambda x: x["mile"])
    return found


def pick_fuel_stops(stations, total_miles):
    """
    Greedy: while the finish is out of range, fill up at the cheapest
    station reachable on the current tank. Tank starts full.
    """
    stops = []
    position = 0.0
    while total_miles - position > MAX_RANGE_MILES:
        reachable = [
            s for s in stations
            if position < s["mile"] <= position + MAX_RANGE_MILES
        ]
        if not reachable:
            raise RoutingError(
                "No fuel station found within range - route not drivable with a 500 mile tank"
            )
        # cheapest wins; on equal price prefer the one further along
        best = min(reachable, key=lambda s: (s["station"].price, -s["mile"]))
        stops.append(best)
        position = best["mile"]
    return stops


def plan_trip(start, finish):
    points, total_miles = get_route(start, finish)
    stations = stations_along_route(points, total_miles)
    stops = pick_fuel_stops(stations, total_miles)

    # each leg's fuel is bought at the stop that starts the leg; fuel for the
    # first leg is treated as bought at the first stop (or the cheapest
    # station on the route if the trip needs no stop at all)
    total_cost = 0.0
    legs = [s["mile"] for s in stops] + [total_miles]
    prices = []
    if stops:
        prices = [stops[0]["station"].price] + [s["station"].price for s in stops]
    elif stations:
        cheapest = min(stations, key=lambda s: s["station"].price)
        prices = [cheapest["station"].price]
        legs = [total_miles]
    prev = 0.0
    for end, price in zip(legs, prices):
        total_cost += (end - prev) / MPG * price
        prev = end

    return {
        "start": start,
        "finish": finish,
        "start_coords": {"lat": points[0][0], "lon": points[0][1]},
        "finish_coords": {"lat": points[-1][0], "lon": points[-1][1]},
        "total_distance_miles": round(total_miles, 1),
        "total_fuel_cost_usd": round(total_cost, 2),
        "gallons_used": round(total_miles / MPG, 1),
        "fuel_stops": [
            {
                "name": s["station"].name,
                "address": s["station"].address,
                "city": s["station"].city,
                "state": s["station"].state,
                "price_per_gallon": round(s["station"].price, 3),
                "mile_marker": round(s["mile"], 1),
                "lat": s["station"].lat,
                "lon": s["station"].lon,
            }
            for s in stops
        ],
    }
