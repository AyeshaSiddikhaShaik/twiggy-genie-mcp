from __future__ import annotations

import argparse
import asyncio

from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamablehttp_client


async def verify(url: str, token: str) -> None:
    async with streamablehttp_client(
        url,
        headers={"Authorization": f"Bearer {token}"},
    ) as (read, write, get_session_id):
        async with ClientSession(read, write) as session:
            initialized = await session.initialize()
            tools = await session.list_tools()
            result = await session.call_tool("search_restaurants", {})

            print(f"Protocol: {initialized.protocolVersion}")
            print(f"Tools: {len(tools.tools)}")
            print(f"Search call error: {result.isError}")
            print(f"Session ID: {get_session_id() or 'none'}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://localhost:8000/mcp")
    parser.add_argument("--token", required=True)
    args = parser.parse_args()
    asyncio.run(verify(args.url, args.token))


if __name__ == "__main__":
    main()
