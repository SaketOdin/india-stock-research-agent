"""Optional MCP server exposing the same research tools (stdio transport).

    pip install -e ".[mcp]"
    python -m app.mcp_server

Any MCP client (e.g. Claude Desktop / Claude Code) can then call get_quote,
compute_metrics, compare_peers ... with the same validation, caching and SAMPLE
labelling as the agent. Results are returned as JSON text.
"""

from __future__ import annotations

from typing import Any

from app.config import get_settings
from app.container import build_container
from app.domain import DISCLAIMER
from app.tools import SPECS, ToolRegistry


def build_server(registry: ToolRegistry | None = None) -> Any:
    from mcp.server.mcpserver import MCPServer  # optional dependency (mcp>=2)

    tools = registry or build_container(get_settings()).tools
    server = MCPServer(
        name="india-stock-research",
        instructions="Factual data and deterministic metrics for NSE companies. Not investment advice. "
        + DISCLAIMER,
    )

    def register(name: str, description: str, takes_list: bool) -> None:
        if takes_list:
            async def peers_tool(tickers: list[str]) -> dict[str, Any]:
                outcome = await tools.execute(name, {"tickers": tickers})
                return {"is_error": outcome.is_error, "result": outcome.payload}

            server.tool(name=name, description=description)(peers_tool)
        else:
            async def ticker_tool(ticker: str) -> dict[str, Any]:
                outcome = await tools.execute(name, {"ticker": ticker})
                return {"is_error": outcome.is_error, "result": outcome.payload}

            server.tool(name=name, description=description)(ticker_tool)

    for spec in SPECS:
        register(spec.name, spec.description, takes_list=spec.name == "compare_peers")
    return server


if __name__ == "__main__":
    build_server().run()
