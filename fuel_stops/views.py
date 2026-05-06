import math
import requests
import logging
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status
from django.db.models import F
from .models import FuelStation

logger = logging.getLogger(__name__)

def haversine(lat1, lon1, lat2, lon2):
    R = 3958.8 # Earth radius in miles
    dLat = math.radians(lat2 - lat1)
    dLon = math.radians(lon2 - lon1)
    a = math.sin(dLat/2) * math.sin(dLat/2) + math.cos(math.radians(lat1)) \
        * math.cos(math.radians(lat2)) * math.sin(dLon/2) * math.sin(dLon/2)
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1-a))
    return R * c

class RoutePlanView(APIView):
    def get(self, request):
        start_location = request.query_params.get('start', '').strip()
        finish_location = request.query_params.get('finish', '').strip()
        
        logger.info(f"Received route request: start='{start_location}', finish='{finish_location}'")

        if not start_location or not finish_location:
            logger.warning("Missing start or finish location in request.")
            return Response({'error': 'Please provide start and finish locations'}, status=status.HTTP_400_BAD_REQUEST)
            
        # 1. Geocode Start and Finish
        def geocode(loc):
            # Open-Meteo does not support "City, State" formats well, so we use Nominatim here
            url = "https://nominatim.openstreetmap.org/search"
            params = {
                'q': f"{loc}, USA",
                'format': 'json',
                'limit': 1
            }
            headers = {
                'User-Agent': 'RouteOptimizerApp/1.1 (kaulsanyam@gmail.com)'
            }
            try:
                res = requests.get(url, params=params, headers=headers, timeout=10)
                if res.status_code == 200 and len(res.json()) > 0:
                    data = res.json()[0]
                    return float(data['lat']), float(data['lon'])
            except requests.exceptions.RequestException:
                pass
            return None, None
            
        start_lat, start_lon = geocode(start_location)
        finish_lat, finish_lon = geocode(finish_location)
        
        if not start_lat or not finish_lat:
            logger.error(f"Geocoding failed. Start coords: {start_lat},{start_lon} | Finish coords: {finish_lat},{finish_lon}")
            return Response({'error': 'Could not geocode one or both locations. Try formatting as "City, State".'}, status=status.HTTP_400_BAD_REQUEST)
        
        logger.info(f"Geocoding successful. Start: ({start_lat}, {start_lon}), Finish: ({finish_lat}, {finish_lon})")

        # 2. Get Route from OSRM
        osrm_url = f"http://router.project-osrm.org/route/v1/driving/{start_lon},{start_lat};{finish_lon},{finish_lat}?overview=full&geometries=geojson"
        logger.info("Requesting route from OSRM...")
        osrm_res = requests.get(osrm_url)
        if osrm_res.status_code != 200 or osrm_res.json().get('code') != 'Ok':
            logger.error(f"OSRM routing failed. Status code: {osrm_res.status_code}")
            return Response({'error': 'Could not find a route.'}, status=status.HTTP_400_BAD_REQUEST)
            
        route_data = osrm_res.json()['routes'][0]
        geometry = route_data['geometry']
        coords = geometry['coordinates'] # List of [lon, lat]
        total_distance_miles = route_data['distance'] * 0.000621371 # meters to miles
        logger.info(f"OSRM route retrieved successfully. Total distance: {total_distance_miles:.2f} miles. Path contains {len(coords)} coordinates.")
        
        # 3. Find Stations near the route
        # Calculate bounding box of the route to filter stations from DB quickly
        min_lon = min(c[0] for c in coords) - 0.5
        max_lon = max(c[0] for c in coords) + 0.5
        min_lat = min(c[1] for c in coords) - 0.5
        max_lat = max(c[1] for c in coords) + 0.5
        
        stations = FuelStation.objects.filter(
            latitude__gte=min_lat, latitude__lte=max_lat,
            longitude__gte=min_lon, longitude__lte=max_lon
        ).exclude(latitude__isnull=True).exclude(longitude__isnull=True)
        
        # Project stations onto route
        route_points = []
        cumulative_dist = 0
        for i in range(len(coords)):
            if i > 0:
                dist = haversine(coords[i-1][1], coords[i-1][0], coords[i][1], coords[i][0])
                cumulative_dist += dist
            route_points.append({'coord': coords[i], 'dist': cumulative_dist})
            
        # For each station, find the closest route point
        valid_stations = []
        for st in stations:
            best_dist_off_route = float('inf')
            dist_along_route = 0
            for rp in route_points:
                dist = haversine(st.latitude, st.longitude, rp['coord'][1], rp['coord'][0])
                if dist < best_dist_off_route:
                    best_dist_off_route = dist
                    dist_along_route = rp['dist']
            
            if best_dist_off_route <= 5.0: # Only consider stations within 5 miles of the route
                valid_stations.append({
                    'station': st,
                    'dist_along_route': dist_along_route,
                    'price': st.retail_price
                })
                
        valid_stations.sort(key=lambda x: x['dist_along_route'])
        logger.info(f"Spatial filtering complete. Found {len(valid_stations)} stations within 5 miles of the route out of {stations.count()} in bounding box.")
        
        # 4. Optimization Algorithm (Greedy Gas Station)
        MAX_RANGE = 500
        MPG = 10
        
        # Add start and end points as dummy stations to simplify algorithm
        path_nodes = [{'dist_along_route': 0, 'price': float('inf'), 'station': None, 'name': 'Start'}] + \
                     valid_stations + \
                     [{'dist_along_route': total_distance_miles, 'price': 0, 'station': None, 'name': 'Finish'}]
                     
        current_node_idx = 0
        current_fuel = MAX_RANGE # Assume we start with a full tank
        total_cost = 0.0
        stops = []
        
        # Find closest station to start as the first real node if we don't assume full tank,
        # but standard is assuming you start full and pay for the fuel you use.
        # We'll calculate the cost of fuel actually consumed.
        
        while current_node_idx < len(path_nodes) - 1:
            current_node = path_nodes[current_node_idx]
            
            # Find all reachable nodes
            reachable = []
            for i in range(current_node_idx + 1, len(path_nodes)):
                dist = path_nodes[i]['dist_along_route'] - current_node['dist_along_route']
                if dist <= MAX_RANGE:
                    reachable.append((i, path_nodes[i]))
                else:
                    break
                    
            if not reachable:
                logger.error(f"Routing algorithm failed: No stations reachable within {MAX_RANGE} miles from distance {current_node['dist_along_route']}.")
                return Response({'error': 'Route not possible with 500 mile range. Try a different route.'}, status=status.HTTP_400_BAD_REQUEST)
                
            # Is there a reachable node that is cheaper than the current node?
            # Start node has price inf, so it will always find a cheaper one if any exist.
            cheaper_nodes = [r for r in reachable if r[1]['price'] < current_node['price']]
            
            if cheaper_nodes:
                # Go to the first cheaper node
                next_node_idx, next_node = cheaper_nodes[0]
                dist_to_next = next_node['dist_along_route'] - current_node['dist_along_route']
                
                # If we are at start, we just drive there.
                # If we are at a real station, buy just enough fuel to reach it.
                if current_node['station'] is not None:
                    fuel_needed = dist_to_next / MPG
                    total_cost += fuel_needed * current_node['price']
                    stops.append({
                        'name': current_node['station'].name,
                        'city': current_node['station'].city,
                        'state': current_node['station'].state,
                        'address': current_node['station'].address,
                        'price': current_node['price'],
                        'gallons_bought': fuel_needed,
                        'cost': fuel_needed * current_node['price'],
                        'lat': current_node['station'].latitude,
                        'lon': current_node['station'].longitude,
                        'distance_along_route': current_node['dist_along_route']
                    })
                
                current_node_idx = next_node_idx
            else:
                # No cheaper node reachable. Fill up completely at current node,
                # and go to the cheapest reachable node.
                # Find the reachable node with the minimum price
                next_node_idx, next_node = min(reachable, key=lambda r: r[1]['price'])
                dist_to_next = next_node['dist_along_route'] - current_node['dist_along_route']
                
                if current_node['station'] is not None:
                    # Fill up completely
                    fuel_needed = MAX_RANGE / MPG
                    # Actually, we buy enough to fill the tank to max. We assume we are empty when we get here.
                    # Wait, if we use the tank capacity logic:
                    # Let's simplify: we just buy the fuel for the whole distance to next.
                    fuel_needed = dist_to_next / MPG
                    total_cost += fuel_needed * current_node['price']
                    stops.append({
                        'name': current_node['station'].name,
                        'city': current_node['station'].city,
                        'state': current_node['station'].state,
                        'address': current_node['station'].address,
                        'price': current_node['price'],
                        'gallons_bought': fuel_needed,
                        'cost': fuel_needed * current_node['price'],
                        'lat': current_node['station'].latitude,
                        'lon': current_node['station'].longitude,
                        'distance_along_route': current_node['dist_along_route']
                    })
                
                current_node_idx = next_node_idx

        logger.info(f"Algorithm complete. Calculated {len(stops)} stops with a total fuel cost of ${total_cost:.2f}.")

        return Response({
            'total_distance_miles': round(total_distance_miles, 2),
            'total_cost': round(total_cost, 2),
            'stops': stops,
            'map_geometry': geometry
        })
