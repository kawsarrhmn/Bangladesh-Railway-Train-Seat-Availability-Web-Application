from typing import Dict, List, Tuple
import requests, time, copy
from colorama import Fore, init

init(autoreset=True)

API_BASE_URL = 'https://railspaapi.shohoz.com/v1.0/web'
SEAT_AVAILABILITY = {'AVAILABLE': 1, 'IN_PROCESS': 2}

BANGLA_COACH_ORDER = [
    "KA", "KHA", "GA", "GHA", "UMA", "CHA", "SCHA", "JA", "JHA", "NEO",
    "TA", "THA", "DA", "DHA", "TO", "THO", "DOA", "DANT", "XTR1", "XTR2", "XTR3", "XTR4", "XTR5", "SLR"
]
COACH_INDEX = {coach: idx for idx, coach in enumerate(BANGLA_COACH_ORDER)}

SEARCH_CACHE = {}
SEARCH_CACHE_TTL = 120

TOKEN = None
DEVICE_KEY = None
DEVICE_ID = None

def set_token(token: str, device_key: str = None, device_id: str = None):
    global TOKEN, DEVICE_KEY, DEVICE_ID
    TOKEN = token
    DEVICE_KEY = device_key
    DEVICE_ID = device_id

def auth_headers():
    headers = {
        "Authorization": f"Bearer {TOKEN}",
        "Accept": "application/json",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36",
        "Origin": "https://eticket.railway.gov.bd",
        "Referer": "https://eticket.railway.gov.bd/",
    }
    if DEVICE_ID:
        headers["x-device-id"] = DEVICE_ID
    if DEVICE_KEY:
        headers["x-device-key"] = DEVICE_KEY
    return headers

def sort_seat_number(seat: str) -> tuple:
    parts = seat.split('-')
    coach = parts[0]
    coach_order = COACH_INDEX.get(coach, len(BANGLA_COACH_ORDER) + 1)
    coach_fallback = coach if coach not in COACH_INDEX else ""
    if len(parts) == 2:
        try:
            return (coach_order, coach_fallback, int(parts[1]), '')
        except ValueError:
            return (coach_order, coach_fallback, 0, parts[1])
    elif len(parts) == 3:
        try:
            return (coach_order, coach_fallback, int(parts[2]), parts[1])
        except ValueError:
            return (coach_order, coach_fallback, 0, parts[1])
    return (len(BANGLA_COACH_ORDER) + 1, seat, 0, '')

def _parse_seat_layout(data):
    seat_layout = data.get("data", {}).get("seatLayout", [])
    seats = [(seat["seat_number"], seat["seat_availability"], seat["ticket_type"])
             for layout in seat_layout
             for row in layout["layout"]
             for seat in row]
    available_seats = [num for num, avail, _ in seats if avail == SEAT_AVAILABILITY['AVAILABLE']]
    booking_process_seats = [num for num, avail, ttype in seats
                             if avail == SEAT_AVAILABILITY['IN_PROCESS'] and ttype in {1, 2, 3}]
    return (sorted(available_seats, key=sort_seat_number),
            sorted(booking_process_seats, key=sort_seat_number),
            len(available_seats), len(booking_process_seats), False, {})

def _error_message(response):
    try:
        error_data = response.json()
    except Exception:
        return ""
    messages = error_data.get("error", {}).get("messages", [])
    if isinstance(messages, list) and messages:
        return str(messages[0])
    if isinstance(messages, dict):
        errors = messages.get("errors")
        if isinstance(errors, dict) and errors:
            first = next(iter(errors.values()))
            return str(first[0] if isinstance(first, list) and first else first)
        return messages.get("message", "") or ""
    return ""

def get_seat_layout(trip_id: str, trip_route_id: str) -> Tuple[List[str], List[str], int, int, bool, dict]:
    headers = auth_headers()
    params = {"trip_id": trip_id, "trip_route_id": trip_route_id}
    # The web endpoint now demands a Turnstile cft_response (422 without it).
    # The app endpoint historically did not, so fall back to it on 422.
    urls = [f"{API_BASE_URL}/bookings/seat-layout",
            "https://railspaapi.shohoz.com/v1.0/app/bookings/seat-layout"]
    last_422_message = ""
    for url in urls:
        max_retries = 3
        retry_count = 0
        while retry_count < max_retries:
            try:
                response = requests.get(url, headers=headers, params=params, timeout=30)
            except requests.RequestException:
                return [], [], 0, 0, False, {}
            if response.status_code == 429:
                retry_count += 1
                if retry_count == max_retries:
                    raise Exception("Bangladesh Railway API rate limit (429). Please wait a few minutes and try again.")
                time.sleep(3 * retry_count)
                continue
            if response.status_code >= 500:
                retry_count += 1
                if retry_count == max_retries:
                    raise Exception("We\u2019re unable to connect to the Bangladesh Railway website right now. Please try again in a few minutes.")
                continue
            if response.status_code == 401:
                raise Exception("Token expired or unauthorized")
            if response.status_code == 422:
                last_422_message = _error_message(response) or last_422_message
                break  # try next endpoint
            if response.status_code != 200:
                last_422_message = _error_message(response) or f"Railway API error ({response.status_code})"
                break
            return _parse_seat_layout(response.json())
    return [], [], 0, 0, True, {"is_422": True, "message": last_422_message}

def fetch_train_details(config: Dict) -> List[Dict]:
    url = f"{API_BASE_URL}/bookings/search-trips-v2"
    headers = auth_headers()
    max_retries = 4
    retry_count = 0

    while retry_count < max_retries:
        try:
            response = requests.get(url, params=config, headers=headers, timeout=30)
            if response.status_code == 429:
                retry_count += 1
                if retry_count == max_retries:
                    raise Exception("Bangladesh Railway API rate limit (429). Please wait a few minutes and try again.")
                time.sleep(3 * retry_count)
                continue
            if response.status_code >= 500:
                retry_count += 1
                if retry_count == max_retries:
                    raise Exception("We’re unable to connect to the Bangladesh Railway website right now. Please try again in a few minutes.")
                continue
            if response.status_code == 401:
                raise Exception("Token expired or unauthorized")
            response.raise_for_status()
            train_data = response.json().get("data", {}).get("trains", [])
            return train_data
        except requests.RequestException as e:
            status_code = e.response.status_code if e.response is not None else None
            if status_code == 401:
                raise Exception("Token expired or unauthorized")
            raise Exception(f"Bangladesh Railway API error ({status_code or 'network'}). Please try again in a few minutes.")

def main(config: Dict) -> Dict:
    """One search-trips call only. Seat layouts are fetched lazily, one
    train/class at a time, when the user asks - fetching every class of
    every train up front bursts dozens of API calls and trips Railway's
    429 rate limit."""
    cache_key = (config.get('from_city'), config.get('to_city'), config.get('date_of_journey'))
    cached = SEARCH_CACHE.get(cache_key)
    if cached and time.time() - cached[0] < SEARCH_CACHE_TTL:
        return copy.deepcopy(cached[1])

    train_data = fetch_train_details(config)
    if not train_data:
        return {"error": "No trains found for the given criteria."}

    result = {}
    for train in train_data:
        seat_data = []
        for seat_type in train.get("seat_types", []):
            seat_data.append({
                "type": seat_type.get("type"),
                "trip_id": seat_type.get("trip_id"),
                "trip_route_id": seat_type.get("trip_route_id"),
                "fare": seat_type.get("fare") or seat_type.get("total_fare"),
                "available_count": None,
                "booking_process_count": None,
                "available_seats": [],
                "booking_process_seats": [],
                "is_422": False,
            })
        result[train['trip_number']] = {
            "departure_time": train['departure_date_time'],
            "arrival_time": train['arrival_date_time'],
            "seat_data": seat_data
        }

    SEARCH_CACHE[cache_key] = (time.time(), copy.deepcopy(result))
    return result
