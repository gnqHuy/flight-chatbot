"""
scripts/knowledge_base/13_add_chunk_context.py — giai đoạn E2 (28/11/2026, người dùng duyệt): câu ngữ cảnh cho từng chunk.

    CONTEXT_MODEL=gpt-5.6-luna LANGSMITH_TRACING=false KB_DIR=data/kb python -m scripts.knowledge_base.13_add_chunk_context

Mỗi chunk của E1 (data/kb/chunks/e1_chunks.jsonl) → context_line: 1–2 câu nói chunk nói về gì, áp dụng cho ai /
hạng vé / chặng nào, hãng nào. Chỉ dùng cho embed, BM25, reranker — KHÔNG đưa cho LLM trả lời.
Gom theo trang: 1 lần gọi = 1 lô chunk của CÙNG trang (system prompt cố định + phần đầu trang giống nhau → prompt
caching của OpenAI dùng lại tiền tố). Kiểm bằng code: số trong câu ngữ cảnh phải có trong tiêu đề / header / nội
dung / tóm tắt trang — vi phạm → gọi lại riêng chunk đó 1 lần; vẫn vi phạm → bỏ trống context_line (ghi báo cáo).
Kết quả từng chunk lưu dần ở e2_context_cache.jsonl (chạy lại chỉ gọi chunk chưa có).
Ghi: data/kb/chunks/e2_chunks.jsonl (chunk E1 + context_line); data/kb_stats/2026-11-28/e2_context/summary.md.
Không ghi DB, không đụng Qdrant.
"""
import asyncio
import hashlib
import json
import os
import random
import sys
from collections import defaultdict

from pydantic import BaseModel, Field

from scripts.paths import DATA

CHUNK_DIR = DATA / "kb" / "chunks"
CACHE = CHUNK_DIR / "e2_context_cache.jsonl"
COVERED = CHUNK_DIR / "covered_questions.json"      # scripts/knowledge_base/restore_vn_faq covered: khoá chunk → câu hỏi help-desk
REPORT_DIR = DATA / "kb_stats" / "2026-11-28" / "e2_context"
MODEL = os.getenv("CONTEXT_MODEL", "gpt-5.6-luna")
CONCURRENCY = 16                  # lô song song (gpt-5.6-luna 2M TPM, 5.000 request/phút — còn rất xa giới hạn)
BATCH_MAX_CHUNKS = 12             # chunk / lần gọi (cùng trang)
BATCH_MAX_TOKENS = 4000           # tổng token chunk / lần gọi
SAMPLE_SEED = 20261128
AIRLINE_NAMES = {"VN": "Vietnam Airlines", "VJ": "Vietjet Air",
                 "chung": "văn bản pháp luật Việt Nam, áp dụng cho mọi hãng bay"}

SYSTEM_PROMPT = """Bạn viết CÂU NGỮ CẢNH cho từng đoạn (chunk) trong kho tri thức của chatbot hỗ trợ khách bay của \
Vietnam Airlines và Vietjet Air. Câu ngữ cảnh được ghép trước đoạn khi tìm kiếm (embedding, BM25, xếp hạng lại) \
để đoạn được tìm thấy đúng câu hỏi — KHÔNG hiển thị cho khách, KHÔNG dùng để trả lời.

Với MỖI đoạn, viết 1–2 câu tiếng Việt (tối đa 45 từ) cho biết:
1. Đoạn nói về việc gì (chủ đề cụ thể: hành lý xách tay, phí đổi vé, hoàn vé, bồi thường chậm chuyến, tích điểm…).
2. Áp dụng cho ai / hạng vé / loại giá / chặng bay / thị trường nào — CHỈ khi tiêu đề trang, đường dẫn mục hoặc nội
   dung có nêu (vd "hạng Phổ thông tiết kiệm", "chặng nội địa", "từ Việt Nam đi Hàn Quốc", "hội viên hạng Gold",
   "trẻ em dưới 2 tuổi").
3. Của hãng nào (dùng đúng tên hãng được cho), hoặc là văn bản pháp luật nào (nêu số hiệu văn bản, Điều / Khoản).

QUY TẮC BẮT BUỘC:
- LUÔN giữ phạm vi đã ghi trong TIÊU ĐỀ TRANG (hạng vé, khu vực / chặng, thị trường, nhóm hội viên) — vd trang
  "Điều kiện giá vé – hạng Thương gia – nội địa Việt Nam" thì mọi câu ngữ cảnh của trang đều nêu "hạng Thương gia,
  chặng nội địa", kể cả đoạn điều kiện chung.
- KHÔNG đưa bất kỳ con số, mức tiền, số kg, ngày tháng, thời hạn, tỉ lệ nào vào câu ngữ cảnh — mức cụ thể đã nằm
  trong đoạn. Ngoại lệ duy nhất: số hiệu văn bản pháp luật / số Điều / số Khoản và mã hạng đặt chỗ (J/C, Y/M/B…)
  khi chúng có trong tiêu đề hoặc đường dẫn mục.
- KHÔNG thêm thông tin không có trong tiêu đề trang, đường dẫn mục, tóm tắt trang và nội dung đoạn. Không suy đoán
  đối tượng áp dụng.
- Không lặp lại nguyên văn câu đầu của đoạn; không mở đầu bằng "Đoạn này", "Chunk này", "Nội dung này" — viết thẳng
  vào chủ đề, ví dụ: "Quy định phí đổi vé hạng Phổ thông tiết kiệm chặng nội địa của Vietnam Airlines, gồm điều kiện
  đổi trước và sau giờ khởi hành."
- Đoạn hỏi–đáp: nêu câu hỏi đang được trả lời bằng lời tự nhiên và hãng.
- Đoạn bảng: nêu bảng so sánh những gì theo những tiêu chí nào (không nêu số trong bảng).
- Đoạn chỉ có lời dẫn / liên hệ / hướng dẫn thao tác: nói rõ đó là hướng dẫn gì, trên kênh nào.

Ví dụ:
Trang: Điều kiện giá vé – hạng Thương gia – nội địa Việt Nam (Vietnam Airlines)
Mục: Thương gia linh hoạt (Hạng đặt chỗ J/C)
Nội dung: "5. Chọn chỗ ngồi trước: - Miễn phí  6. Phòng khách Bông sen vàng: - Áp dụng"
→ "Quyền lợi chọn chỗ ngồi trước và sử dụng phòng khách Bông sen vàng của vé Thương gia linh hoạt (hạng đặt chỗ \
J/C) chặng nội địa Vietnam Airlines."

Trang: Nghị định 208/2026/NĐ-CP về vận tải hàng không (văn bản pháp luật)
Mục: Điều 36. Nghĩa vụ của người vận chuyển … chậm chuyến › Khoản 6
→ "Khoản 6 Điều 36 Nghị định 208/2026/NĐ-CP: nghĩa vụ của hãng bay với hành khách khi chuyến bay bị chậm kéo dài, \
gồm hoàn tiền vé và bồi thường ứng trước không hoàn lại; áp dụng cho mọi hãng bay tại Việt Nam."

Trả về đúng 1 câu ngữ cảnh cho MỖI đoạn, theo số thứ tự [n] của đoạn."""


class ContextItem(BaseModel):
    n: int = Field(description="Số thứ tự [n] của đoạn")
    context: str = Field(description="1–2 câu ngữ cảnh, tối đa 45 từ, không có con số (trừ số hiệu văn bản / Điều / "
                                     "Khoản / mã hạng đặt chỗ có trong tiêu đề, mục)")


class ContextBatch(BaseModel):
    items: list[ContextItem]


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):          # console Windows (cp1252) không in được tiếng Việt
            stream.reconfigure(encoding="utf-8", errors="replace")
    if os.environ.get("KB_DIR", "").rstrip("/") != "data/kb":
        print("Đặt KB_DIR=data/kb")
        return 1
    return asyncio.run(run())


async def run() -> int:
    chunks = [json.loads(line) for line in open(CHUNK_DIR / "e1_chunks.jsonl", encoding="utf-8")]
    done = load_cache()                          # khoá = hash(header + nội dung) — xem context_key
    key_of = {chunk["id"]: context_key(chunk) for chunk in chunks}
    todo = [chunk for chunk in chunks if key_of[chunk["id"]] not in done]
    batches = make_batches(todo)
    print(f"{len(chunks)} chunk, đã có {len(chunks) - len(todo)}, cần gọi {len(todo)} chunk / {len(batches)} lô",
          flush=True)
    caller = ContextCaller()
    semaphore = asyncio.Semaphore(CONCURRENCY)
    finished = 0

    async def handle(batch):
        nonlocal finished
        async with semaphore:
            results = await caller.batch(batch)
            results = await caller.fix_numbers(batch, results)
        keyed = [{**row, "key": key_of[row["id"]]} for row in results]
        append_cache(keyed)
        done.update({row["key"]: row for row in keyed if row.get("context_line")})
        finished += 1
        if finished % 50 == 0 or finished == len(batches):
            print(f"  {finished}/{len(batches)} lô — {caller.usage_text()}", flush=True)

    await asyncio.gather(*(handle(batch) for batch in batches))
    write_outputs(chunks, done, caller)
    return 0


# ── lô theo trang ──────────────────────────────────────────────────────────────────────────────────────────────

def make_batches(chunks: list[dict]) -> list[list[dict]]:
    by_page: dict[str, list[dict]] = defaultdict(list)
    for chunk in chunks:
        by_page[chunk["doc_key"]].append(chunk)
    batches = []
    for page_chunks in by_page.values():
        current, tokens = [], 0
        for chunk in sorted(page_chunks, key=lambda item: item["chunk_index"]):
            if current and (len(current) >= BATCH_MAX_CHUNKS or tokens + chunk["tokens"] > BATCH_MAX_TOKENS):
                batches.append(current)
                current, tokens = [], 0
            current.append(chunk)
            tokens += chunk["tokens"]
        if current:
            batches.append(current)
    return batches


def page_prefix(chunk: dict) -> str:
    """Phần đầu tin nhắn giống nhau cho mọi lô của cùng trang (tiền tố cho prompt caching)."""
    airline = AIRLINE_NAMES.get(chunk["airline"], chunk["airline"])
    legal = chunk["extra"].get("so_hieu")
    lines = [f"TRANG: {chunk['title']}", f"HÃNG: {airline}"]
    if legal:
        lines.append(f"VĂN BẢN: {legal}, hiệu lực từ {chunk['extra'].get('ngay_hieu_luc')}")
    lines.append(f"TÓM TẮT TRANG: {chunk['summary']}")
    return "\n".join(lines) + "\n\nCÁC ĐOẠN:\n"


def batch_prompt(batch: list[dict]) -> str:
    body = []
    for number, chunk in enumerate(batch, start=1):
        path = " › ".join(chunk["path"]) or "(đầu trang)"
        body.append(f"[{number}] MỤC: {path}\nNỘI DUNG:\n{chunk['content']}\n")
    return page_prefix(batch[0]) + "\n".join(body)


# ── gọi LLM ────────────────────────────────────────────────────────────────────────────────────────────────────

class ContextCaller:
    def __init__(self):
        # import trong hàm khởi tạo: chỉ nạp LangChain / OpenAI khi thật sự gọi
        from langchain_openai import ChatOpenAI

        from app.services.data_pipeline.steps.formatter import LLM_MAX_RETRIES, LLM_TIMEOUT_S
        from app.services.data_pipeline.steps.image_filter import REASONING_EFFORT, is_reasoning_model
        options = {"reasoning_effort": REASONING_EFFORT} if is_reasoning_model(MODEL) else {"temperature": 0}
        llm = ChatOpenAI(model=MODEL, max_retries=LLM_MAX_RETRIES, timeout=LLM_TIMEOUT_S, **options)
        self.chain = llm.with_structured_output(ContextBatch, method="json_schema", include_raw=True)
        self.usage = {"calls": 0, "in": 0, "cached": 0, "out": 0}
        self.violations: list[dict] = []          # còn số lạ sau gọi lại → context_line rỗng
        self.retried = 0
        self.errors: list[str] = []

    async def batch(self, batch: list[dict]) -> list[dict]:
        try:
            parsed = await self._call(batch_prompt(batch))
        except Exception as error:                # lô lỗi (mạng / JSON) → gọi từng chunk
            self.errors.append(f"{batch[0]['doc_key']}: {error}"[:200])
            return [row for chunk in batch for row in await self._single(chunk)]
        by_number = {item.n: item.context.strip() for item in parsed.items}
        results = []
        for number, chunk in enumerate(batch, start=1):
            results.append({"id": chunk["id"], "context_line": by_number.get(number, "")})
        missing = [chunk for chunk, row in zip(batch, results) if not row["context_line"]]
        for chunk in missing:                     # LLM bỏ sót đoạn → gọi riêng
            row = (await self._single(chunk))[0]
            results = [row if result["id"] == chunk["id"] else result for result in results]
        return results

    async def _single(self, chunk: dict) -> list[dict]:
        try:
            parsed = await self._call(batch_prompt([chunk]))
            return [{"id": chunk["id"], "context_line": parsed.items[0].context.strip() if parsed.items else ""}]
        except Exception as error:
            self.errors.append(f"{chunk['id']}: {error}"[:200])
            return [{"id": chunk["id"], "context_line": ""}]

    async def fix_numbers(self, batch: list[dict], results: list[dict]) -> list[dict]:
        """Câu ngữ cảnh có số không nằm trong tiêu đề / mục / nội dung / tóm tắt → gọi lại riêng 1 lần (nhắc rõ số
        lạ); vẫn còn → bỏ trống (không đưa số bịa vào chuỗi embed)."""
        by_id = {chunk["id"]: chunk for chunk in batch}
        fixed = []
        for row in results:
            chunk = by_id[row["id"]]
            strange = foreign_numbers(row["context_line"], chunk)
            if strange:
                self.retried += 1
                note = (f"\n\nLƯU Ý: lần trước câu ngữ cảnh có số KHÔNG có trong đoạn: {', '.join(sorted(strange))} "
                        "— không được viết số nào.")
                try:
                    parsed = await self._call(batch_prompt([chunk]) + note)
                    row = {"id": row["id"], "context_line": parsed.items[0].context.strip() if parsed.items else ""}
                except Exception as error:
                    self.errors.append(f"{row['id']}: {error}"[:200])
                strange = foreign_numbers(row["context_line"], chunk)
                if strange:
                    self.violations.append({"id": row["id"], "header": chunk["header"], "context": row["context_line"],
                                            "numbers": sorted(strange)})
                    row = {"id": row["id"], "context_line": ""}
            fixed.append(row)
        return fixed

    async def _call(self, user: str) -> ContextBatch:
        result = await self.chain.ainvoke([("system", SYSTEM_PROMPT), ("user", user)])
        usage = getattr(result["raw"], "usage_metadata", None) or {}
        self.usage["calls"] += 1
        self.usage["in"] += int(usage.get("input_tokens", 0))
        self.usage["out"] += int(usage.get("output_tokens", 0))
        self.usage["cached"] += int((usage.get("input_token_details") or {}).get("cache_read", 0))
        finish = (getattr(result["raw"], "response_metadata", None) or {}).get("finish_reason")
        if finish == "length":
            raise RuntimeError("finish_reason=length")
        if result.get("parsing_error") or result.get("parsed") is None:
            raise ValueError(f"JSON không hợp lệ: {result.get('parsing_error')}")
        return result["parsed"]

    def cost(self) -> float:
        from app.services.data_pipeline.config import MODEL_PRICES
        price_in, price_out = MODEL_PRICES.get(MODEL, (0.0, 0.0))
        # token đọc từ cache tính 10% giá vào (giá gpt-5.x: cached input = 1/10)
        uncached = self.usage["in"] - self.usage["cached"]
        return (uncached + 0.1 * self.usage["cached"]) / 1e6 * price_in + self.usage["out"] / 1e6 * price_out

    def usage_text(self) -> str:
        return (f"{self.usage['calls']} lần gọi, vào {self.usage['in']} (cache {self.usage['cached']}), ra "
                f"{self.usage['out']}, ≈ ${self.cost():.3f}")


def foreign_numbers(context: str, chunk: dict) -> set[str]:
    from app.services.data_pipeline.steps import number_check

    source = "\n".join([chunk["title"], chunk["header"], chunk["content"], chunk["summary"],
                        str(chunk["extra"].get("so_hieu") or "")])
    return number_check.numbers(context, keep_markers=True) - number_check.numbers(source, keep_markers=True)


# ── lưu / báo cáo ──────────────────────────────────────────────────────────────────────────────────────────────

def context_key(chunk: dict) -> str:
    """Khoá dùng lại câu ngữ cảnh: header + nội dung (id chunk = uuid5(trang#thứ tự) — chunk lại thì id có thể trỏ
    sang nội dung khác; header đổi (vd bỏ nhãn hạng lệch) cũng phải viết lại câu)."""
    return hashlib.sha1(f"{chunk['header']}\n{chunk['content']}".encode("utf-8")).hexdigest()


def load_cache() -> dict[str, dict]:
    """Câu ngữ cảnh đã có: e2_chunks.jsonl của lần chạy trước + dòng cache có khoá (dòng cache cũ chỉ có id — bỏ)."""
    done: dict[str, dict] = {}
    previous = CHUNK_DIR / "e2_chunks.jsonl"
    if previous.exists():
        for line in open(previous, encoding="utf-8"):
            chunk = json.loads(line)
            base = chunk.get("context_base", chunk.get("context_line"))   # câu LLM viết, chưa nối câu hỏi help-desk
            if base:
                done[context_key(chunk)] = {"context_line": base}
    if CACHE.exists():
        for line in open(CACHE, encoding="utf-8"):
            row = json.loads(line) if line.strip() else {}
            if row.get("key") and row.get("context_line"):
                done[row["key"]] = row
    return done


def append_cache(rows: list[dict]) -> None:
    with open(CACHE, "a", encoding="utf-8", newline="\n") as file:
        for row in rows:
            file.write(json.dumps({**row, "model": MODEL}, ensure_ascii=False) + "\n")


def write_outputs(chunks: list[dict], done: dict[str, dict], caller: ContextCaller) -> None:
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    covered = json.loads(COVERED.read_text(encoding="utf-8")) if COVERED.exists() else {}
    with open(CHUNK_DIR / "e2_chunks.jsonl", "w", encoding="utf-8", newline="\n") as file:
        for chunk in chunks:
            base = (done.get(context_key(chunk)) or {}).get("context_line", "")
            questions = covered.get(context_key(chunk)) or []
            # câu hỏi help-desk dùng chung bị bỏ ở D1 (bài nhà đã chứa trọn câu trả lời) — chỉ để tìm kiếm
            context_line = f"{base} Câu hỏi thường gặp: {' '.join(questions)}" if questions else base
            file.write(json.dumps({**chunk, "context_line": context_line, "context_base": base},
                                  ensure_ascii=False) + "\n")
    empty = [chunk for chunk in chunks if not (done.get(context_key(chunk)) or {}).get("context_line")]
    words = sorted(len((done.get(context_key(chunk)) or {}).get("context_line", "").split()) for chunk in chunks)
    rng = random.Random(SAMPLE_SEED)
    sample = rng.sample(chunks, min(20, len(chunks)))
    lines = [f"# E2 — câu ngữ cảnh ({MODEL}, reasoning none)\n",
             f"- Chunk: {len(chunks)}; có câu ngữ cảnh: {len(chunks) - len(empty)}; rỗng: {len(empty)}",
             f"- Lượt này: {caller.usage_text()}",
             f"- Gọi lại vì số lạ: {caller.retried}; vẫn còn số lạ → bỏ trống: {len(caller.violations)}",
             f"- Lỗi gọi: {len(caller.errors)}",
             f"- Độ dài câu (từ): p50 {words[len(words) // 2]}, p90 {words[len(words) * 9 // 10]}, max {words[-1]}\n",
             "## 20 mẫu\n"]
    for chunk in sample:
        context = (done.get(context_key(chunk)) or {}).get("context_line", "")
        lines.append(f"- **{chunk['header'][:140]}**\n  - ngữ cảnh: {context}\n  - nội dung: "
                     f"{chunk['content'][:160].replace(chr(10), ' / ')}")
    if caller.violations:
        lines.append("\n## Câu còn số lạ sau gọi lại (đã bỏ trống)\n")
        lines += [f"- {item['header'][:120]} — {item['context']} — số lạ {item['numbers']}"
                  for item in caller.violations]
    if caller.errors:
        lines.append("\n## Lỗi\n")
        lines += [f"- {error}" for error in caller.errors[:50]]
    (REPORT_DIR / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"xong: {len(chunks) - len(empty)}/{len(chunks)} chunk có câu ngữ cảnh — {caller.usage_text()}")


if __name__ == "__main__":
    sys.exit(main())
