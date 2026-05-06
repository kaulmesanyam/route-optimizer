# Route Optimizer API

This is a Django-based REST API that calculates the optimal driving route between two locations in the USA and determines the most cost-effective fuel stops along the way.

The algorithm assumes:
- The vehicle achieves **10 miles per gallon (mpg)**.
- The vehicle has a **maximum range of 500 miles**.
- The route and geometry are provided by the free OSRM routing API.
- Geocoding is handled via Open-Meteo (for bulk data loading) and OpenStreetMap's free Nominatim API (for user queries).

## Prerequisites
- Python 3.9+
- pip (Python package installer)

## Setup Instructions

1. **Clone the repository and navigate into the directory**
   ```bash
   git clone <repository-url>
   cd route-optimizer
   ```

2. **Create and activate a virtual environment**
   ```bash
   python3 -m venv venv
   source venv/bin/activate  # On Windows use `venv\Scripts\activate`
   ```

3. **Install the dependencies**
   ```bash
   pip install django djangorestframework requests tqdm
   ```

4. **Apply database migrations**
   ```bash
   python manage.py migrate
   ```

## Loading the Fuel Data
The project includes a CSV file (`fuel-prices-for-be-assessment.csv`) containing over 8,000 truck stops and their retail prices. Because these stops lack latitude and longitude coordinates, we provide a custom management command to geocode them before they are loaded into the database.

Run the data loader script:
```bash
python manage.py load_fuel_data
```
*Note: This script utilizes the free Open-Meteo geocoding API for extremely fast, non-rate-limited processing of thousands of cities. The coordinates are cached locally in `city_coordinates_cache.json` so you can safely stop and resume the script without losing progress.*

## Running the Server

Start the local Django development server:
```bash
python manage.py runserver
```

The API will be available at `http://127.0.0.1:8000/`.

## API Usage

### Plan a Route
**Endpoint:** `GET /api/plan-route/`

**Query Parameters:**
- `start` (string): The starting location (e.g., "Los Angeles, CA").
- `finish` (string): The destination location (e.g., "San Francisco, CA").

**Example Request:**
```bash
curl -X GET "http://127.0.0.1:8000/api/plan-route/?start=Los Angeles, CA&finish=San Francisco, CA"
```

**Example Response:**
```json
{
    "total_distance_miles": 382.45,
    "total_cost": 133.56,
    "stops": [
        {
            "name": "PILOT TRAVEL CENTER #123",
            "city": "Bakersfield",
            "state": "CA",
            "address": "123 Highway 99",
            "price": 3.49,
            "gallons_bought": 38.2,
            "cost": 133.56,
            "lat": 35.3733,
            "lon": -119.0187,
            "distance_along_route": 112.5
        }
    ],
    "map_geometry": {
        "coordinates": [
            [-118.24368, 34.05223],
            [-118.244, 34.053],
            ...
        ],
        "type": "LineString"
    }
}
```

## System Architecture Details
- **Routing Integration:** Only one request is sent to the OSRM routing API to generate the path. 
- **Spatial Queries:** The algorithm computes a bounding box around the generated route and fetches all applicable fuel stations from SQLite. It uses the Haversine formula to project those stations onto the nearest point on the route.
- **Greedy Optimization:** The algorithm traverses the route and dynamically calculates whether to buy just enough fuel to reach a cheaper station within range, or to fill the tank up entirely if no cheaper station exists ahead.
- **Logging:** Comprehensive Python logging traces all critical algorithm decisions, OSRM requests, and spatial filtering steps directly in the console.
