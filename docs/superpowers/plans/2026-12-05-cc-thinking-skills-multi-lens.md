# cc-thinking-skills Multi-Lens Council Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Upgrade `llm-council` to dynamically route each query via `thinking-model-router`, assign complementary `cc-thinking-skills` lenses across council members in Stage 1 with full `SKILL.md` procedure bodies, and give the Chairman those lenses in Stage 3.

**Architecture:** `backend/thinking.py` loads `thinking-*/SKILL.md` from `THINKING_SKILLS_DIR` (defaulting to `~/.agents/skills` then `~/AppData/Local/hermes/skills`), separates `thinking-model-router` from leaf skills, and exposes `select_lenses`, `assign_lenses`, `format_lens_prompt`, and `format_chairman_prompt`. `backend/openrouter.py` accepts per-call or per-model `thinking_prompt` overrides, and `backend/council.py` runs `plan_lenses` before Stage 1, assigns distinct lenses round-robin to `COUNCIL_MODELS`, records `thinking_skill` on each Stage 1 result, and passes the active lenses to Stage 3.

**Tech Stack:** Python 3.10+, FastAPI, httpx, pytest.

## Global Constraints

- Preserve backward compatibility: `THINKING_SKILLS=0` disables thinking skills; missing skills directory or router failure degrades gracefully to `[]` / existing behavior.
- Keep relative imports (`from .thinking import ...`) in `backend/` so `python -m backend.main` and `pytest` work identically.
- Do not break existing `run_full_council`, `stage1_collect_responses`, `stage2_collect_rankings`, `stage3_synthesize_final`, or SSE `/message/stream` contracts.

## Review Focus

- Router returns `NONE` or unparseable prose -> `parse_router_output` returns `[]` and Stage 1 falls back to default `PROMPT` without error.
- Router returns unknown/hallucinated skill slugs or duplicates -> filtered to `valid_slugs`, deduplicated preserving order, capped at 3.
- Router LLM call times out or returns `None` -> `select_lenses` catches/handles and returns `[]` without blocking Stage 1.
- `SKILL.md` missing frontmatter or CRLF line endings on Windows -> frontmatter regex handles `\r?\n` and missing frontmatter gracefully.
- `COUNCIL_MODELS` has more models than selected lenses (e.g., 6 models, 3 lenses) -> round-robin `slugs[i % len(slugs)]` distributes lenses evenly.

---

### Task 1: Skill Loader, Parser, and Multi-Lens Formatters (`backend/thinking.py`)

**Files:**
- Modify: `backend/thinking.py`
- Create: `tests/unit/test_thinking.py`

**Interfaces:**
- Produces:
  - `ThinkingSkill` dataclass (`slug: str`, `description: str`, `body: str`)
  - `resolve_skills_dir() -> Path`
  - `load_skills(skills_dir: Optional[Path] = None) -> Tuple[str, Dict[str, ThinkingSkill]]`
  - `parse_router_output(text: str, valid_slugs: Iterable[str], max_lenses: int = 3) -> List[str]`
  - `assign_lenses(models: List[str], slugs: List[str]) -> Dict[str, str]`
  - `format_lens_prompt(slug: str, skills: Optional[Dict[str, ThinkingSkill]] = None) -> str`
  - `format_chairman_prompt(slugs: List[str], skills: Optional[Dict[str, ThinkingSkill]] = None) -> str`
  - `PROMPT: str` (existing compact catalog index for fallback / Stage 2)

- [ ] **Step 1: Write failing unit tests in `tests/unit/test_thinking.py`**

Tests for `load_skills` (CRLF + LF frontmatter, separating `model-router` from leaf skills), `parse_router_output` (`NONE`, `id: slug` lines, `thinking-` prefix stripping, invalid slugs filtered, duplicates removed, cap at 3), `assign_lenses` (round-robin and empty), and `format_lens_prompt` / `format_chairman_prompt`.

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv\Scripts\python.exe -m pytest tests/unit/test_thinking.py -v`
Expected: FAIL with `ImportError` / `AttributeError`.

- [ ] **Step 3: Implement skill loader, parser, and formatters in `backend/thinking.py`**

Implement `resolve_skills_dir`, `ThinkingSkill`, `load_skills`, `parse_router_output`, `assign_lenses`, `format_lens_prompt`, `format_chairman_prompt`, and preserve module-level `PROMPT`, `ROUTER_BODY`, `SKILLS_MAP`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv\Scripts\python.exe -m pytest tests/unit/test_thinking.py -v`
Expected: PASS.

---

### Task 2: Async Router Selection & Per-Model Thinking Prompt Override (`backend/thinking.py`, `backend/openrouter.py`)

**Files:**
- Modify: `backend/thinking.py`
- Modify: `backend/openrouter.py`
- Modify: `tests/unit/test_thinking.py`

**Interfaces:**
- Consumes: `load_skills`, `parse_router_output` from Task 1
- Produces:
  - `select_lenses(query: str, history_text: str, query_fn, model: str, max_lenses: int = 3) -> List[str]` in `backend/thinking.py`
  - `query_model(..., thinking_prompt: Optional[str] = None)` in `backend/openrouter.py`
  - `query_models_parallel(..., thinking_prompt: Optional[str] = None, per_model_thinking: Optional[Dict[str, str]] = None)` in `backend/openrouter.py`

- [ ] **Step 1: Write failing unit tests in `tests/unit/test_thinking.py`**

Test `select_lenses` with a mocked async `query_fn`: returns parsed slugs on valid router output, returns `[]` on `NONE`, returns `[]` when `query_fn` returns `None` or raises an exception, and passes `thinking_prompt=""` to `query_fn`.

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv\Scripts\python.exe -m pytest tests/unit/test_thinking.py -v`
Expected: FAIL with `AttributeError: module 'backend.thinking' has no attribute 'select_lenses'`.

- [ ] **Step 3: Implement `select_lenses` in `backend/thinking.py` and `thinking_prompt` / `per_model_thinking` in `backend/openrouter.py`**

In `openrouter.py`: when `thinking_prompt is None`, use `THINKING`; when `thinking_prompt` is a string, use `thinking_prompt` (so `""` omits it). In `query_models_parallel`, resolve `per_model_thinking.get(model, thinking_prompt)` per model.

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv\Scripts\python.exe -m pytest tests/unit/test_thinking.py -v`
Expected: PASS.

---

### Task 3: Wire Multi-Lens Assignment into Council Stages (`backend/council.py`)

**Files:**
- Modify: `backend/council.py`
- Modify: `tests/unit/test_thinking.py`

**Interfaces:**
- Consumes: `select_lenses`, `assign_lenses`, `format_lens_prompt`, `format_chairman_prompt` from Tasks 1-2
- Produces:
  - `plan_lenses(user_query: str, history: List[Dict[str, Any]] = ()) -> Dict[str, Any]`
  - Updated `stage1_collect_responses(user_query: str, history: List[Dict[str, Any]] = (), lenses: Optional[Dict[str, Any]] = None)`
  - Updated `stage3_synthesize_final(..., selected_lenses: Optional[List[str]] = None)`
  - Updated `run_full_council` including `metadata["thinking_skills"]` when lenses are active

- [ ] **Step 1: Write failing unit tests in `tests/unit/test_thinking.py`**

Test `stage1_collect_responses` and `stage3_synthesize_final` with mocked `query_models_parallel`, `query_model`, and `thinking.select_lenses`: verify distinct `per_model_thinking` prompts are passed per model in Stage 1, `thinking_skill` is recorded on Stage 1 results, and Stage 3 receives `format_chairman_prompt` with the selected lenses. Also verify fallback when `select_lenses` returns `[]`.

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv\Scripts\python.exe -m pytest tests/unit/test_thinking.py -v`
Expected: FAIL.

- [ ] **Step 3: Update `backend/council.py`**

Wire `plan_lenses`, `stage1_collect_responses`, `stage3_synthesize_final`, and `run_full_council`.

- [ ] **Step 4: Run full unit test suite to verify all tests pass**

Run: `.venv\Scripts\python.exe -m pytest tests/unit -v`
Expected: All existing + new unit tests PASS.
