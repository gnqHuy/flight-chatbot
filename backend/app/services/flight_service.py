"""Gọi Duffel API tìm chuyến bay và lọc theo các hãng được hỗ trợ."""
import logging
import httpx
from typing import Optional, List, Dict, Any

from app.core.config import DUFFEL_ACCESS_TOKEN
from app.core.constants import MAX_FLIGHTS_RETURNED, SUPPORTED_AIRLINES_SET
from app.utils.flight_parser import format_duffel_flight_display
from app.utils.validators import is_round_trip_offer

logger = logging.getLogger(__name__)

DUFFEL_URL = "https://api.duffel.com/air/offer_requests?return_offers=true"
DUFFEL_HEADERS = {
    "Accept": "application/json",
    "Content-Type": "application/json",
    "Duffel-Version": "v2",
}

class FlightService:
    """Tìm chuyến bay qua Duffel."""
    def _build_payload(
        self, origin: str, destination: str, departure_date: str, 
        return_date: Optional[str], round_trip: bool, 
        adults: int, children: int, infants: int, travel_class: Optional[str]
    ) -> dict:
        """Hàm nội bộ để build JSON Payload đẩy lên Duffel API"""
        slices = [{
            "origin": origin,
            "destination": destination,
            "departure_date": departure_date
        }]

        if round_trip and return_date:
            slices.append({
                "origin": destination,
                "destination": origin,
                "departure_date": return_date
            })

        passengers = []
        for _ in range(max(1, adults)):
            passengers.append({"type": "adult"})
        for _ in range(children):
            passengers.append({"type": "child"})
        for _ in range(infants):
            passengers.append({"type": "infant_without_seat"})

        payload: dict = {"slices": slices, "passengers": passengers}

        if travel_class:
            tc_value = travel_class.value if hasattr(travel_class, 'value') else str(travel_class).upper()
            cabin_map = {
                "ECONOMY": "economy", 
                "PREMIUM_ECONOMY": "premium_economy",
                "BUSINESS": "business", 
                "FIRST": "first"
            }
            duffel_cabin = cabin_map.get(tc_value)
            if duffel_cabin:
                payload["cabin_class"] = duffel_cabin

        return {"data": payload}

    async def search_flights(
        self, 
        origin: str, 
        destination: str, 
        departure_date: str, 
        return_date: Optional[str] = None,
        adults: int = 1,
        children: int = 0,
        infants: int = 0,
        round_trip: bool = False,
        travel_class: Optional[str] = None,
        included_airlines: Optional[set] = None,
        max_offers: int = MAX_FLIGHTS_RETURNED,
        lang: str = "vi"
    ) -> List[Dict[str, Any]]:
        """
        Gọi API Duffel bất đồng bộ (Async) để lấy danh sách vé.
        Tích hợp logic lọc hãng bay và kiểm tra vé khứ hồi khắt khe.
        """
        payload = self._build_payload(
            origin, destination, departure_date, return_date, 
            round_trip, adults, children, infants, travel_class=travel_class
        )

        logger.info(f"[FlightService] Đang gọi Duffel: {origin}→{destination} {departure_date}")
        
        headers = {**DUFFEL_HEADERS, "Authorization": f"Bearer {DUFFEL_ACCESS_TOKEN}"}
        
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.post(DUFFEL_URL, json=payload, headers=headers)
                resp.raise_for_status()
                
            response_data = resp.json()
            raw_offers = response_data.get("data", {}).get("offers", [])

            if not raw_offers:
                logger.warning("[FlightService] Duffel không trả về offer nào.")
                return []

            valid_airlines = included_airlines or SUPPORTED_AIRLINES_SET
            filtered_offers = [
                offer for offer in raw_offers
                if offer.get("owner", {}).get("iata_code", "").upper() in valid_airlines
            ]

            filtered_offers = filtered_offers[:max_offers]

            parsed_flights = []
            for raw_flight in filtered_offers:
                clean_flight = format_duffel_flight_display(raw_flight, lang=lang)
                if clean_flight:
                    parsed_flights.append(clean_flight)

            if round_trip and return_date:
                valid_round_trip_flights = [
                    f for f in parsed_flights
                    if is_round_trip_offer(f, origin, destination, return_date)
                ]
                
                if not valid_round_trip_flights:
                    logger.error(f"[FlightService] Tìm được {len(parsed_flights)} vé nhưng không có vé KHỨ HỒI nào hợp lệ đúng ngày {return_date}.")
                
                parsed_flights = valid_round_trip_flights

            logger.info(f"[FlightService] Trả về {len(parsed_flights)} vé hợp lệ.")
            return parsed_flights

        except httpx.HTTPStatusError as e:
            error_detail = str(e)
            try:
                error_body = e.response.json()
                if "errors" in error_body and len(error_body["errors"]) > 0:
                    error_detail = error_body["errors"][0].get("message", error_detail)
            except Exception:
                pass
            logger.error(f"[DUFFEL ERROR]: {error_detail}")
            raise Exception(f"Lỗi kết nối đối tác hàng không: {error_detail}")

        except Exception as e:
            logger.error(f"[SYSTEM ERROR]: Lỗi không xác định khi tìm vé: {e}")
            raise Exception(f"Hệ thống gặp sự cố khi tìm vé: {str(e)}")

flight_service = FlightService()