"""
app/ai_orchestrator/graph/stream_format.py — bộ định dạng chạy dần cho /messages/stream: token LLM của final_response →
các đoạn chữ (delta) mà ghép lại BẰNG ĐÚNG câu trả lời node lưu (response_text).

Ở bước nào: services/chat_stream đọc sự kiện astream_events của lượt chat và gọi các hàm on_* dưới đây. Không đọc / ghi
DB, Redis, không gọi LLM.

Cách giữ khớp: KHÔNG viết lại hậu xử lý — mỗi lần có thêm 1 đoạn trọn vẹn, chạy lại đúng các hàm của node
(final_response_node.finish_reply / airline_body, policy_by_airline.assemble, link_citations) trên các đoạn đã trọn, rồi
chỉ gửi phần mới nối thêm vào cuối so với lần trước. Vì vậy chữ hiện THEO TỪNG ĐOẠN, không theo token:
  - đoạn cuối (đoạn LLM đang viết) luôn bị giữ: drop_generic_closing chỉ biết đoạn kết khi LLM viết xong;
    _llm_continuation so trọn đoạn với câu soạn sẵn; mã "[VN-" chưa đóng ngoặc nằm trong đoạn đang viết;
  - đoạn có dòng "NGUỒN:" (và mọi đoạn sau nó) bị giữ: split_sources_line chỉ bỏ dòng đó khi nằm trong 3 dòng CUỐI;
  - câu soạn sẵn (câu mẫu, bảng so sánh) và câu dẫn sinh theo hãng gửi ngay khi nhận ReplyDraft (có trước khi gọi LLM);
    lời mời điền form chỉ gửi ở cuối (đứng sau phần LLM);
  - sinh theo hãng: hãng đang viết theo thứ tự VN → VJ; token của hãng sau gom lại, gửi khi hãng trước xong
    (kèm trạng thái "Đang viết phần <hãng>…");
  - chế độ mẫu (không gọi LLM, không có ReplyDraft): gửi nguyên câu trả lời 1 lần khi node xong.
Bản mới không bắt đầu bằng phần đã gửi (không nên xảy ra) → log warning kèm conversation_id, ngừng gửi delta; sự kiện
done luôn mang bản chuẩn của node nên khách vẫn thấy đúng nội dung.
"""
import logging
from dataclasses import dataclass

from app.ai_orchestrator.graph import policy_by_airline
from app.ai_orchestrator.graph.nodes import final_response_node
from app.ai_orchestrator.graph.nodes.final_response_node import ReplyDraft
from app.ai_orchestrator.rag.sources import SOURCES_LINE, link_citations

logger = logging.getLogger(__name__)

PARAGRAPH_BREAK = "\n\n"        # final_response tách đoạn bằng dòng trống (drop_generic_closing, _llm_continuation)
SINGLE_CALL = "__single__"      # khoá chữ LLM của lượt 1 lần gọi (sinh theo hãng: khoá = mã hãng)
KIND_DELTA = "delta"
KIND_STATUS = "status"
WRITING_AIRLINE_STATUS = "Đang viết phần {name}…"


@dataclass
class StreamOutput:
    """Một phần gửi cho client khi stream: chữ câu trả lời hoặc dòng trạng thái."""
    kind: str                   # KIND_DELTA | KIND_STATUS
    text: str


class StreamFormatter:
    """1 lượt chat. Gọi theo thứ tự sự kiện: on_plan (lượt gọi LLM) → on_token / on_llm_end → on_final (node xong)."""

    def __init__(self, conversation_id: str = "") -> None:
        """Khởi tạo trạng thái stream của một lượt."""
        self.conversation_id = conversation_id
        self.sent = ""                          # mọi delta đã gửi, nối lại
        self.stopped = False                    # đã lệch phần đã gửi → không gửi delta nữa
        self.draft: ReplyDraft | None = None
        self.llm_text: dict[str, str] = {}      # SINGLE_CALL / mã hãng → chữ LLM đã nhận
        self.finished: set[str] = set()         # mã hãng LLM đã viết xong (sinh theo hãng)
        self.announced: set[str] = set()        # hãng đã báo "Đang viết phần …"
        self.pending_break: set[str] = set()    # khoá đã gặp xuống dòng, chưa dựng lại

    def on_plan(self, draft: ReplyDraft) -> list[StreamOutput]:
        """Nhận kế hoạch câu trả lời và gửi phần soạn sẵn."""
        self.draft = draft
        return self._render()

    def on_token(self, text: str, airline: str | None = None) -> list[StreamOutput]:
        """Nhận token LLM; chỉ gửi khi có đoạn trọn vẹn mới."""
        if self.draft is None or not text:
            return []
        key = airline or SINGLE_CALL
        self.llm_text[key] = self.llm_text.get(key, "") + text
        # 1 đoạn chỉ "trọn" khi chữ đầu tiên của đoạn SAU tới (complete_paragraphs) → dựng lại ở token có chữ đầu tiên
        # sau 1 lần xuống dòng; các token khác không thể làm thêm đoạn nào trọn vẹn → khỏi dựng lại
        has_break = "\n" in text
        after_last_break = text.rsplit("\n", 1)[-1]
        if not after_last_break.strip():
            if has_break:
                self.pending_break.add(key)
            return []
        if not has_break and key not in self.pending_break:
            return []
        self.pending_break.discard(key)
        return self._render()

    def on_llm_end(self, airline: str | None = None) -> list[StreamOutput]:
        """1 lần gọi LLM xong. Lượt 1 lần gọi: đoạn cuối vẫn chờ on_final (bản chuẩn của node)."""
        if self.draft is None or airline is None:
            return []
        self.finished.add(airline)
        return self._render()

    def on_final(self, response_text: str) -> list[StreamOutput]:
        """Node xong: gửi nốt phần còn lại của bản chuẩn (đoạn cuối, lời mời form; chế độ mẫu: cả câu trả lời)."""
        return self._push(response_text or "")

    # ── phụ ───────────────────────────────────────────────────────────────────────────────────────────────────

    def _render(self) -> list[StreamOutput]:
        """Dựng lại câu trả lời từ phần đã nhận và gửi phần mới."""
        if self.draft.split is None:
            safe_llm_text = complete_paragraphs(self.llm_text.get(SINGLE_CALL, ""))
            text, _ = final_response_node.finish_reply(self.draft, safe_llm_text, final=False)
            return self._push(text)
        text, newly_shown = self._render_per_airline()
        statuses = [StreamOutput(KIND_STATUS, WRITING_AIRLINE_STATUS.format(name=airline.name))
                    for airline in newly_shown]
        return statuses + self._push(text)

    def _render_per_airline(self) -> tuple[str, list[policy_by_airline.AirlinePart]]:
        """Bản ghép các hãng ĐÃ hiện được (theo thứ tự VN → VJ): hãng xong → phần thân cuối cùng; hãng đang viết →
        các đoạn đã trọn; dừng ở hãng đang viết (hãng sau gom chờ). Trả thêm các hãng (trừ hãng đầu) vừa hiện lần đầu."""
        draft = self.draft
        first_with_data = next(iter(draft.split.with_data), None)
        shown, bodies, newly_shown = [], {}, []
        for airline in draft.split.airlines:
            if not airline.parts:                       # không có dữ liệu → câu mẫu, có sẵn
                shown.append(airline)
                continue
            llm_text = self.llm_text.get(airline.code, "")
            if airline.code in self.finished:
                body = final_response_node.airline_body(draft, airline, llm_text)
            else:
                body = final_response_node.airline_body(draft, airline, complete_paragraphs(llm_text), final=False)
                if not body.strip():                    # chưa có đoạn nào → chưa hiện tiêu đề hãng
                    break
            shown.append(airline)
            bodies[airline.code] = body
            if airline is not first_with_data and airline.code not in self.announced:
                self.announced.add(airline.code)
                newly_shown.append(airline)
            if airline.code not in self.finished:
                break
        partial_split = policy_by_airline.PolicySplit(draft.split.topic, shown)
        assembled = policy_by_airline.assemble(partial_split, draft.intro, bodies)
        linked = link_citations(assembled, draft.policy_sources)
        return final_response_node.join_reply(draft.prewritten, linked.text, []), newly_shown

    def _push(self, text: str) -> list[StreamOutput]:
        """Gửi phần chữ mới; bản mới lệch phần đã gửi thì ngừng stream."""
        if self.stopped:
            return []
        if not text.startswith(self.sent):
            logger.warning("[stream] bản mới lệch phần đã gửi — ngừng gửi delta (conversation %s, đã gửi %d ký tự)",
                           self.conversation_id, len(self.sent))
            self.stopped = True
            return []
        new_text = text[len(self.sent):]
        if not new_text:
            return []
        self.sent = text
        return [StreamOutput(KIND_DELTA, new_text)]


def complete_paragraphs(llm_text: str) -> str:
    """Các đoạn chắc chắn không đổi nữa: bỏ đoạn có chữ cuối cùng (đang viết / có thể là đoạn kết chung chung) cùng
    dòng trống phía sau, bỏ từ đoạn đầu tiên có dòng "NGUỒN:" trở đi."""
    paragraphs = llm_text.split(PARAGRAPH_BREAK)
    last_with_text = max((index for index, paragraph in enumerate(paragraphs) if paragraph.strip()), default=0)
    kept = paragraphs[:last_with_text]
    for index, paragraph in enumerate(kept):
        if any(SOURCES_LINE.match(line) for line in paragraph.split("\n")):
            kept = kept[:index]
            break
    return PARAGRAPH_BREAK.join(kept)
