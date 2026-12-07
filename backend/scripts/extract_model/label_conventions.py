"""
scripts/extract_model/label_conventions.py — quy ước nhãn chốt khi duyệt train B / val tự do (01/12/2026), kiểm + sửa bằng code
trên dòng định dạng golden (user_message, current_filters, expected_output). Dùng cho 15_apply_free_form_review (train B, val tự do) và
bước 5 (train A, val kịch bản). Không gọi API, không ghi file.

  a  "xem vé hạng / đổi sang hạng …" → search_flight {travel_class} (không phải filter_sort)           sửa
  b  policy_question bắt buộc có topic_keyword                                                          chỉ báo
  c  "thêm N người lớn" → adults = (adults đang có, chưa có = 1) + N                                     sửa
  d  "ở chơi N ngày / vài hôm rồi về" → round_trip + reset return_date, không tính return_date           sửa
  e  hai câu hỏi chính sách khác chủ đề trong 1 task → 2 task                                            chỉ báo
  f  bỏ "AIRLINE" khi khách không hỏi riêng về hãng; "nên chọn chuyến nào tốt nhất" không tiêu chí → {}  sửa
  g  "VN hay VJ thì … hơn" gán policy → analyze_flights compare_airlines + criteria                     sửa
  h  số khách nói ở vế search_flight khác của cùng câu → gộp vào search_flight đầu                     sửa
  i  topic "vé không đồng" → "vé 0 đồng"                                                                sửa
  j  query_context giữ lời gọi / lời dẫn của khách; chỉ bỏ lời chào đầu câu + từ nối thuần giữa hai vế   sửa
  k  "tìm vé + dịch vụ không hỗ trợ" gộp thành 1 out_of_scope → tách search_flight {} + out_of_scope     chỉ báo
"""
import copy
import re
from dataclasses import dataclass, field

from scripts import vietnamese_accents

PASSENGER_FIELDS = {"adults", "children", "infants", "need_age_confirmation"}
NUMBER_WORDS = {"mot": 1, "hai": 2, "ba": 3, "bon": 4, "nam": 5}
ADD_ADULTS = re.compile(r"\bthem (\d+|mot|hai|ba|bon|nam) (?:ve )?(?:nguoi lon|ng lon|nguoi|khach)\b")
# thời gian Ở LẠI (ngày về tương đối). Có \b: "vào 5 ngày nữa" → "vao 5 ngay" từng khớp "o \d+ ngay" (7 câu 7_final gán
# nhầm khứ hồi, sửa 01/12/2026); "vài hôm nữa" (G246 "ra bắc chơi vài hôm nữa") = ngày ĐI, không phải ở lại
STAY_DAYS = re.compile(r"\bo choi \d+|\bo lai \d+|\bchoi \d+ ngay|\bo \d+ ngay\b(?! nua)|\d+ ngay (?:roi|xong|thi) ve|"
                       r"\b(?:o|choi) (?:choi )?(?:vai|may) hom\b(?! nua)|\b(?:vai|may) hom (?:roi|xong|thi) ve|"
                       r"\bsau do (?:vai|may) hom|\bsau do \d+ ngay")
EXPLICIT_RETURN = re.compile(r"ve (?:ngay )?\d{1,2}\s*/\s*\d{1,2}|ve (?:ngay )?\d{1,2} thang")
CLASS_PHRASE = re.compile(r"\bhang (?:thuong gia|pho thong|nhat|business|eco)|\bhang ghe\b|\bhang ve\b")
BEST_ASK = re.compile(r"nen chon|tot nhat|dang mua|nen mua|chon chuyen nao")
CRITERION_WORDS = re.compile(r"\bgia\b|\bre\b|\bdat\b|nhanh|thoi gian|\bgio\b|som|muon|dich vu|hanh ly|may bay|doi ve|"
                             r"hoan|linh hoat|suat an|\bghe\b|thoai mai|dung gio|uy tin|tre chuyen")
AIRLINE_WORDS = {"VN": r"vietnam airlines|\bvna\b|\bvn\b|hang quoc gia", "VJ": r"vietjet|\bvj\b"}
COMPARE_HINT = re.compile(r"\bhon\b")
CRITERIA_BY_WORD = (("FLEXIBILITY", r"doi ve|hoan ve|doi ngay|linh hoat"), ("BAGGAGE", r"hanh ly|ky gui|xach tay"),
                    ("SERVICE", r"dich vu|phuc vu|suat an"), ("PRICE", r"\bgia\b|\bre\b|\bdat\b"),
                    ("TIME", r"\bgio bay\b|dung gio|tre chuyen"), ("AIRCRAFT", r"may bay"))
GREETING = re.compile(r"^\s*(?:xin\s+)?(?:chào|chao|hello|helo|hi|alo|a lô|hey)"
                      r"(?:\s+(?:bạn|ban|shop|ad|admin|add|em|anh|chị|chi|b|e|bot|ạ|nhé|nha))*\s*[,.!?]*\s*",
                      re.IGNORECASE)
CONNECTOR = re.compile(r"^(?:và|va|với|voi|vs cả|vs ca|vs|à|còn|con|rồi|roi)\b\s*", re.IGNORECASE)
TAIL_WORDS = {"nha", "nhé", "nhe", "ạ", "a", "vậy", "v", "b", "bạn", "ban", "đi", "di", "nhỉ", "nhi", "ha", "hả", "nhá",
              "ơi", "oi", "nhen", "luôn", "luon", "với", "voi", "đó", "do", "nè", "ne", "hen", "hử", "hu", "k", "ko", "không"}
END_PUNCTUATION = re.compile(r"[\s.?!…,;:]+$")
LEAD_PUNCTUATION = re.compile(r"^[\s.?!…,;:\-–]+")
OOS_SERVICE = re.compile(r"visa ho|lam visa|doi tien|thue xe|taxi|khach san|\bks\b|ksan")
SEARCH_WORDS = re.compile(r"\b(?:tim|dat|mua|book|kiem|san) ve\b")


@dataclass
class Result:
    tasks: list
    applied: list[str] = field(default_factory=list)        # mã quy ước đã sửa
    flagged: list[str] = field(default_factory=list)        # "mã: chi tiết" — chỉ báo, không sửa


def apply_all(row: dict) -> Result:
    """Áp a–k theo thứ tự (j trước h: vế số khách còn span riêng khi chia lại ranh giới)."""
    result = Result(copy.deepcopy(row["expected_output"]["tasks"]))
    filters, message = row.get("current_filters") or {}, row["user_message"]
    for step in (rule_a, rule_c, rule_d, rule_f, rule_g, rule_i):
        for task in result.tasks:
            code = step(task, filters)
            if code and code not in result.applied:
                result.applied.append(code)
    if rule_j(result.tasks, message):
        result.applied.append("j")
    if rule_h(result.tasks):
        result.applied.append("h")
    result.flagged += flags(result.tasks)
    return result


def folded(task: dict) -> str:
    return vietnamese_accents.fold(task.get("query_context", ""))


def entities_of(task: dict) -> dict:
    return task.setdefault("entities", {})


def drop_empty_entities(task: dict) -> None:
    if not task.get("entities"):
        task.pop("entities", None)


# ── sửa từng task ────────────────────────────────────────────────────────────────────────────────────────────

def rule_a(task: dict, _filters: dict) -> str | None:
    if task["intent"] == "filter_sort_flights" and (task.get("entities") or {}).get("travel_class"):
        task["intent"] = "search_flight"
        return "a"
    return None


def rule_c(task: dict, filters: dict) -> str | None:
    match = ADD_ADULTS.search(folded(task))
    if task["intent"] != "search_flight" or not match:
        return None
    added = int(match.group(1)) if match.group(1).isdigit() else NUMBER_WORDS[match.group(1)]
    adults = filters.get("adults", 1) + added
    if entities_of(task).get("adults") == adults:
        return None
    task["entities"]["adults"] = adults
    return "c"


def rule_d(task: dict, _filters: dict) -> str | None:
    text = folded(task)
    if task["intent"] != "search_flight" or not STAY_DAYS.search(text) or EXPLICIT_RETURN.search(text):
        return None
    entities = entities_of(task)
    before = copy.deepcopy(entities)
    entities.pop("return_date", None)
    entities["round_trip"] = True
    reset = entities.setdefault("reset_params", [])
    if "return_date" not in reset:
        reset.append("return_date")
    return "d" if entities != before else None


def rule_f(task: dict, _filters: dict) -> str | None:
    if task["intent"] != "analyze_flights":
        return None
    entities = task.get("entities") or {}
    criteria = entities.get("analysis_criteria") or []
    text = folded(task)
    new = list(criteria)
    if "AIRLINE" in new and (len(new) > 1 or not re.search(r"\bhang\b", text)):
        new.remove("AIRLINE")
    if BEST_ASK.search(text) and not CRITERION_WORDS.search(text) and not entities.get("compare_airlines"):
        new = []
    if new == criteria:
        return None
    if new:
        entities["analysis_criteria"] = new
    else:
        entities.pop("analysis_criteria", None)
    drop_empty_entities(task)
    return "f"


def rule_g(task: dict, _filters: dict) -> str | None:
    text = folded(task)
    mentioned = [code for code, pattern in AIRLINE_WORDS.items() if re.search(pattern, text)]
    if task["intent"] != "policy_question" or len(mentioned) < 2 or not COMPARE_HINT.search(text) or \
            not re.search(r"\bhay\b|\bvoi\b|\bvs\b|\bhoac\b", text):
        return None
    order = sorted(mentioned, key=lambda code: re.search(AIRLINE_WORDS[code], text).start())
    criteria = [name for name, pattern in CRITERIA_BY_WORD if re.search(pattern, text)]
    task["intent"] = "analyze_flights"
    task["entities"] = {"compare_airlines": order, **({"analysis_criteria": criteria} if criteria else {})}
    return "g"


def rule_i(task: dict, _filters: dict) -> str | None:
    topic = (task.get("entities") or {}).get("topic_keyword", "")
    if "vé không đồng" in topic:
        task["entities"]["topic_keyword"] = topic.replace("vé không đồng", "vé 0 đồng")
        return "i"
    return None


# ── sửa cả câu ───────────────────────────────────────────────────────────────────────────────────────────────

def rule_h(tasks: list[dict]) -> bool:
    """search_flight chỉ có trường số khách, đứng sau 1 search_flight khác → gộp số khách vào task đầu, bỏ task này."""
    first = next((task for task in tasks if task["intent"] == "search_flight"), None)
    changed = False
    for task in list(tasks):
        entities = task.get("entities") or {}
        if task is first or task["intent"] != "search_flight" or not entities or set(entities) - PASSENGER_FIELDS:
            continue
        entities_of(first).update(entities)
        tasks.remove(task)
        changed = True
    return changed


def rule_j(tasks: list[dict], message: str) -> bool:
    """Chia lại ranh giới query_context: khoảng hở giữa các vế (lời gọi, lời dẫn, đuôi câu) gán cho vế kề bên; chỉ bỏ
    lời chào đầu câu và từ nối thuần ("và", "với", "vs", "à"…). Vế không tìm thấy nguyên văn → không đụng cả câu."""
    spans, cursor = [], 0
    for task in tasks:
        start = message.find(task["query_context"], cursor)
        if start < 0:
            return False
        spans.append([start, start + len(task["query_context"])])
        cursor = spans[-1][1]
    if not spans:
        return False
    head = GREETING.match(message[:spans[0][0]])
    lead_start = head.end() if head else 0
    if message[lead_start:spans[0][0]].strip(" ,.;:!?"):
        spans[0][0] = lead_start
    for left, right in zip(spans, spans[1:]):
        split_gap(message, left, right)
    if message[spans[-1][1]:].strip(" ,.;:!?…"):
        spans[-1][1] = len(message)
    changed = False
    for task, (start, end) in zip(tasks, spans):
        context = LEAD_PUNCTUATION.sub("", END_PUNCTUATION.sub("", message[start:end]))
        if context and context != task["query_context"]:
            task["query_context"] = context
            changed = True
    return changed


def split_gap(message: str, left: list[int], right: list[int]) -> None:
    """Khoảng hở giữa 2 vế: phần trước dấu câu → đuôi vế trái; phần sau (bỏ từ nối đầu) → đầu vế phải.
    Không có dấu câu: toàn từ đuôi câu (nha, nhé, vậy b…) → vế trái; còn lại → vế phải (bỏ từ nối đầu)."""
    gap_start = left[1]
    gap = message[gap_start:right[0]]
    if not gap.strip(" ,.;:!?…"):
        return
    punctuation = re.search(r"[,.;!?…]", gap)
    if punctuation:
        before = gap[:punctuation.start()]
        connector_only = CONNECTOR.fullmatch(before.strip() + " ") is not None
        if before.strip() and not connector_only:          # "… 1tr vs, m mang …": "vs" là từ nối, không gắn vào vế trái
            left[1] = gap_start + len(before.rstrip())
        rest_offset = punctuation.end()
    else:
        if all(word.lower() in TAIL_WORDS for word in gap.split()):
            left[1] = gap_start + len(gap.rstrip())
            return
        rest_offset = 0
    rest = gap[rest_offset:]
    lead = len(rest) - len(rest.lstrip(" ,.;:!?…"))
    rest_offset += lead
    connector = CONNECTOR.match(gap[rest_offset:])
    if connector:
        rest_offset += connector.end()
    if gap[rest_offset:].strip():
        right[0] = gap_start + rest_offset


# ── chỉ báo ──────────────────────────────────────────────────────────────────────────────────────────────────

def flags(tasks: list[dict]) -> list[str]:
    found = []
    for task in tasks:
        text = folded(task)
        if task["intent"] == "policy_question" and not (task.get("entities") or {}).get("topic_keyword"):
            found.append(f"b: policy thiếu topic «{task['query_context']}»")
        if task["intent"] == "policy_question" and re.search(r"\?.*\S", task["query_context"]):
            found.append(f"e: có thể 2 câu hỏi chính sách «{task['query_context']}»")
        if task["intent"] == "out_of_scope" and OOS_SERVICE.search(text) and SEARCH_WORDS.search(text):
            found.append(f"k: tìm vé + dịch vụ không hỗ trợ gộp 1 task «{task['query_context']}»")
    return found
