"""Dump live openGym MCP tool schemas and server instructions to docs/."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any

import httpx2
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from app.config import Settings


async def fetch_tools_and_instructions(url: str, token: str) -> tuple[list[dict[str, Any]], str]:
    """Connect to openGym MCP and return sorted tool schemas plus server instructions."""
    headers = {"Authorization": f"Bearer {token}"}
    async with httpx2.AsyncClient(headers=headers, follow_redirects=True) as http_client:
        async with streamable_http_client(url, http_client=http_client) as (
            read_stream,
            write_stream,
        ):
            async with ClientSession(read_stream, write_stream) as session:
                init_result = await session.initialize()
                tools_result = await session.list_tools()

    tools_payload = [
        tool.model_dump(mode="json", by_alias=True, exclude_none=True)
        for tool in sorted(tools_result.tools, key=lambda t: t.name)
    ]
    return tools_payload, (init_result.instructions or "").strip()


def write_dump_files(
    docs_dir: Path,
    tools_payload: list[dict[str, Any]],
    instructions: str,
) -> None:
    """Write dumped tool schemas and instructions into docs_dir."""
    docs_dir.mkdir(parents=True, exist_ok=True)
    (docs_dir / "opengym-tools.json").write_text(
        json.dumps(tools_payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    (docs_dir / "opengym-instructions.txt").write_text(
        instructions + "\n",
        encoding="utf-8",
    )


def main() -> None:
    """CLI entrypoint: dump openGym MCP tools into the target docs directory."""
    docs_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("/docs")
    settings = Settings()  # type: ignore[call-arg]
    token = settings.opengym_token.get_secret_value().strip()
    if not token:
        raise SystemExit("ERROR: OPENGYM_TOKEN is not set.")

    tools_payload, instructions = asyncio.run(
        fetch_tools_and_instructions(settings.opengym_mcp_url, token)
    )
    write_dump_files(docs_dir, tools_payload, instructions)
    print(f"Dumped {len(tools_payload)} tools to {docs_dir / 'opengym-tools.json'}")
    print(f"Instructions saved: {bool(instructions)} ({docs_dir / 'opengym-instructions.txt'})")


if __name__ == "__main__":
    main()
