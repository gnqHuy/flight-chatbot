"""
scripts/extract_model/05_label_accented_queries.py — bước 5a: gán nhãn query_context CÓ DẤU cho task khách gõ không dấu (model extract v2).

    python -m scripts.extract_model.05_label_accented_queries                  # GỌI OPENAI (CHAT_MODEL, gpt-5.6-luna) cho nhãn chưa có, chạy tiếp được
    python -m scripts.extract_model.05_label_accented_queries --stats          # không gọi: đếm cần gán / đã gán / chờ duyệt
    python -m scripts.extract_model.05_label_accented_queries --apply-golden   # ghi query_context_accented vào golden_test.json

Nhãn cần gán (không đổi dữ liệu gốc):
  full     query_context không có chữ nào có dấu (train, val của 4_final — gồm cả mẫu dev; golden_test)
  partial  câu có dấu nhưng tên thành phố gõ không dấu ("Vé da nang đi con dao") — giữ nguyên thì mâu thuẫn luật mới và
           mâu thuẫn mẫu bỏ dấu một phần của 06_build_accented_dataset
Model CHỈ được thêm dấu. Code chiếu dấu lên đúng chữ gốc (project): giữ hoa thường, dấu câu, từ đã có dấu, từ không có
nguyên âm (m, vs, hn, vn1823…), KEEP_WORDS (ko, tên hãng…). Kiểm fold là chưa đủ ("nói chuyện" / "nối chuyến" cùng chữ) → model được
xem gợi ý có dấu của kịch bản (verified.parts), tên thành phố ép theo mã IATA của nhãn, từ / cặp từ lạ so với kho câu có
dấu (AccentCorpus) thì hỏi lại. Chữ khác gốc hoặc còn thiếu dấu sau MAX_ATTEMPTS → accents/review.jsonl để người duyệt: điền "approved" rồi chạy lại (cũng kiểm fold); 06_build_accented_dataset bỏ mẫu còn chờ duyệt.
Đọc: 4_final/{train,val}.jsonl, test/golden_test.json. Ghi: data/finetune/accents/labels.jsonl, review.jsonl.
Sửa tay: accents/corrections.jsonl — {"key", "accented"} đè nhãn của model (kiểm fold).
"""
import importlib
import argparse
import asyncio
import json
import re
import sys
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, replace

from openai import AsyncOpenAI

from app.core import llm_models
from app.core.config import CHAT_MODEL, OPENAI_API_KEY
from scripts import vietnamese_accents
from scripts.extract_model import paths
generate_scenarios = importlib.import_module("scripts.extract_model.01_generate_scenarios")

MODEL = CHAT_MODEL                  # model tách ý của app (gpt-5.6-luna) — cùng model thêm dấu lúc chạy thật
CONCURRENCY = 5
MAX_ATTEMPTS = 5
TIMEOUT_SECONDS = 30
FULL, PARTIAL = "full", "partial"
GOLDEN = "golden_test"
CORPUS_MARKED_RATIO = 0.4      # câu có ≥ 40 % từ có dấu mới tính là câu gõ dấu đầy đủ (câu có dấu thường 50–80 %)
CORPUS_MIN_SEEN = 3            # gặp < 3 lần thì chưa đủ để nói là thói quen
MAX_MISSING_SHARE = 0.2        # > 20 % số từ của câu còn thiếu dấu → coi như model chưa thêm dấu
RARE_SHARE = 0.03              # cách viết chiếm < 3 % lần gặp = đáng ngờ
LETTERS = re.compile(r"[^\W\d_]")
VOWELS = re.compile(r"[aeiouy]", re.I)
# tên hãng, từ ngoại lai, teencode có nguyên âm — giữ nguyên dù model viết gì ("ko" → "không", "Việtnam Airlines")
KEEP_WORDS = {"vietnam", "vietjet", "vietravel", "airlines", "airline", "air", "bamboo", "shop", "check", "voucher",
              "sale", "online", "hello", "alo", "hi", "ok", "web", "app", "visa", "code", "combo", "bot", "wifi", "ko", "bnhieu", "hnay"}
PROMPT = """Bạn thêm dấu tiếng Việt cho đoạn chat khách hàng không gõ dấu (chủ đề: vé máy bay).
CHỈ thêm dấu. Giữ nguyên từng từ, thứ tự, số từ, dấu câu, hoa thường. KHÔNG viết lại viết tắt / teencode (m, j, b, vs, ko, k, dc, trc, ng, vk, ck, sg, hn...), không sửa lỗi gõ, không đổi mã chuyến bay, tên hãng, từ tiếng Anh, không trả lời câu hỏi, không thêm bớt từ.
Từ đã có dấu giữ nguyên. Chọn dấu theo nghĩa của cả tin nhắn.
Dấu trong "goi_y" là đúng: các ý của câu viết theo gợi ý này. "entity" cho biết nghĩa (vd destination THD → Thanh Hóa).
Hay nhầm: "ve" trước ngày / nơi = về (khứ hồi … về ngày 5), "so sanh ve gia" = so sánh về giá; "hang" thương gia / phổ thông / nhất / Deluxe = hạng; "noi chuyen" = nối chuyến; "ngay mot" = ngày mốt; "ban ngay" = ban ngày; "san ve" = săn vé; "may chuyen" = mấy chuyến; "chi xem" = chỉ xem; "chi minh" = chỉ mình; "be theo con" = bế theo con; "tien the" = tiện thể; "do la" = đô la; "nha" cuối câu giữ "nha".
Trả JSON {"text": "<text đã thêm dấu>"}."""


SHORT_PROMPT = """Thêm dấu tiếng Việt cho câu sau (khách hỏi vé máy bay), giữ nguyên từng từ, viết tắt, dấu câu. Trả JSON {"text": "…"}.
Câu: """


@dataclass(frozen=True)
class Item:
    """1 nhãn query_context cần thêm dấu."""
    source: str          # train | val | golden_test
    sample_id: str
    task_index: int
    kind: str            # full | partial
    text: str
    message: str         # cả tin nhắn — ngữ cảnh cho model
    entities: str        # nhãn entity của task — gợi ý (vd destination THD → "thanh hoa" là Thanh Hóa)

    @property
    def key(self) -> str:
        return f"{self.source}:{self.sample_id}:{self.task_index}"


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):          # console Windows (cp1252) không in được tiếng Việt
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Thêm dấu cho query_context không dấu (GỌI OPENAI trừ --stats / --apply-golden)")
    parser.add_argument("--stats", action="store_true", help="chỉ đếm, không gọi API")
    parser.add_argument("--apply-golden", action="store_true", help="ghi query_context_accented vào golden_test.json")
    args = parser.parse_args()
    items = collect_items()
    if args.apply_golden:
        return apply_golden(items)
    if not args.stats:
        asyncio.run(label_all(items))
    print(stats_text(items))
    return 0


# ── gom nhãn cần gán ──────────────────────────────────────────────────────────────────────────────────────────

def collect_items() -> list[Item]:
    items = []
    for source, path in (("train", paths.TRAIN), ("val", paths.VAL)):
        for record in read_jsonl(path):
            tasks = json.loads(record["messages"][2]["content"])["tasks"]
            items += _task_items(source, record["id"], message_of(record), tasks)
    for row in json.loads(paths.GOLDEN_TEST.read_text(encoding="utf-8")):
        items += _task_items(GOLDEN, row["id"], row["user_message"], row["expected_output"]["tasks"])
    return items


def _task_items(source: str, sample_id: str, message: str, tasks: list[dict]) -> list[Item]:
    items = []
    for index, task in enumerate(tasks):
        kind = label_kind(task["query_context"])
        if kind:
            items.append(Item(source, sample_id, index, kind, task["query_context"], message,
                              json.dumps(task.get("entities") or {}, ensure_ascii=False)))
    return items


def label_kind(text: str) -> str | None:
    if not LETTERS.search(text):
        return None
    if not vietnamese_accents.has_mark(text):
        return FULL
    return PARTIAL if unaccented_city_words(text) else None


def unaccented_city_words(text: str) -> set[int]:
    """Vị trí (theo split khoảng trắng) của các từ thuộc tên thành phố viết không dấu."""
    return set(_city_marks(text))


def _city_marks(text: str) -> dict[int, str]:
    """Vị trí từ → từ có dấu (chữ thường) theo bảng tên thành phố; chỉ cụm viết không dấu, bỏ AMBIGUOUS_CITIES."""
    words = [_core(word).lower() for word in vietnamese_accents.nfc(text).split()]
    found: dict[int, str] = {}
    for name, accented in CITY_NAMES.items():
        for start in range(len(words) - len(name) + 1):
            if tuple(words[start:start + len(name)]) == name:
                found.update(enumerate(accented, start))
    return found


def _city_names() -> dict[tuple[str, ...], tuple[str, ...]]:
    """Tên thành phố của scenarios: cụm bỏ dấu → cụm có dấu, chỉ tên vốn có dấu ("Vinh", "Nha Trang" không cần)."""
    names = {}
    for aliases in [*generate_scenarios.DOMESTIC.values(), *generate_scenarios.INTL.values()]:
        for alias in aliases:
            if vietnamese_accents.has_mark(alias):
                names[tuple(vietnamese_accents.fold(alias).split())] = tuple(vietnamese_accents.nfc(alias).lower().split())
    return names


def _city_by_code() -> dict[str, list[str]]:
    """Mã IATA → các tên chuẩn để chiếu dấu. Tên có dấu thắng cùng tên không dấu ("ha long" là cách gõ của "Hạ Long")."""
    by_code = {}
    for code, aliases in [*generate_scenarios.DOMESTIC.items(), *generate_scenarios.INTL.items()]:
        best: dict[str, str] = {}
        for alias in aliases:
            plain = vietnamese_accents.fold(alias)
            if plain not in best or vietnamese_accents.has_mark(alias):
                best[plain] = vietnamese_accents.old_tone_style(alias)
        by_code[code] = list(best.values())
    return by_code


# "con dao" = Côn Đảo hoặc con dao, "thanh hoa"… có thể là nghĩa khác → chỉ ép khi nhãn có mã sân bay tương ứng
AMBIGUOUS_CITIES = {("con", "dao"), ("thanh", "hoa"), ("hong", "kong")}
CITY_NAMES = {name: accented for name, accented in _city_names().items() if name not in AMBIGUOUS_CITIES}
CITY_BY_CODE = {code: names for code, names in _city_by_code().items() if code != "HKG"}   # "Hong Kong" viết kiểu Anh: giữ


# ── gọi model + kiểm ──────────────────────────────────────────────────────────────────────────────────────────

async def label_all(items: list[Item]) -> None:
    labels = load_labels()
    reviews = load_reviews()
    adopt_approved(items, labels, reviews)
    todo: dict[tuple[str, str], list[Item]] = defaultdict(list)      # 1 lần gọi / tin nhắn → task cùng câu nhất quán
    for item in items:
        if item.key not in labels and item.key not in reviews:
            todo[item.source, item.sample_id].append(item)
    print(f"Cần gán {sum(map(len, todo.values()))} / {len(items)} nhãn, {len(todo)} tin nhắn ({MODEL})")
    client = AsyncOpenAI(api_key=OPENAI_API_KEY, timeout=TIMEOUT_SECONDS, max_retries=3)
    corpus, hints = AccentCorpus.load(), scenario_hints()
    semaphore = asyncio.Semaphore(CONCURRENCY)
    with paths.ensure_parent(paths.ACCENT_LABELS).open("a", encoding="utf-8") as output:
        async def handle(group: list[Item]) -> None:
            if all(item.kind == PARTIAL for item in group):
                entities = [json.loads(item.entities) for item in group]
                result = MessageResult(restore_cities(vietnamese_accents.nfc(group[0].message), entities), "", [])
            else:
                async with semaphore:
                    result = await label_message(client, group, corpus, hints.get(group[0].sample_id, []))
            for item in group:
                accented = slice_task(item, result.accented)
                if accented is None or result.problems:          # cả tin nhắn kẹt → thử riêng đoạn của task
                    async with semaphore:
                        alone = replace(item, message=item.text)
                        result_alone = await label_message(client, [alone], corpus, [])
                    accented = slice_task(alone, result_alone.accented)
                    result = result_alone if accented is not None else result
                if accented is None or result.problems:
                    reviews[item.key] = {**_row(item), "model_output": result.raw, "problems": result.problems,
                                         "suggested": accented, "approved": ""}
                    continue
                output.write(json.dumps({**_row(item), "accented": accented}, ensure_ascii=False) + "\n")
                output.flush()
        await asyncio.gather(*(handle(group) for group in todo.values()))
    write_reviews(reviews)


@dataclass
class MessageResult:
    accented: str | None          # cả tin nhắn đã thêm dấu; None = chữ lệch gốc
    raw: str                      # đầu ra thô cuối của model
    problems: list[str]           # chỗ model không giải quyết được → người duyệt


async def label_message(client: AsyncOpenAI, group: list[Item], corpus: "AccentCorpus", hints: list[str]) -> MessageResult:
    """Thêm dấu cả tin nhắn. Chữ lệch / còn nhiều từ thiếu dấu → hỏi lại từ đầu bằng câu lệnh ngắn (model hay "kẹt" chép
    nguyên câu không dấu khi có lịch sử sửa); vài từ / cặp từ lạ → hỏi lại 1 lần, model giữ ý thì nhận ("chi tiết")."""
    message = group[0].message
    entities = [json.loads(item.entities) for item in group]
    request = json.dumps({"goi_y": hints, "entity": entities, "text": message}, ensure_ascii=False)
    full_prompt = [{"role": "system", "content": PROMPT}, {"role": "user", "content": request}]
    short_prompt = [{"role": "user", "content": SHORT_PROMPT + message}]
    messages, result, asked = full_prompt, MessageResult(None, "", []), False
    for attempt in range(MAX_ATTEMPTS):
        content = await _ask(client, messages)
        raw = _text_of(content)
        accented = project(message, raw)
        if accented is None:
            result = MessageResult(None, raw, ["chữ lệch câu gốc"])
            messages = short_prompt if attempt % 2 == 0 else full_prompt
            continue
        accented = restore_cities(accented, entities)
        missing, suspects = corpus.unmarked(accented), corpus.suspects(accented)
        if len(missing) > MAX_MISSING_SHARE * len(message.split()):
            result = MessageResult(accented, raw, [f"còn {len(missing)} từ thiếu dấu"])
            messages = short_prompt if attempt % 2 == 0 else full_prompt
            continue
        result = MessageResult(accented, raw, [])
        if asked or not (missing or suspects):
            return result
        asked = True
        pairs = [f'"{pair}" (thường gặp: "{usual}")' for pair, usual in suspects]
        feedback = "Xem lại theo nghĩa của câu, sai thì sửa, đúng thì giữ: "
        feedback += "; ".join([f'"{word}" (thường có dấu)' for word in missing] + pairs) + ". Trả lại cả câu."
        messages = [*messages, {"role": "assistant", "content": content}, {"role": "user", "content": feedback}]
    return result


async def _ask(client: AsyncOpenAI, messages: list[dict]) -> str:
    # model suy luận (gpt-5*): temperature 0 chỉ được nhận khi effort "none" (core/llm_models)
    reasoning = {"reasoning_effort": llm_models.NO_REASONING_EFFORT} if llm_models.is_reasoning_model(MODEL) else {}
    response = await client.chat.completions.create(model=MODEL, messages=messages, temperature=0,
                                                    response_format={"type": "json_object"}, **reasoning)
    return response.choices[0].message.content or ""


def _text_of(content: str) -> str:
    try:
        return str(json.loads(content).get("text", ""))
    except (json.JSONDecodeError, AttributeError):
        return content


def scenario_hints() -> dict[str, list[str]]:
    """id mẫu → gợi ý CÓ DẤU của kịch bản (scenarios.parts) — câu không dấu viết theo đúng các ý này. dev / golden: không có."""
    hints = {}
    for row in read_jsonl(paths.VERIFIED):
        hints[row["id"]] = [hint for part in row["parts"] for hint in part["hints"]]
    return hints


class AccentCorpus:
    """Thói quen dùng dấu trong các câu CÓ DẤU của train + gợi ý kịch bản: phát hiện từ thiếu dấu, cặp từ lạ. Chỉ để hỏi
    lại model / người, không tự sửa."""

    def __init__(self, texts: list[str]) -> None:
        self._unigrams: dict[str, Counter] = defaultdict(Counter)
        self._bigrams: dict[tuple[str, str], Counter] = defaultdict(Counter)
        for text in texts:
            words = vietnamese_accents.accent_words(text)
            for word in words:
                self._unigrams[vietnamese_accents.strip_marks(word)][word] += 1
            for pair in zip(words, words[1:]):
                self._bigrams[_plain_pair(pair)][pair] += 1

    @classmethod
    def load(cls) -> "AccentCorpus":
        texts = [hint for hints in scenario_hints().values() for hint in hints]
        texts += [row["user_message"] for row in read_jsonl(paths.VERIFIED)
                  if marked_ratio(row["user_message"]) >= CORPUS_MARKED_RATIO
                  and not unaccented_city_words(row["user_message"])]
        return cls(texts)

    def unmarked(self, text: str) -> list[str]:
        """Từ không dấu mà kho gần như luôn viết có dấu ("loc", "chuyen")."""
        found = []
        for word in text.split():
            core = vietnamese_accents.nfc(_core(word)).lower()
            seen = self._unigrams.get(core)
            if seen and _may_mark(word) and _is_rare(seen, core):
                found.append(core)
        return found

    def suspects(self, text: str) -> list[tuple[str, str]]:
        """Cặp từ kho hiếm khi viết như vậy, trong khi cặp cùng chữ (bỏ dấu) hay gặp → (cặp, cách viết thường gặp)."""
        words, found = vietnamese_accents.accent_words(text), []
        for pair in zip(words, words[1:]):
            seen = self._bigrams.get(_plain_pair(pair))
            if seen and _is_rare(seen, pair):
                found.append((" ".join(pair), " ".join(seen.most_common(1)[0][0])))
        return found


def _plain_pair(pair: tuple[str, str]) -> tuple[str, str]:
    return vietnamese_accents.strip_marks(pair[0]), vietnamese_accents.strip_marks(pair[1])


def _is_rare(seen: Counter, form) -> bool:
    total = sum(seen.values())
    return total >= CORPUS_MIN_SEEN and seen[form] / total < RARE_SHARE


def marked_ratio(text: str) -> float:
    words = [word for word in text.split() if LETTERS.search(word)]
    return sum(map(vietnamese_accents.has_mark, words)) / len(words) if words else 0.0


def restore_cities(accented: str, entities: list[dict]) -> str:
    """Tên thành phố theo bảng: cụm còn không dấu (trừ AMBIGUOUS_CITIES) và cụm ứng với mã origin / destination của nhãn
    (sửa cả khi model thêm nhầm dấu: "chù lại" → "chu lai")."""
    words = accented.split()
    marks = _city_marks(accented)
    folded = [vietnamese_accents.fold(_core(word)) for word in words]
    for task_entities in entities:
        for code in (task_entities.get("origin"), task_entities.get("destination")):
            for name in CITY_BY_CODE.get(code, []):
                plain = tuple(vietnamese_accents.fold(name).split())
                for start in range(len(words) - len(plain) + 1):
                    if tuple(folded[start:start + len(plain)]) == plain:
                        marks.update(enumerate(name.lower().split(), start))
    replacements = iter([_copy_marks(word, marks[index]) if index in marks else word
                         for index, word in enumerate(words)])
    return re.sub(r"\S+", lambda _: next(replacements), accented)


def slice_task(item: Item, accented_message: str | None) -> str | None:
    """Cắt phần câu của task trong tin nhắn đã thêm dấu (cùng độ dài từng ký tự). Model làm trên CẢ tin nhắn: đưa riêng
    đoạn cần thêm dấu kèm tin nhắn thì model hay chép cả tin nhắn."""
    message = vietnamese_accents.nfc(item.message)
    start = message.find(vietnamese_accents.nfc(item.text))
    if accented_message is None or start < 0 or len(accented_message) != len(message):
        return None
    return accented_message[start:start + len(vietnamese_accents.nfc(item.text))]


def project(message: str, model_text: str) -> str | None:
    """Chiếu dấu của model lên chữ gốc; dấu câu luôn của câu gốc. Số từ khác, hoặc 1 từ ĐƯỢC PHÉP thêm dấu mà bỏ dấu ra
    khác chữ gốc (model sửa lỗi gõ / đổi từ) → None. Từ không được thêm dấu ("dc", "ko", mã chuyến bay) giữ gốc, model
    viết gì cũng bỏ qua → bản chiếu luôn fold trùng câu gốc."""
    message = vietnamese_accents.nfc(message)
    words = message.split()
    marked_words = vietnamese_accents.old_tone_style(model_text).split()
    if len(words) != len(marked_words):
        return None
    result = []
    for word, marked in zip(words, marked_words):
        if not _may_mark(word):
            result.append(word)
        elif vietnamese_accents.fold(_core(word)) == vietnamese_accents.fold(_core(marked)):
            result.append(_copy_marks(word, _core(marked)))
        else:
            return None
    replacements = iter(result)
    return re.sub(r"\S+", lambda _: next(replacements), message)          # giữ nguyên khoảng trắng của tin nhắn


def _may_mark(word: str) -> bool:
    return bool(VOWELS.search(word)) and _core(word).lower() not in KEEP_WORDS and not vietnamese_accents.has_mark(word)


def _core(word: str) -> str:
    """Bỏ dấu câu 2 đầu ("nhe," → "nhe")."""
    return re.sub(r"^\W+|\W+$", "", word)


def _copy_marks(word: str, marked_core: str) -> str:
    """Dấu của marked_core, hoa thường + dấu câu của word (phần lõi 2 bên cùng độ dài vì fold trùng nhau)."""
    core = _core(word)
    copied = "".join(new.upper() if old.isupper() else new.lower() for old, new in zip(core, marked_core))
    return word.replace(core, copied, 1)


# ── nhãn đã có / chờ duyệt ────────────────────────────────────────────────────────────────────────────────────

def load_labels() -> dict[str, dict]:
    """key → dòng nhãn (dòng sau thắng), đè bằng bản sửa tay corrections.jsonl; câu gốc đã đổi thì accented_for trả None."""
    labels = {row["key"]: row for row in read_jsonl(paths.ACCENT_LABELS)} if paths.ACCENT_LABELS.exists() else {}
    for row in read_jsonl(paths.ACCENT_CORRECTIONS) if paths.ACCENT_CORRECTIONS.exists() else []:
        label = labels.get(row["key"])
        if label and vietnamese_accents.fold(row["accented"]) == vietnamese_accents.fold(label["text"]):
            label["accented"] = vietnamese_accents.nfc(row["accented"])
        else:
            print(f"  corrections: bỏ qua {row['key']} (không có nhãn / đổi chữ so với gốc)")
    return labels


def load_reviews() -> dict[str, dict]:
    return {row["key"]: row for row in read_jsonl(paths.ACCENT_REVIEW)} if paths.ACCENT_REVIEW.exists() else {}


def adopt_approved(items: list[Item], labels: dict[str, dict], reviews: dict[str, dict]) -> None:
    """Dòng review người dùng đã điền "approved" (bỏ dấu trùng gốc) → chuyển sang labels.jsonl."""
    by_key = {item.key: item for item in items}
    with paths.ensure_parent(paths.ACCENT_LABELS).open("a", encoding="utf-8") as output:
        for key, review in list(reviews.items()):
            approved = review.get("approved") or ""
            item = by_key.get(key)
            if not approved or item is None:
                continue
            if vietnamese_accents.fold(approved) != vietnamese_accents.fold(item.text):
                print(f"  {key}: approved đổi chữ so với gốc → vẫn chờ duyệt")
                continue
            row = {**_row(item), "accented": vietnamese_accents.nfc(approved)}
            output.write(json.dumps(row, ensure_ascii=False) + "\n")
            labels[key] = row
            del reviews[key]


def accented_for(labels: dict[str, dict], key: str, text: str) -> str | None:
    """Nhãn có dấu của đúng câu này; None = chưa gán / câu gốc đã đổi."""
    row = labels.get(key)
    return row["accented"] if row and row["text"] == text else None


def write_reviews(reviews: dict[str, dict]) -> None:
    with paths.ensure_parent(paths.ACCENT_REVIEW).open("w", encoding="utf-8") as file:
        for row in reviews.values():
            file.write(json.dumps(row, ensure_ascii=False) + "\n")


def apply_golden(items: list[Item]) -> int:
    """Thêm query_context_accented = [bản có dấu theo thứ tự task] cho câu noisy; expected_output giữ nguyên."""
    labels = load_labels()
    rows = json.loads(paths.GOLDEN_TEST.read_text(encoding="utf-8"))
    missing, done = [], 0
    to_label = {item.sample_id for item in items if item.source == GOLDEN}
    for row in rows:
        if row["id"] not in to_label:
            continue
        accented = []
        for index, task in enumerate(row["expected_output"]["tasks"]):
            text = task["query_context"]
            key = f"{GOLDEN}:{row['id']}:{index}"
            accented.append(accented_for(labels, key, text) if label_kind(text) else text)
        if None in accented:
            missing.append(row["id"])
            continue
        row["query_context_accented"] = accented
        done += 1
    paths.GOLDEN_TEST.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"golden_test: ghi query_context_accented cho {done} câu; còn chờ duyệt: {missing or 'không'}")
    return 0


def stats_text(items: list[Item]) -> str:
    labels, reviews = load_labels(), load_reviews()
    lines = [f"{'bộ':<14}{'loại':<9}{'cần':>6}{'đã gán':>8}{'chờ duyệt':>11}"]
    for source in ("train", "val", GOLDEN):
        for kind in (FULL, PARTIAL):
            part = [item for item in items if item.source == source and item.kind == kind]
            lines.append(f"{source:<14}{kind:<9}{len(part):>6}{sum(i.key in labels for i in part):>8}"
                         f"{sum(i.key in reviews for i in part):>11}")
    for row in reviews.values():
        lines.append(f"  chờ duyệt {row['key']}: {row['text']!r} → {row['suggested']!r} {row['problems']}")
    return "\n".join(lines)


def _row(item: Item) -> dict:
    return {"key": item.key, **asdict(item)}


def message_of(record: dict) -> str:
    """user_message của 1 mẫu chat (khối cuối của phần user — chat_history đứng trước nên lấy từ bên phải)."""
    return record["messages"][1]["content"].rpartition("<user_message>")[2].removesuffix("</user_message>")


def read_jsonl(path) -> list[dict]:
    with path.open(encoding="utf-8") as file:
        return [json.loads(line) for line in file if line.strip()]


if __name__ == "__main__":
    sys.exit(main())
