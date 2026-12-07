"""
Danh sách sân bay cho picker điểm đi / đến (REQUIRE_LOCATION) và kiểm tra mã IATA khách chọn (ui-submit).
Đọc: app/resources/airports.json (dữ liệu tĩnh — sửa file đó để thêm sân bay / chặng phổ biến).
"""
import json
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from app.schemas.ui_actions import LocationSuggestion

DATA_PATH = Path(__file__).resolve().parents[1] / "resources" / "airports.json"


@dataclass(frozen=True)
class Airport:
    """Một sân bay trong danh sách gợi ý."""
    iata: str
    city: str
    airport: str
    region: str               # domestic | international
    aliases: tuple[str, ...]


def fold(text: str) -> str:
    """Bỏ dấu + chữ thường: "Hà Nội" → "ha noi", "Đà Lạt" → "da lat" (đ không tách dấu được → thay tay)."""
    text = unicodedata.normalize("NFD", (text or "").replace("đ", "d").replace("Đ", "D"))
    return "".join(char for char in text if unicodedata.category(char) != "Mn").lower().strip()


@lru_cache(maxsize=1)
def _data() -> dict:
    """Nội dung file airports.json."""
    with open(DATA_PATH, encoding="utf-8") as file:
        return json.load(file)


@lru_cache(maxsize=1)
def all_airports() -> dict[str, Airport]:
    """Mọi sân bay theo mã IATA."""
    return {row["iata"]: Airport(iata=row["iata"], city=row["city"], airport=row["airport"], region=row["region"],
                                 aliases=tuple(row.get("aliases") or [])) for row in _data()["airports"]}


def is_known(iata: str | None) -> bool:
    """Mã IATA có trong danh sách sân bay không."""
    return bool(iata) and iata.upper() in all_airports()


def label(iata: str) -> str:
    """"HAN" → "Hà Nội (HAN)" — câu chữ ghi vào tin nhắn khi khách chọn trên picker."""
    airport = all_airports().get(iata.upper())
    return f"{airport.city} ({airport.iata})" if airport else iata.upper()


def suggestions(target_field: str, origin: str | None = None, destination: str | None = None) -> list[LocationSuggestion]:
    """MỌI sân bay (để ô tìm kiếm lọc), xếp: điểm phổ biến trước (đã có điểm đi → điểm đến phổ biến từ đó),
    rồi nội địa, rồi quốc tế. Bỏ chính điểm đầu bên kia (không bay HAN → HAN)."""
    other = (origin if target_field == "destination" else destination) or ""
    popular = _popular(target_field, origin)
    airports = [airport for airport in all_airports().values() if airport.iata != other.upper()]
    rank = {iata: index for index, iata in enumerate(popular)}
    airports.sort(key=lambda airport: (rank.get(airport.iata, len(rank)), airport.region != "domestic"))
    return [_suggestion(airport) for airport in airports]


def _popular(target_field: str, origin: str | None) -> list[str]:
    """Mã các sân bay phổ biến để gợi ý, theo điểm đi nếu có."""
    if target_field == "destination" and origin:
        return _data()["popular_from"].get(origin.upper()) or _data()["popular_default"]
    return _data()["popular_default"]


def _suggestion(airport: Airport) -> LocationSuggestion:
    """Sân bay dạng gợi ý cho form, kèm các từ khoá tìm không dấu."""
    search_terms = dict.fromkeys([fold(airport.city), fold(airport.airport), *airport.aliases])
    return LocationSuggestion(iata=airport.iata, city=airport.city, airport=airport.airport,
                              aliases=[term for term in search_terms if term])
