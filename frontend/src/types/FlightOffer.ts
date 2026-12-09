// Nơi đi/Nơi đến
export interface FlightEndpoint {
  iata: string;
  city?: string; // Có thể optional vì bên trong segmentDetails không map city
  at: string;
  terminal: string;
}

// Chi tiết từng chặng bay (segment)
export interface SegmentDetail {
  carrierCode: string;
  operatingCarrier: string;
  isCodeshare: boolean;
  flightNumber: string;
  aircraft: string;
  duration: string;
  layoverTime?: string;
  cabin: string;
  bookingClass: string;
  fareBasis: string;
  departure: FlightEndpoint;
  arrival: FlightEndpoint;
}

// Thông tin 1 chiều bay (có thể gồm nhiều chặng/segments)
export interface Itinerary {
  duration: string;
  stops: number;
  flightNumber: string;
  departure: FlightEndpoint;
  arrival: FlightEndpoint;
  segmentDetails: SegmentDetail[];
}

// Điều kiện đổi / hoàn trước giờ bay (backend flight_parser.ticket_condition)
export interface TicketCondition {
  allowed: boolean;
  /** VND; null = được nhưng hãng không báo phí */
  penalty: number | null;
}

// Ghế (cabin.amenities.seat Duffel)
export interface SeatInfo {
  /** khoảng cách ghế, inch */
  pitch: number | null;
  legroom: 'less' | 'standard' | 'more' | null;
  type: string | null;
}

// Cấu trúc tổng thể của 1 vé
export interface FlightOffer {
  id: string;
  /** VND (backend flight_parser đã đổi từ USD), TỔNG cho mọi hành khách */
  price: number;
  basePrice: number;
  taxAndFees: number;
  /** "VND" (vé cũ trong giỏ hàng có thể còn "USD") */
  currency: string;
  /** total_amount / total_currency gốc của Duffel (tổng mọi khách, trước khi đổi sang VND) */
  originalPrice?: number;
  originalCurrency?: string;
  /** số khách trong offer Duffel */
  passengers?: number;
  cabin: string;
  fareOption: string;
  bookableSeats: number | string;
  lastTicketingDate: string;
  validatingAirline: string;
  checkedBaggage: string;
  cabinBaggage: string;
  /** offer.conditions Duffel (phí VND); null = hãng không trả dữ liệu — KHÔNG hiểu là "không được" */
  changeCondition?: TicketCondition | null;
  refundCondition?: TicketCondition | null;
  /** tiện nghi khoang của chặng đầu chiều đi; null = hãng không trả */
  seat?: SeatInfo | null;
  power?: boolean | null;
  wifi?: boolean | null;
  wifiCost?: 'free' | 'paid' | null;
  advanceSeatSelection?: boolean | null;
  /** total_emissions_kg Duffel — TỔNG mọi khách */
  emissionsKg?: number | null;
  airlines: string[];
  itineraries: Itinerary[];
}
