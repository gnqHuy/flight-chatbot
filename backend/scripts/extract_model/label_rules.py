"""
scripts/extract_model/label_rules.py — luật nhãn kiểm được bằng code, dùng cho golden_test_v2 và 7_final.

Bản CHÉP của 07_build_augmented_dataset.rule_violations (07_build_augmented_dataset giữ nguyên vì 6_final đang dùng), sửa phần đếm trẻ (duyệt 01/12/2026,
golden_v2_review_decisions.md mục A1) — 07_build_augmented_dataset báo nhầm 6 ô golden_v2 có nhãn đúng:
  - "trẻ nhỏ", "1 trẻ nữa", "một bé nữa" → trẻ chưa rõ tuổi (KID thiếu "trẻ" / "trẻ nhỏ");
  - "hai trẻ 4 và 9 tuổi" → 2 trẻ (trước chỉ đếm số đứng ngay trước "tuổi");
  - "sơ sinh 8 tháng tuổi" → 1 em bé (trước đếm "sơ sinh" và "8 tháng tuổi" thành 2).
Hằng số (khung giờ, cụm "bỏ hết bộ lọc", danh sách reset) lấy từ 07_build_augmented_dataset — chỉ đọc. Không gọi API, không ghi file.
"""
import importlib
import re

from app.schemas.chat_state import ExtractionOutput
from scripts import vietnamese_accents
AIRLINE_FIELDS = importlib.import_module("scripts.extract_model.07_build_augmented_dataset").AIRLINE_FIELDS
FRAMES = importlib.import_module("scripts.extract_model.07_build_augmented_dataset").FRAMES
RESET_ALL = importlib.import_module("scripts.extract_model.07_build_augmented_dataset").RESET_ALL
RESET_OK = importlib.import_module("scripts.extract_model.07_build_augmented_dataset").RESET_OK
RESET_PHRASE = importlib.import_module("scripts.extract_model.07_build_augmented_dataset").RESET_PHRASE
filters_of = importlib.import_module("scripts.extract_model.07_build_augmented_dataset").filters_of
tasks_of = importlib.import_module("scripts.extract_model.07_build_augmented_dataset").tasks_of

# từ chỉ trẻ; "trẻ" đứng riêng không được ăn vào "trẻ em" / "trẻ nhỏ" (tránh "1 trẻ em 5 tuổi" thành chưa rõ tuổi)
KID = r"(bé|cháu|con nít|đứa nhỏ|trẻ em|trẻ nhỏ|em bé|nhóc|trẻ(?! em| nhỏ))"
# chữ chen giữa từ chỉ trẻ và tuổi ("bé tròn 1 tuổi", "bé vừa 2 tuổi") — tuổi vẫn rõ (14_write_free_form_samples 01/12/2026: 13 câu
# train B / val bị báo nhầm "trẻ không rõ tuổi")
AGE_QUALIFIER = r"(?:tròn|vừa|mới|được|khoảng|tầm)\s+"
# dãy tuổi "4 và 9 tuổi", "4, 10 tuổi", "5 vs 7 tuổi" → mọi số trong dãy là tuổi
AGE_LIST = re.compile(r"\b(\d{1,2}(?:\s*(?:,|và|với|vs|&)\s*\d{1,2})*)\s*tuổi")
# 1 em bé < 2 tuổi = 1 lần khớp (alternation trái trước: "sơ sinh 8 tháng tuổi" khớp 1 lần, không đếm 2);
# "bé bế trên tay" = em bé; tuổi tính tháng chỉ là em bé khi < 24 tháng ("bé 24 tháng tuổi" = 2 tuổi = trẻ em)
INFANT = re.compile(r"sơ sinh(?:\s+\d{1,2}\s*tháng(?:\s*tuổi)?)?|bế (?:trên )?tay|" + KID +
                    rf"(?: nhỏ)? (?:{AGE_QUALIFIER})?(?P<kid_months>\d{{1,2}}) tháng|\b(?P<months>\d{{1,2}}) tháng tuổi")
INFANT_MAX_MONTHS = 24          # < 24 tháng = dưới 2 tuổi
UNKNOWN_AGE = re.compile(rf"\b(1|một|các) {KID}( nữa)?(?! *(?:{AGE_QUALIFIER})?\d)(?! *(?:sơ sinh|bế))|chưa (rõ|biết) tuổi")


def rule_violations(record: dict) -> list[str]:
    """Luật của prompt kiểm được bằng code trên 1 mẫu (đọc query_context có dấu, entity, current_filters)."""
    problems = []
    try:
        ExtractionOutput.model_validate({"tasks": tasks_of(record)})
    except ValueError as error:
        return [f"sai schema: {str(error).splitlines()[0]}"]
    filters = filters_of(record)
    for task in tasks_of(record):
        entities, text = task.get("entities") or {}, vietnamese_accents.nfc(task["query_context"]).lower()
        reset = entities.get("reset_params") or []
        problems += _empty_values(entities) + [f"reset lạ {name}" for name in reset if name not in RESET_OK]
        if RESET_PHRASE.search(text) and sorted(reset) != sorted(RESET_ALL):
            problems.append(f"bỏ hết bộ lọc → reset {sorted(reset)}")
        if RESET_PHRASE.search(text) and set(entities) - {"reset_params"}:
            problems.append("bỏ hết bộ lọc mà còn trường khác")
        problems += _airline_change(task, entities, filters) + _hours(text, entities) + _passengers(task, text, entities)
        if task["intent"] == "search_flight" and day_only(text) and (entities.get("departure_date") or entities.get("return_date")):
            problems.append("ngày thiếu tháng mà vẫn ghi ngày")
    return problems


def _empty_values(entities: dict) -> list[str]:
    return [f"{key} rỗng/false" for key, value in entities.items() if value in (None, False, "", [])]


def _airline_change(task: dict, entities: dict, filters: dict) -> list[str]:
    """Thay hãng đang chọn (filter_sort): reset hãng phải ĐÚNG các trường đang chứa hãng cũ — không thiếu, không thêm."""
    old = {field for field in AIRLINE_FIELDS if filters.get(field)}
    new = {field for field in AIRLINE_FIELDS if entities.get(field)}
    if task["intent"] != "filter_sort_flights" or not (old and new):
        return []
    reset = {name for name in entities.get("reset_params") or [] if name in AIRLINE_FIELDS}
    if reset != old:
        return [f"thay hãng: reset hãng {sorted(reset)} ≠ trường hãng cũ {sorted(old)}"]
    return []


def _hours(text: str, entities: dict) -> list[str]:
    found = [name for name in FRAMES if name in text]
    if len(found) == 1 and not re.search(r"\d+\s*(h|giờ)", text):
        if (entities.get("start_hour"), entities.get("end_hour")) != FRAMES[found[0]] and \
                ("start_hour" in entities or "end_hour" in entities):
            return [f"khung {found[0]} → giờ {entities.get('start_hour')}-{entities.get('end_hour')}"]
    match = re.search(r"sau (\d{1,2})h (tối|chiều)", text)
    if match and entities.get("start_hour") != int(match.group(1)) + 12:
        return ["sau Nh tối/chiều → start_hour sai"]
    match = re.search(r"trước (\d{1,2})h sáng", text)
    if match and entities.get("end_hour") != int(match.group(1)):
        return ["trước Nh sáng → end_hour sai"]
    return []


def _passengers(task: dict, text: str, entities: dict) -> list[str]:
    """Trẻ < 2 tuổi → infants; 2–11 → children; trẻ không rõ tuổi → need_age_confirmation, không đếm."""
    if task["intent"] != "search_flight":
        return []
    problems = []
    ages = _ages(text)
    infants = _infant_count(text) + sum(1 for age in ages if age < 2)
    children = sum(1 for age in ages if 2 <= age <= 11)
    unknown = UNKNOWN_AGE.search(text) or \
        re.search(r"\bcon nít\b|đứa nhỏ nữa|\b(\d|hai|ba|các) (con|đứa nhỏ)\b(?! *\d)", text)
    if infants and entities.get("infants", 0) < infants:
        problems.append(f"trẻ < 2 tuổi: {infants}, infants {entities.get('infants')}")
    if children and entities.get("children", 0) != children and not re.search(r"\d+ (bé|cháu|con) \d", text):
        problems.append(f"trẻ 2–11 tuổi: {children}, children {entities.get('children')}")
    if unknown and not entities.get("need_age_confirmation"):
        problems.append("trẻ không rõ tuổi thiếu need_age_confirmation")
    if entities.get("need_age_confirmation") and not unknown and not re.search(KID + r"(?! *\d)", text):
        problems.append("need_age_confirmation mà không có trẻ chưa rõ tuổi")
    return problems


def _infant_count(text: str) -> int:
    count = 0
    for match in INFANT.finditer(text):
        months = match.group("kid_months") or match.group("months")
        if months is None or int(months) < INFANT_MAX_MONTHS:
            count += 1
    return count


def _ages(text: str) -> list[int]:
    """Mọi tuổi tính bằng năm trong câu ("4 và 9 tuổi" → [4, 9]); "N tháng tuổi" không phải (khớp INFANT)."""
    ages = []
    for match in AGE_LIST.finditer(text):
        if re.search(r"tháng\s*$", text[:match.start(1)]):
            continue
        ages += [int(number) for number in re.findall(r"\d{1,2}", match.group(1))]
    return ages


def day_only(text: str) -> bool:
    """"ngày N" không kèm tháng / dạng +N."""
    plain = vietnamese_accents.fold(text)
    return bool(re.search(r"\bngay \d{1,2}\b", plain)) and not re.search(
        r"\d{1,2}\s*/\s*\d{1,2}|th\w*ng \d|ngay \d+ th|\d+ ngay nua", plain)
