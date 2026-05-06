import csv
import json
import os
import requests
import time
from tqdm import tqdm
from django.core.management.base import BaseCommand
from fuel_stops.models import FuelStation
from django.conf import settings

class Command(BaseCommand):
    help = 'Load fuel prices from CSV and geocode the cities'

    def handle(self, *args, **kwargs):
        csv_path = os.path.join(settings.BASE_DIR, 'fuel-prices-for-be-assessment.csv')
        cache_path = os.path.join(settings.BASE_DIR, 'city_coordinates_cache.json')
        
        if os.path.exists(cache_path):
            with open(cache_path, 'r') as f:
                city_cache = json.load(f)
        else:
            city_cache = {}

        self.stdout.write(self.style.SUCCESS(f"Reading CSV from {csv_path}"))
        
        stations = []
        with open(csv_path, newline='') as csvfile:
            reader = csv.DictReader(csvfile)
            for row in reader:
                stations.append(row)

        unique_cities = list(set((row['City'].strip(), row['State'].strip()) for row in stations))
        self.stdout.write(self.style.SUCCESS(f"Found {len(unique_cities)} unique cities. Geocoding..."))
        
        new_geocoded = 0
        try:
            for city, state in tqdm(unique_cities, desc="Geocoding Cities"):
                cache_key = f"{city}, {state}"
                if cache_key not in city_cache:
                    url = f"https://nominatim.openstreetmap.org/search"
                    params = {
                        'city': city,
                        'state': state,
                        'country': 'USA',
                        'format': 'json',
                        'limit': 1
                    }
                    headers = {
                        'User-Agent': 'RouteOptimizerApp/1.1 (kaulsanyam@gmail.com)'
                    }
                    response = requests.get(url, params=params, headers=headers)
                    if response.status_code == 200:
                        data = response.json()
                        if data:
                            city_cache[cache_key] = {
                                'lat': float(data[0]['lat']),
                                'lon': float(data[0]['lon'])
                            }
                        else:
                            city_cache[cache_key] = None
                    else:
                        self.stdout.write(self.style.ERROR(f"Error {response.status_code} for {cache_key}"))
                        break
                    
                    new_geocoded += 1
                    time.sleep(1.1) # Respect Nominatim limit
                    
                    if new_geocoded % 50 == 0:
                        with open(cache_path, 'w') as f:
                            json.dump(city_cache, f)
                        self.stdout.write(self.style.SUCCESS(f"Geocoded {new_geocoded} cities..."))
        except KeyboardInterrupt:
            self.stdout.write(self.style.WARNING("Interrupted. Saving cache..."))
        
        with open(cache_path, 'w') as f:
            json.dump(city_cache, f)
            
        self.stdout.write(self.style.SUCCESS("Loading data to database..."))
        FuelStation.objects.all().delete()
        
        batch = []
        for row in tqdm(stations, desc="Loading Stations to DB"):
            city = row['City'].strip()
            state = row['State'].strip()
            cache_key = f"{city}, {state}"
            
            coords = city_cache.get(cache_key)
            lat = coords['lat'] if coords else None
            lon = coords['lon'] if coords else None
            
            try:
                retail_price = float(row['Retail Price'])
            except ValueError:
                retail_price = 0.0

            batch.append(FuelStation(
                opis_id=int(row['OPIS Truckstop ID']),
                name=row['Truckstop Name'],
                address=row['Address'],
                city=city,
                state=state,
                rack_id=int(row['Rack ID']),
                retail_price=retail_price,
                latitude=lat,
                longitude=lon
            ))
            
            if len(batch) >= 1000:
                FuelStation.objects.bulk_create(batch)
                batch = []
                
        if batch:
            FuelStation.objects.bulk_create(batch)
            
        self.stdout.write(self.style.SUCCESS("Successfully loaded fuel stations!"))
