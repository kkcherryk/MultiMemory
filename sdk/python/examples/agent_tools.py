"""MultiMemory as the memory of your own agent: two tools, remember and recall.

Run it against a running MultiMemory (docker compose up) with a key that can teach:

    $env:MULTIMEMORY_API_KEY = "mmk_..."
    python sdk/python/examples/agent_tools.py

The plain functions work with any agent framework. At the end they are wrapped as LangChain tools,
if langchain-core is installed (pip install langchain-core).
"""

from multimemory import Client, MultiMemoryError

memory = Client()


def remember(text: str, source: str = "user_chat") -> str:
    """Store what the user said (source user_chat) or what a tool reported (system_log or api)."""
    try:
        facts = memory.add(text, source_type=source, source_name="my-agent")
    except MultiMemoryError as error:
        return f"Could not remember that: {error}"
    return "; ".join(f"{f['action']}: {f['explanation']}" for f in facts) or "Nothing to remember."


def recall(question: str) -> str:
    """Ask the memory before answering from it. The answer cites its facts and says what was true
    before; repeat only what it says."""
    try:
        answer = memory.query(question)
    except MultiMemoryError as error:
        return f"The memory cannot answer now: {error}"
    return str(answer["text"])


if __name__ == "__main__":
    print(remember("Server A uses Python 3.10", source="document"))
    print(remember("Server A was migrated to Python 3.12 on 14 November", source="system_log"))
    print(recall("Which Python does Server A use?"))

    try:
        from langchain_core.tools import tool
    except ImportError:
        print("Install langchain-core to get the same two functions as LangChain tools.")
    else:
        tools = [tool(remember), tool(recall)]
        print("LangChain tools ready:", [t.name for t in tools])
        # Give `tools` to your agent, for example: create_react_agent(model, tools)
