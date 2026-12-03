"""MCP stdio server exposing one tool, `llm-council`.

stdout carries JSON-RPC; backend error prints go to stderr.
"""
from mcp.server.fastmcp import FastMCP

from . import council

mcp = FastMCP("llm-council")

BRIEF = """Answer the following question/problem/topic as a decision brief in Markdown with exactly these sections:
## Options considered
(every realistic option / approach / technique, one short description each)
## Pros and cons
(for each option: Pros and Cons bullets)
## Final recommendation
(one clear pick, with the reasoning and when to choose differently)

Question/problem/topic: """


async def run_council(question: str) -> str:
    question = (question or "").strip()
    if not question:
        raise ValueError("question must be a non-empty string")
    _, _, final, _ = await council.run_full_council(BRIEF + question, draw=False)
    text = (final.get("response") or "").strip()
    if final.get("model") == "error" or final.get("error") or not text:
        raise RuntimeError(text or "Council returned an empty response")
    return text


@mcp.tool(name="llm-council")
async def llm_council(question: str) -> str:
    """Ask a council of LLMs. Returns the options/approaches/techniques considered, pros and cons of each, and a final recommendation.

    question: the question, problem or topic to deliberate on.
    """
    return await run_council(question)


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
