from enum import Enum

class ChatRole(str, Enum):
    USER = "user"
    ASSISTANT = "assistant"
    SYSTEM = "system"

class ComponentType(str, Enum):
    NONE = "none"
    ERROR = "error"
    FLIGHT_LIST = "flight_list"
    REQUIRE_FLIGHT_SELECTION = "require_flight_selection"
    APPLY_FILTERS = "apply_filters"

class ChatIntent(str, Enum):
    SEARCH_FLIGHT = "search_flight"
    ANALYZE_FLIGHTS = "analyze_flights"
    FILTER_SORT_FLIGHTS = "filter_sort_flights"
    POLICY_QUESTION = "policy_question"
    PROMO_SEARCH = "promo_search"
    OUT_OF_SCOPE = "out_of_scope"

class TravelClass(str, Enum):
    ECONOMY = "ECONOMY"
    BUSINESS = "BUSINESS"
    FIRST = "FIRST"
    PREMIUM_ECONOMY = "PREMIUM_ECONOMY"

class SortPreference(str, Enum):
    PRICE_ASC = "price_asc"
    PRICE_DESC = "price_desc"
    DEPARTURE_TIME = "departure_time"
    ARRIVAL_TIME = "arrival_time"

class AnalysisCriteria(str, Enum):
    PRICE = "PRICE"              
    DURATION = "DURATION"        
    SERVICE = "SERVICE"          
    AIRCRAFT = "AIRCRAFT"
    BAGGAGE = "BAGGAGE"
    TIME = "TIME"                
    FLEXIBILITY = "FLEXIBILITY"  
    AIRLINE_REPUTATION = "AIRLINE" 

class UrlType(str, Enum):
    POLICY_PAGE = "policy_page"
    PROMO_LIST_PAGE = "promo_list_page"
    PROMO_PAGE = "promo_page"

class StagingStatus(str, Enum):
    PENDING = "PENDING"
    CRAWLED = "CRAWLED"
    LLM_FORMATTED = "LLM_FORMATTED"
    COMPLETED = "COMPLETED"
    ERROR = "ERROR"
class UrlType(str, Enum):
    SITEMAP_PAGE    = "sitemap_page"
    POLICY_PAGE     = "policy_page"
    PROMO_LIST_PAGE = "promo_list_page" 
    PROMO_PAGE      = "promo_page"


class PolicyCategory(str, Enum):
    BAGGAGE          = "baggage"
    CHECK_IN         = "check_in"
    FARE_CONDITIONS  = "fare_conditions"
    SPECIAL_SERVICES = "special_services"
    EXPERIENCE       = "experience"
    AIRPORT          = "airport"
    LEGAL            = "legal"
    SUPPORT          = "support"
    ADDITIONAL       = "additional"
    PROMOTION        = "promotion"
    TRAVEL_ADVICE    = "travel_advice"
    BOOKING_GUIDE    = "booking_guide"
    GENERAL          = "general"

class StagingStatus(str, Enum):
    PENDING       = "PENDING"
    CRAWLED       = "CRAWLED"
    LLM_FORMATTED = "LLM_FORMATTED"
    COMPLETED     = "COMPLETED"
    ERROR         = "ERROR"