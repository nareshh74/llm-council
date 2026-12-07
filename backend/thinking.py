"""cc-thinking-skills: dynamic routing and multi-lens reasoning for the LLM Council."""

from dataclasses import dataclass
import os
import re
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

ENABLED = os.getenv("THINKING_SKILLS", "1") != "0"
_FRONTMATTER_RE = re.compile(r"\A---\r?\n.*?\r?\n---\r?\n*", re.S)


@dataclass(frozen=True)
class ThinkingSkill:
    slug: str
    description: str
    body: str


def resolve_skills_dir() -> Path:
    """Resolve the cc-thinking-skills directory, preferring THINKING_SKILLS_DIR, then ~/.agents/skills, then hermes."""
    env_dir = os.getenv("THINKING_SKILLS_DIR")
    if env_dir:
        return Path(env_dir)
    for candidate in (Path.home() / ".agents/skills", Path.home() / "AppData/Local/hermes/skills"):
        if any(candidate.glob("thinking-*/SKILL.md")):
            return candidate
    return Path.home() / ".agents/skills"


SKILLS = resolve_skills_dir()


def load_skills(skills_dir: Optional[Path] = None) -> Tuple[str, Dict[str, ThinkingSkill]]:
    """Load thinking-*/SKILL.md files, separating model-router from leaf thinking skills."""
    root = skills_dir or SKILLS
    router_body = ""
    skills: Dict[str, ThinkingSkill] = {}
    if not root.is_dir():
        return router_body, skills

    for f in sorted(root.glob("thinking-*/SKILL.md")):
        slug = f.parent.name[len("thinking-"):]
        text = f.read_text(encoding="utf-8", errors="replace").strip()
        m = re.search(r"^description:\s*(.+)$", text, re.M)
        desc = m.group(1).strip().strip("'\"") if m else ""
        body = _FRONTMATTER_RE.sub("", text, count=1).strip()
        if slug == "model-router":
            router_body = body
        elif desc or body:
            skills[slug] = ThinkingSkill(slug=slug, description=desc, body=body)
    return router_body, skills


def _build_catalog(skills: Dict[str, ThinkingSkill]) -> str:
    if not skills:
        return ""
    lines = [f"- {s.slug}: {s.description}" for s in skills.values() if s.description]
    if not lines:
        return ""
    return (
        "You have these structured thinking skills. Silently pick the one or two that fit the "
        "question and apply them in your reasoning; do not list them.\n" + "\n".join(lines)
    )


def parse_router_output(text: str, valid_slugs: Iterable[str], max_lenses: int = 3) -> List[str]:
    """Extract ordered, deduplicated valid skill slugs from thinking-model-router output."""
    if not text:
        return []
    if re.search(r"^\s*outcome:\s*NONE\b", text, re.M | re.I):
        return []
    valid = set(valid_slugs)
    selected: List[str] = []
    for raw in re.findall(r"^\s*(?:-\s*)?id:\s*([a-z0-9-]+)\s*$", text, re.M | re.I):
        slug = raw.strip().lower()
        if slug == "none":
            return []
        if slug.startswith("thinking-"):
            slug = slug[len("thinking-"):]
        if slug in valid and slug not in selected:
            selected.append(slug)
            if len(selected) >= max_lenses:
                break
    return selected


def assign_lenses(models: List[str], slugs: List[str]) -> Dict[str, str]:
    """Distribute selected thinking lenses round-robin across council models."""
    if not slugs:
        return {}
    return {model: slugs[i % len(slugs)] for i, model in enumerate(models)}


def format_lens_prompt(slug: str, skills: Optional[Dict[str, ThinkingSkill]] = None) -> str:
    """Build a Stage 1 system prompt instructing a council member to reason through its assigned lens."""
    catalog = skills if skills is not None else SKILLS_MAP
    skill = catalog.get(slug)
    if not skill:
        return PROMPT
    return (
        f"Your assigned structured thinking lens for this council deliberation is `{skill.slug}`.\n"
        f"Apply its procedure rigorously to analyze the user's question from this distinct perspective, "
        f"and surface insights other lenses might miss.\n\n"
        f"<thinking_skill name=\"{skill.slug}\">\n{skill.body}\n</thinking_skill>"
    )


def format_chairman_prompt(slugs: List[str], skills: Optional[Dict[str, ThinkingSkill]] = None) -> str:
    """Build a Stage 3 system prompt giving the Chairman the active thinking lenses for synthesis."""
    catalog = skills if skills is not None else SKILLS_MAP
    blocks = [
        f"<thinking_skill name=\"{catalog[s].slug}\">\n{catalog[s].body}\n</thinking_skill>"
        for s in slugs
        if s in catalog
    ]
    if not blocks:
        return PROMPT
    return (
        "The council members analyzed this question through the following complementary thinking lenses. "
        "Synthesize their strongest insights, resolve tensions across lenses, and preserve key caveats.\n\n"
        + "\n\n".join(blocks)
    )


async def select_lenses(
    query: str,
    history_text: str,
    query_fn,
    model: str,
    max_lenses: int = 3,
) -> List[str]:
    """Use thinking-model-router to choose 0-3 complementary thinking skills for a query."""
    if not ENABLED or not ROUTER_BODY or not SKILLS_MAP or not query.strip():
        return []
    catalog = "\n".join(f"- {s.slug}: {s.description}" for s in SKILLS_MAP.values() if s.description)
    prompt = (
        f"{ROUTER_BODY}\n\n"
        f"Council multi-lens override: You are routing for a multi-model council. Prefer 2 to 3 "
        f"distinct, complementary skills so different council members analyze the problem from "
        f"different angles; return NONE only for trivial greetings or pure syntax lookups.\n\n"
        f"Available thinking skills (use these exact slugs):\n{catalog}\n\n"
        f"{history_text}Question to route:\n{query}\n\n"
        "Output ONLY the router Output block (outcome and routes with id: <slug> or NONE)."
    )
    try:
        response = await query_fn(
            model,
            [{"role": "user", "content": prompt}],
            timeout=120.0,
            thinking_prompt="",
        )
    except Exception:
        return []
    content = (response or {}).get("content") or ""
    return parse_router_output(content, SKILLS_MAP.keys(), max_lenses=max_lenses)


try:
    if ENABLED:
        ROUTER_BODY, SKILLS_MAP = load_skills(SKILLS)
        PROMPT = _build_catalog(SKILLS_MAP)
    else:
        ROUTER_BODY, SKILLS_MAP, PROMPT = "", {}, ""
except Exception:
    ROUTER_BODY, SKILLS_MAP, PROMPT = "", {}, ""
