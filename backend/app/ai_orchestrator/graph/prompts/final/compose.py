"""
build_final_prompt(plan) → (system_template, module_names) — ghép system prompt final-v2 cho 1 lượt.

Chọn module theo ContextTag của các phần cần LLM (plan.llm_parts của graph/response_templates); MULTI khi có từ 2 loại
nội dung trở lên (ASKED_FLIGHT đi kèm chính sách, không tính là 1 loại riêng). Thứ tự cố định:
FINAL_BASE → các module (theo thứ tự MODULES) → [AIRLINE_PART khi sinh riêng 1 hãng] → DATA_BLOCK (dữ liệu lượt này,
đặt cuối). build_airline_prompt: prompt cho 1 hãng khi final_response_node sinh chính sách riêng từng hãng
(graph/policy_by_airline).
system_template còn các biến {lang} {known_info} {prewritten} {context} {history} — final_response_node điền.
"""
from app.ai_orchestrator.graph.prompts.final.base import DATA_BLOCK, FINAL_BASE
from app.ai_orchestrator.graph.prompts.final.modules import AIRLINE_PART, AIRLINE_PLACEHOLDER, MODULES
from app.ai_orchestrator.rag import retrieval
from app.core.constants import ContextTag

GREETING_PREFIX = "[HỆ THỐNG]"           # response_templates.GREETING_HINT
MODULE_TAGS = (                          # (đầu phần node_results, module)
    (ContextTag.POLICY_INFO, "POLICY"),
    (retrieval.POLICY_NOT_FOUND, "POLICY"),
    (ContextTag.ASKED_FLIGHT, "ASKED_FLIGHT"),
    (ContextTag.PROMO_INFO, "PROMO"),
    (retrieval.PROMO_NOT_FOUND_PREFIX, "PROMO"),
    (ContextTag.FLIGHT_ANALYSIS, "FLIGHT_ANALYSIS"),
    (ContextTag.OUT_OF_SCOPE, "OUT_OF_SCOPE"),
    (GREETING_PREFIX, "GREETING"),
)
# luôn đi cùng chính sách → không làm lượt thành "nhiều yêu cầu"
ADD_ON_MODULES = frozenset({"ASKED_FLIGHT"})
MULTI_MIN_KINDS = 2


def build_final_prompt(plan) -> tuple[str, list[str]]:
    """plan: response_templates.ResponsePlan (hoặc vật có .llm_parts)."""
    return build_final_prompt_for_parts(plan.llm_parts)


def build_final_prompt_for_parts(parts: list[str], extra: list[str] | None = None) -> tuple[str, list[str]]:
    """Như build_final_prompt nhưng nhận thẳng danh sách phần dữ liệu. extra: khối hướng dẫn thêm sau các module."""
    names = select_modules(parts)
    sections = [FINAL_BASE]
    if names or extra:
        sections.append("# Hướng dẫn theo loại dữ liệu trong <du_lieu>")
        sections += [MODULES[name] for name in names]
        sections += extra or []
    sections.append(DATA_BLOCK)
    return "\n\n".join(sections), names


def build_airline_prompt(parts: list[str], airline_name: str) -> tuple[str, list[str]]:
    """Prompt cho phần của 1 hãng (parts = context chính sách của riêng hãng đó ± chuyến khách hỏi của hãng đó)."""
    return build_final_prompt_for_parts(parts, [AIRLINE_PART.replace(AIRLINE_PLACEHOLDER, airline_name)])


def select_modules(parts: list[str]) -> list[str]:
    """Các module prompt cần lắp theo loại dữ liệu trong context; ≥ 2 loại thì thêm MULTI."""
    found: set[str] = set()
    for part in parts:
        for prefix, name in MODULE_TAGS:
            if part.startswith(prefix):
                found.add(name)
    if len(found - ADD_ON_MODULES) >= MULTI_MIN_KINDS:
        found.add("MULTI")
    return [name for name in MODULES if name in found]
