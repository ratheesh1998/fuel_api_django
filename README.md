# Fuel Route Planner

Django API that plans a driving route between two US locations and picks the
most cost-effective fuel stops along the way, based on the provided fuel
prices file. Assumes a 500 mile tank range and 10 MPG.

## Setup

```
pip install -r requirements.txt
python manage.py migrate
python manage.py import_stations data/fuel-prices.csv
python manage.py runserver
```

The import step is one-time. The CSV has no coordinates, so the command
resolves each station's city/state to lat/lon using the free GeoNames US
postal dataset (downloaded once into `data/US.zip`) - no geocoding API calls
are needed at request time.

## API

```
GET /api/route/?start=New York, NY&finish=Los Angeles, CA
```

Response:

- `total_distance_miles`, `gallons_used`, `total_fuel_cost_usd`
- `start_coords` / `finish_coords`
- `fuel_stops` - name, city/state, price per gallon, mile marker, coordinates

There is also a small map page at `/` (Leaflet) that calls the API and shows
the trip with the fuel stop markers, useful for a quick demo.

## How it works

1. Start and finish are geocoded with Nominatim (OpenStreetMap), both
   requests run in parallel.
2. One call to the OSRM public server returns the route shape and distance.
   Results of both are cached in memory, so repeating a query makes no
   external calls at all.
3. Stations within 10 miles of the route are looked up in the database
   (bounding box filter first, then distance to the route polyline) and tagged
   with their mile marker along the route.
4. Fuel stops are chosen greedily: while the destination is further than the
   tank range, refuel at the cheapest station reachable on the current tank.
5. Total cost assumes 10 MPG, with each leg's fuel bought at the stop where
   the leg starts. Trips shorter than the range are priced at the cheapest
   station on the route.

External API usage per new request: 2 geocoding calls + 1 routing call.
