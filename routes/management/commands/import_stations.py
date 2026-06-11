import csv
import io
import urllib.request
import zipfile
from collections import defaultdict

from django.conf import settings
from django.core.management.base import BaseCommand

from routes.models import FuelStation

# GeoNames free US postal code dump - used to resolve city/state -> lat/lon
# without hitting any geocoding API.
GEONAMES_URL = "https://download.geonames.org/export/zip/US.zip"


class Command(BaseCommand):
    help = "Load the fuel prices CSV into the FuelStation table (one time setup)."

    def add_arguments(self, parser):
        parser.add_argument("csv_path", help="Path to the fuel prices CSV")

    def handle(self, csv_path, **options):
        city_coords = self.build_city_lookup()
        self.stdout.write(f"Loaded coordinates for {len(city_coords)} US cities")

        # keep the cheapest price per truckstop (the CSV has duplicate rows)
        stations = {}
        skipped = 0
        with open(csv_path, newline="", encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                key = (row["City"].strip().lower(), row["State"].strip().upper())
                coords = city_coords.get(key)
                if not coords:
                    skipped += 1
                    continue
                opis_id = int(row["OPIS Truckstop ID"])
                price = float(row["Retail Price"])
                if opis_id in stations and stations[opis_id].price <= price:
                    continue
                stations[opis_id] = FuelStation(
                    opis_id=opis_id,
                    name=row["Truckstop Name"].strip(),
                    address=row["Address"].strip(),
                    city=row["City"].strip(),
                    state=row["State"].strip().upper(),
                    price=price,
                    lat=coords[0],
                    lon=coords[1],
                )

        FuelStation.objects.all().delete()
        FuelStation.objects.bulk_create(stations.values())
        self.stdout.write(self.style.SUCCESS(
            f"Imported {len(stations)} stations ({skipped} rows skipped, city not found)"
        ))

    def build_city_lookup(self):
        """Return {(city, state): (lat, lon)} averaged over the city's zip codes."""
        zip_path = settings.BASE_DIR / "data" / "US.zip"
        if not zip_path.exists():
            self.stdout.write("Downloading GeoNames US postal data...")
            urllib.request.urlretrieve(GEONAMES_URL, zip_path)

        sums = defaultdict(lambda: [0.0, 0.0, 0])
        with zipfile.ZipFile(zip_path) as zf:
            with zf.open("US.txt") as f:
                for line in io.TextIOWrapper(f, encoding="utf-8"):
                    parts = line.split("\t")
                    # columns: country, zip, place name, state name, state code, ..., lat, lon
                    city, state, lat, lon = parts[2], parts[4], parts[9], parts[10]
                    entry = sums[(city.strip().lower(), state)]
                    entry[0] += float(lat)
                    entry[1] += float(lon)
                    entry[2] += 1

        return {
            key: (s_lat / n, s_lon / n)
            for key, (s_lat, s_lon, n) in sums.items()
        }
