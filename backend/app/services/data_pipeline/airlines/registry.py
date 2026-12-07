"""Mã hãng → adapter website. Pipeline chỉ lấy adapter qua get_adapter (hãng chưa có adapter → báo lỗi rõ ràng)."""
from app.services.data_pipeline.airlines.base import AirlineAdapter
from app.services.data_pipeline.airlines.vj import Vietjet
from app.services.data_pipeline.airlines.vn import VietnamAirlines

ADAPTERS: dict[str, AirlineAdapter] = {adapter.code: adapter for adapter in (VietnamAirlines(), Vietjet())}
SUPPORTED = tuple(ADAPTERS)


class UnsupportedAirline(ValueError):
    """Hãng chưa có adapter trong pipeline."""
    pass


def get_adapter(code: str) -> AirlineAdapter:
    """Adapter của hãng theo mã; chưa hỗ trợ → UnsupportedAirline."""
    adapter = ADAPTERS.get((code or "").upper())
    if adapter is None:
        raise UnsupportedAirline(f"Pipeline chưa hỗ trợ hãng '{code}' (chỉ có adapter cho {', '.join(SUPPORTED)})")
    return adapter


def adapter_for_url(url: str) -> AirlineAdapter | None:
    """Adapter của website chứa URL (theo host, kể cả host cũ / alias) — None nếu không thuộc hãng nào."""
    host = url.split("/")[2].lower() if url.count("/") >= 2 else ""
    for adapter in ADAPTERS.values():
        if adapter.canonical_host(host) == adapter.host:
            return adapter
    return None
