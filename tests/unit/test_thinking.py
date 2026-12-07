from pathlib import Path
import pytest

from backend import thinking


def _write_skill(root: Path, name: str, description: str, body: str, crlf: bool = False) -> None:
    d = root / f"thinking-{name}"
    d.mkdir(parents=True, exist_ok=True)
    nl = "\r\n" if crlf else "\n"
    text = f"---{nl}name: thinking-{name}{nl}description: {description}{nl}---{nl}{nl}{body}{nl}"
    (d / "SKILL.md").write_bytes(text.encode("utf-8"))


def test_load_skills_separates_router_and_parses_crlf(tmp_path):
    _write_skill(tmp_path, "model-router", "Route problems.", "# Model Router\n\nRoute steps.", crlf=True)
    _write_skill(tmp_path, "first-principles", "Rebuild from basics.", "# First Principles\n\n1. Strip assumptions.", crlf=True)
    _write_skill(tmp_path, "pre-mortem", "Find failure paths.", "# Pre-Mortem\n\n1. Imagine failure.")

    router_body, skills = thinking.load_skills(tmp_path)

    assert "Route steps." in router_body
    assert "model-router" not in skills
    assert set(skills.keys()) == {"first-principles", "pre-mortem"}
    assert skills["first-principles"].description == "Rebuild from basics."
    assert "# First Principles" in skills["first-principles"].body
    assert "description:" not in skills["first-principles"].body


@pytest.mark.parametrize(
    "text, expected",
    [
        ("outcome: NONE\nroutes:\n  - id: NONE\n", []),
        ("outcome: one\nroutes:\n  - id: first-principles\n", ["first-principles"]),
        (
            "routes:\n  - id: thinking-first-principles\n  - id: pre-mortem\n  - id: first-principles\n  - id: systems\n  - id: red-team\n",
            ["first-principles", "pre-mortem", "systems"],
        ),
        ("routes:\n  - id: nonexistent-skill\n  - id: systems\n", ["systems"]),
        ("Just some unparseable prose without ids.", []),
    ],
)
def test_parse_router_output(text, expected):
    valid = {"first-principles", "pre-mortem", "systems", "red-team"}
    assert thinking.parse_router_output(text, valid, max_lenses=3) == expected


def test_assign_lenses_round_robin():
    models = ["m1", "m2", "m3", "m4", "m5"]
    assert thinking.assign_lenses(models, ["first-principles", "pre-mortem"]) == {
        "m1": "first-principles",
        "m2": "pre-mortem",
        "m3": "first-principles",
        "m4": "pre-mortem",
        "m5": "first-principles",
    }
    assert thinking.assign_lenses(models, []) == {}


def test_format_lens_and_chairman_prompts(tmp_path):
    _write_skill(tmp_path, "first-principles", "Rebuild from basics.", "# First Principles\n\nStep 1.")
    _write_skill(tmp_path, "pre-mortem", "Find failure paths.", "# Pre-Mortem\n\nStep 1.")
    _, skills = thinking.load_skills(tmp_path)

    lens_prompt = thinking.format_lens_prompt("first-principles", skills)
    assert "first-principles" in lens_prompt
    assert "# First Principles" in lens_prompt

    chair_prompt = thinking.format_chairman_prompt(["first-principles", "pre-mortem"], skills)
    assert "first-principles" in chair_prompt
    assert "pre-mortem" in chair_prompt
    assert "# Pre-Mortem" in chair_prompt


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
async def test_select_lenses_routes_and_degrades_gracefully(monkeypatch, tmp_path):
    _write_skill(tmp_path, "model-router", "Route.", "# Router\nReturn id: <slug>.")
    _write_skill(tmp_path, "first-principles", "Basics.", "# First Principles")
    _write_skill(tmp_path, "pre-mortem", "Failures.", "# Pre-Mortem")
    router_body, skills = thinking.load_skills(tmp_path)
    monkeypatch.setattr(thinking, "ENABLED", True)
    monkeypatch.setattr(thinking, "ROUTER_BODY", router_body)
    monkeypatch.setattr(thinking, "SKILLS_MAP", skills)

    seen_kwargs = {}

    async def fake_query(model, messages, **kwargs):
        seen_kwargs.update(kwargs)
        return {"content": "outcome: multi\nroutes:\n  - id: first-principles\n  - id: pre-mortem\n"}

    picked = await thinking.select_lenses("Should we rewrite?", "", fake_query, "router-model")
    assert picked == ["first-principles", "pre-mortem"]
    assert seen_kwargs.get("thinking_prompt") == ""

    async def none_query(model, messages, **kwargs):
        return None

    assert await thinking.select_lenses("Hi", "", none_query, "router-model") == []

    async def failing_query(model, messages, **kwargs):
        raise RuntimeError("boom")

    assert await thinking.select_lenses("Hi", "", failing_query, "router-model") == []


@pytest.mark.anyio
async def test_council_multi_lens_stage1_and_stage3(monkeypatch, tmp_path):
    from backend import council

    _write_skill(tmp_path, "model-router", "Route.", "# Router")
    _write_skill(tmp_path, "first-principles", "Basics.", "# First Principles\nStep 1.")
    _write_skill(tmp_path, "pre-mortem", "Failures.", "# Pre-Mortem\nStep 1.")
    router_body, skills = thinking.load_skills(tmp_path)
    monkeypatch.setattr(thinking, "ENABLED", True)
    monkeypatch.setattr(thinking, "ROUTER_BODY", router_body)
    monkeypatch.setattr(thinking, "SKILLS_MAP", skills)
    monkeypatch.setattr(council, "COUNCIL_MODELS", ["m1", "m2", "m3"])
    monkeypatch.setattr(council, "CHAIRMAN_MODEL", "chair")

    async def fake_select(query, hist, qfn, model, max_lenses=3):
        return ["first-principles", "pre-mortem"]

    monkeypatch.setattr(thinking, "select_lenses", fake_select)

    captured_s1 = {}

    async def fake_parallel(models, messages, **kwargs):
        captured_s1["models"] = models
        captured_s1["per_model_thinking"] = kwargs.get("per_model_thinking")
        if "rank" in messages[0]["content"].lower():
            return {m: {"content": "FINAL RANKING:\n1. Response A"} for m in models}
        return {m: {"content": f"answer from {m}"} for m in models}

    captured_s3 = {}

    async def fake_single(model, messages, **kwargs):
        captured_s3["thinking_prompt"] = kwargs.get("thinking_prompt")
        captured_s3["prompt"] = messages[0]["content"]
        return {"content": "final synthesis", "diagrams": []}

    monkeypatch.setattr(council, "query_models_parallel", fake_parallel)
    monkeypatch.setattr(council, "query_model", fake_single)

    s1, s2, s3, meta = await council.run_full_council("How should we design this?")

    assert captured_s1["per_model_thinking"] is not None or len(s1) == 3
    assert [r["thinking_skill"] for r in s1] == ["first-principles", "pre-mortem", "first-principles"]
    assert "first-principles" in captured_s3["thinking_prompt"]
    assert "pre-mortem" in captured_s3["thinking_prompt"]
    assert "(Lens: first-principles)" in captured_s3["prompt"]
    assert meta["thinking_skills"] == {
        "selected": ["first-principles", "pre-mortem"],
        "assignments": {"m1": "first-principles", "m2": "pre-mortem", "m3": "first-principles"},
    }
