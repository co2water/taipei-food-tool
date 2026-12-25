"""用官方 SDK 的用戶端實際連線（stdio 與 HTTP）。需要 mcp 套件，不在 unittest discover 範圍。

    uv run python tests/mcp_smoke.py <restaurants.json 的路徑或網址>
"""
import asyncio
import os
import socket
import subprocess
import sys
import time

from mcp import Client, StdioServerParameters
from mcp.client.stdio import stdio_client

SERVER = [sys.executable, "-m", "taipei_food_mcp.server"]


async def exercise(target, label):
    async with Client(target) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
        assert set(tools) == {"search_restaurants", "get_restaurant", "search_food_posts", "list_options",
                              "recommend_restaurants"}, tools
        assert all(t.annotations.read_only_hint and t.description for t in tools.values())
        options = (await client.call_tool("list_options", {})).structured_content
        found = (await client.call_tool("search_restaurants", {"limit": 3})).structured_content
        shop = (await client.call_tool("get_restaurant",
                                       {"restaurant_id": found["restaurants"][0]["id"]})).structured_content
        posts = (await client.call_tool("search_food_posts", {"limit": 2})).structured_content
        picks = (await client.call_tool("recommend_restaurants", {"district": "大安區"}))
        if picks.is_error:  # 範例資料沒有各區推薦
            assert "search_restaurants" in picks.content[0].text, picks
        else:
            assert 1 <= len(picks.structured_content["recommendations"][0]["restaurants"]) <= 10, picks
        bad = await client.call_tool("search_restaurants", {"district": "澎湖"})  # 不在涵蓋範圍
        assert bad.is_error and "台北市" in bad.content[0].text, bad
        assert shop["restaurant"]["google_maps"] and "total" in posts
        print(f"{label} ok：{options['restaurants']} 家、{posts['total']} 篇，第一家 {shop['restaurant']['name']}")


async def main():
    env = {**os.environ, "TAIPEI_FOOD_DATA": sys.argv[1], "PYTHONUTF8": "1"}
    await exercise(stdio_client(StdioServerParameters(command=SERVER[0], args=SERVER[1:], env=env)), "stdio")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    process = subprocess.Popen([*SERVER, "--http", "--port", str(port)], env=env, stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):
            with socket.socket() as s:
                if s.connect_ex(("127.0.0.1", port)) == 0:
                    break
            time.sleep(0.2)
        await exercise(f"http://127.0.0.1:{port}/mcp", "http")
    finally:
        process.terminate()
        process.wait()


asyncio.run(main())
