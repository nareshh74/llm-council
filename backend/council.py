"""3-stage LLM Council orchestration."""

import re

from typing import List, Dict, Any, Optional, Tuple
from .openrouter import query_models_parallel, query_model
from .config import COUNCIL_MODELS, CHAIRMAN_MODEL
from . import thinking


DIAGRAM_REF = re.compile(r"!\[([^\]]*)\]\(diagram:([0-9a-zA-Z]+)\)")


def attach_diagrams(text: str, drawn: List[str]) -> str:
    """Keep only references to diagrams that were really drawn, and add any drawn diagram the model forgot to place."""
    used = set()

    def fix(m):
        if m.group(2) in drawn and m.group(2) not in used:
            used.add(m.group(2))
            return m.group(0)
        return ""

    text = DIAGRAM_REF.sub(fix, text)
    for did in drawn:
        if did not in used:
            text += f"\n\n![Diagram](diagram:{did})"
    return text


MAX_HISTORY_TURNS = 10


def history_messages(history: List[Dict[str, Any]]) -> List[Dict[str, str]]:
    """Earlier turns as chat messages: each user question, and the chairman's answer as the assistant reply."""
    out = []
    for m in history[-2 * MAX_HISTORY_TURNS:]:
        if m["role"] == "user":
            out.append({"role": "user", "content": m["content"]})
        elif (m.get("stage3") or {}).get("response"):
            out.append({"role": "assistant", "content": m["stage3"]["response"]})
    return out


def history_text(history: List[Dict[str, Any]]) -> str:
    """The same turns as one text block for the stage 2 and stage 3 prompts."""
    turns = history_messages(history)
    if not turns:
        return ""
    lines = [f"{'User' if t['role'] == 'user' else 'Council'}: {t['content']}" for t in turns]
    return "Conversation so far:\n" + "\n\n".join(lines) + "\n\n"


async def plan_lenses(user_query: str, history: List[Dict[str, Any]] = ()) -> Dict[str, Any]:
    """Select complementary thinking-skill lenses for the query and assign them across council models."""
    selected = await thinking.select_lenses(user_query, history_text(history), query_model, CHAIRMAN_MODEL)
    assignments = thinking.assign_lenses(COUNCIL_MODELS, selected)
    return {"selected": selected, "assignments": assignments}


async def stage1_collect_responses(
    user_query: str,
    history: List[Dict[str, Any]] = (),
    lenses: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    """
    Stage 1: Collect individual responses from all council models.

    Args:
        user_query: The user's question

    Returns:
        List of dicts with 'model', 'response', and optional 'thinking_skill' keys
    """
    if lenses is None:
        lenses = await plan_lenses(user_query, history)
    assignments = lenses.get("assignments") or {}
    per_model_thinking = (
        {m: thinking.format_lens_prompt(slug) for m, slug in assignments.items()}
        if assignments
        else None
    )

    messages = history_messages(history) + [{"role": "user", "content": user_query}]

    # Query all models in parallel
    responses = await query_models_parallel(
        COUNCIL_MODELS,
        messages,
        use_tools=True,
        style=True,
        per_model_thinking=per_model_thinking,
    )

    # Format results
    stage1_results = []
    for model, response in responses.items():
        if response is not None:  # Only include successful responses
            item = {
                "model": model,
                "response": response.get('content', '')
            }
            if model in assignments:
                item["thinking_skill"] = assignments[model]
            stage1_results.append(item)

    return stage1_results


async def stage2_collect_rankings(
    user_query: str,
    stage1_results: List[Dict[str, Any]],
    history: List[Dict[str, Any]] = ()
) -> Tuple[List[Dict[str, Any]], Dict[str, str]]:
    """
    Stage 2: Each model ranks the anonymized responses.

    Args:
        user_query: The original user query
        stage1_results: Results from Stage 1

    Returns:
        Tuple of (rankings list, label_to_model mapping)
    """
    # Create anonymized labels for responses (Response A, Response B, etc.)
    labels = [chr(65 + i) for i in range(len(stage1_results))]  # A, B, C, ...

    # Create mapping from label to model name
    label_to_model = {
        f"Response {label}": result['model']
        for label, result in zip(labels, stage1_results)
    }

    # Build the ranking prompt
    responses_text = "\n\n".join([
        f"Response {label}:\n{result['response']}"
        for label, result in zip(labels, stage1_results)
    ])

    ranking_prompt = f"""You are evaluating different responses to the following question:

{history_text(history)}Question: {user_query}

Here are the responses from different models (anonymized):

{responses_text}

Your task:
1. First, evaluate each response individually. For each response, explain what it does well and what it does poorly.
2. Then, at the very end of your response, provide a final ranking.

IMPORTANT: Your final ranking MUST be formatted EXACTLY as follows:
- Start with the line "FINAL RANKING:" (all caps, with colon)
- Then list the responses from best to worst as a numbered list
- Each line should be: number, period, space, then ONLY the response label (e.g., "1. Response A")
- Do not add any other text or explanations in the ranking section

Example of the correct format for your ENTIRE response:

Response A provides good detail on X but misses Y...
Response B is accurate but lacks depth on Z...
Response C offers the most comprehensive answer...

FINAL RANKING:
1. Response C
2. Response A
3. Response B

Now provide your evaluation and ranking:"""

    messages = [{"role": "user", "content": ranking_prompt}]

    # Get rankings from all council models in parallel
    responses = await query_models_parallel(COUNCIL_MODELS, messages)

    # Format results
    stage2_results = []
    for model, response in responses.items():
        if response is not None:
            full_text = response.get('content', '')
            parsed = parse_ranking_from_text(full_text)
            stage2_results.append({
                "model": model,
                "ranking": full_text,
                "parsed_ranking": parsed
            })

    return stage2_results, label_to_model


async def stage3_synthesize_final(
    user_query: str,
    stage1_results: List[Dict[str, Any]],
    stage2_results: List[Dict[str, Any]],
    history: List[Dict[str, Any]] = (),
    draw: bool = True,
    selected_lenses: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """
    Stage 3: Chairman synthesizes final response.

    Args:
        user_query: The original user query
        stage1_results: Individual model responses from Stage 1
        stage2_results: Rankings from Stage 2

    Returns:
        Dict with 'model' and 'response' keys
    """
    if selected_lenses is None:
        selected_lenses = list(dict.fromkeys(
            r["thinking_skill"] for r in stage1_results if r.get("thinking_skill")
        ))

    # Build comprehensive context for chairman
    stage1_text = "\n\n".join([
        f"Model: {result['model']}"
        + (f" (Lens: {result['thinking_skill']})" if result.get("thinking_skill") else "")
        + f"\nResponse: {result['response']}"
        for result in stage1_results
    ])

    stage2_text = "\n\n".join([
        f"Model: {result['model']}\nRanking: {result['ranking']}"
        for result in stage2_results
    ])

    DIAGRAM_HINT = " When an architecture, pipeline or step-by-step flow is easier to grasp as a picture, call draw_diagram once and place ![caption](diagram:ID) in your answer. Do not draw for simple answers:"
    chairman_prompt = f"""You are the Chairman of an LLM Council. Multiple AI models have provided responses to a user's question, and then ranked each other's responses.

{history_text(history)}Original Question: {user_query}

STAGE 1 - Individual Responses:
{stage1_text}

STAGE 2 - Peer Rankings:
{stage2_text}

Your task as Chairman is to synthesize all of this information into a single, comprehensive, accurate answer to the user's original question. Consider:
- The individual responses and their insights
- The peer rankings and what they reveal about response quality
- Any patterns of agreement or disagreement

Provide a clear, well-reasoned final answer that represents the council's collective wisdom. Format it in Markdown.{DIAGRAM_HINT if draw else ''}"""

    messages = [{"role": "user", "content": chairman_prompt}]

    # Query the chairman model
    chair_thinking = thinking.format_chairman_prompt(selected_lenses) if selected_lenses else None
    response = await query_model(CHAIRMAN_MODEL, messages, draw=draw, style=True, thinking_prompt=chair_thinking)

    if response is None:
        # Fallback if chairman fails
        return {
            "model": CHAIRMAN_MODEL,
            "response": "Error: Unable to generate final synthesis.",
            "error": True
        }

    return {
        "model": CHAIRMAN_MODEL,
        "response": attach_diagrams(response.get('content', ''), response.get('diagrams') or []) if draw else response.get('content', '')
    }


def parse_ranking_from_text(ranking_text: str) -> List[str]:
    """
    Parse the FINAL RANKING section from the model's response.

    Args:
        ranking_text: The full text response from the model

    Returns:
        List of response labels in ranked order
    """
    import re

    # Look for "FINAL RANKING:" section
    if "FINAL RANKING:" in ranking_text:
        # Extract everything after "FINAL RANKING:"
        parts = ranking_text.split("FINAL RANKING:")
        if len(parts) >= 2:
            ranking_section = parts[1]
            # Try to extract numbered list format (e.g., "1. Response A")
            # This pattern looks for: number, period, optional space, "Response X"
            numbered_matches = re.findall(r'\d+\.\s*Response [A-Z]', ranking_section)
            if numbered_matches:
                # Extract just the "Response X" part
                return [re.search(r'Response [A-Z]', m).group() for m in numbered_matches]

            # Fallback: Extract all "Response X" patterns in order
            matches = re.findall(r'Response [A-Z]', ranking_section)
            return matches

    # Fallback: try to find any "Response X" patterns in order
    matches = re.findall(r'Response [A-Z]', ranking_text)
    return matches


def calculate_aggregate_rankings(
    stage2_results: List[Dict[str, Any]],
    label_to_model: Dict[str, str]
) -> List[Dict[str, Any]]:
    """
    Calculate aggregate rankings across all models.

    Args:
        stage2_results: Rankings from each model
        label_to_model: Mapping from anonymous labels to model names

    Returns:
        List of dicts with model name and average rank, sorted best to worst
    """
    from collections import defaultdict

    # Track positions for each model
    model_positions = defaultdict(list)

    for ranking in stage2_results:
        ranking_text = ranking['ranking']

        # Parse the ranking from the structured format
        parsed_ranking = parse_ranking_from_text(ranking_text)

        for position, label in enumerate(parsed_ranking, start=1):
            if label in label_to_model:
                model_name = label_to_model[label]
                model_positions[model_name].append(position)

    # Calculate average position for each model
    aggregate = []
    for model, positions in model_positions.items():
        if positions:
            avg_rank = sum(positions) / len(positions)
            aggregate.append({
                "model": model,
                "average_rank": round(avg_rank, 2),
                "rankings_count": len(positions)
            })

    # Sort by average rank (lower is better)
    aggregate.sort(key=lambda x: x['average_rank'])

    return aggregate


def title_from_text(text: str) -> str:
    """A title made of the first words of a message."""
    line = " ".join(text.split())
    return (line[:47] + "...") if len(line) > 50 else (line or "New Conversation")


async def generate_conversation_title(user_query: str) -> str:
    """
    Generate a short title for a conversation based on the first user message.

    Args:
        user_query: The first user message

    Returns:
        A short title (3-5 words)
    """
    title_prompt = f"""Generate a very short title (3-5 words maximum) that summarizes the following question.
The title should be concise and descriptive. Do not use quotes or punctuation in the title.

Question: {user_query}

Title:"""

    messages = [{"role": "user", "content": title_prompt}]

    response = await query_model(CHAIRMAN_MODEL, messages, timeout=30.0)

    title = ((response or {}).get('content') or '').strip()
    if not title:
        return title_from_text(user_query)

    # Clean up the title - remove quotes, limit length
    title = title.strip('"\'')

    # Truncate if too long
    if len(title) > 50:
        title = title[:47] + "..."

    return title


async def run_full_council(user_query: str, history: List[Dict[str, Any]] = (), draw: bool = True) -> Tuple[List, List, Dict, Dict]:
    """
    Run the complete 3-stage council process.

    Args:
        user_query: The user's question

    Returns:
        Tuple of (stage1_results, stage2_results, stage3_result, metadata)
    """
    # Stage 1: Route thinking lenses and collect individual responses
    lenses = await plan_lenses(user_query, history)
    stage1_results = await stage1_collect_responses(user_query, history, lenses=lenses)

    # If no models responded successfully, return error
    if not stage1_results:
        return [], [], {
            "model": "error",
            "response": "All models failed to respond. Please try again."
        }, {}

    # Stage 2: Collect rankings
    stage2_results, label_to_model = await stage2_collect_rankings(user_query, stage1_results, history)

    # Calculate aggregate rankings
    aggregate_rankings = calculate_aggregate_rankings(stage2_results, label_to_model)

    # Stage 3: Synthesize final answer
    stage3_result = await stage3_synthesize_final(
        user_query,
        stage1_results,
        stage2_results,
        history,
        draw=draw,
        selected_lenses=lenses["selected"],
    )

    # Prepare metadata
    metadata = {
        "label_to_model": label_to_model,
        "aggregate_rankings": aggregate_rankings
    }
    if lenses["selected"]:
        metadata["thinking_skills"] = lenses

    return stage1_results, stage2_results, stage3_result, metadata
