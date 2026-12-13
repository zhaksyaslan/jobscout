import asyncio
from fastmcp import Client
from server import mcp

async def main():
    async with Client(mcp) as client:
        tools = await client.list_tools()

        for tool in tools:
            print(tool.name)

        result = await client.call_tool(
            "get_chats",
            {"limit": 5}
        )

        print(result)

asyncio.run(main())
