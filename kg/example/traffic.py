"""Plays three agents asking the ragnar MCP server about Online Boutique, so kg has something to show.

Each call is a real MCP call with that agent's token: the server answers, publishes where it read on NATS,
and kg blinks those places and records the call in activity.db.

    uv run python kg/example/traffic.py                 # 3 minutes
    uv run python kg/example/traffic.py --minutes 10 --pause 1.5
"""

from __future__ import annotations

import argparse
import asyncio
import random
import sys
import time
from pathlib import Path

from ragnar.ops import mcp_client

WORK = Path(__file__).resolve().parent / "work"
AGENTS = {"claude": ("DEMO_TOKEN_CLAUDE", 5), "codex": ("DEMO_TOKEN_CODEX", 3), "cursor": ("DEMO_TOKEN_CURSOR", 2)}
QUESTIONS = [
    "how is the shopping cart stored in redis", "where are prices converted between currencies",
    "how does checkout place an order", "how is the credit card validated before charging",
    "send the order confirmation email", "search products in the catalog", "how is the shipping cost quoted",
    "recommend products related to the cart", "serve contextual ads for a category", "render the cart page in the frontend",
    "health check of the grpc server", "load the product catalog from json", "tracing and profiling setup",
]
SYMBOLS = ["PlaceOrder", "AddItemAsync", "GetCart", "Convert", "GetQuote", "ShipOrder", "ListRecommendations",
           "SearchProducts", "GetProduct", "Charge", "SendOrderConfirmation", "GetAds", "EmptyCart", "addToCartHandler"]
TRACES = [("PlaceOrder", "Charge"), ("placeOrderHandler", "PlaceOrder"), ("PlaceOrder", "SendOrderConfirmation"),
          ("viewCartHandler", "GetCart")]


def env() -> dict[str, str]:
    path = WORK / ".env"
    if not path.exists():
        sys.exit("kg/example/work/.env not found: run kg/example/up.sh first")
    lines = path.read_text(encoding="utf-8").splitlines()
    return dict(line.split("=", 1) for line in lines if "=" in line and not line.startswith("#"))


def call() -> tuple[str, dict]:
    tool = random.choices(["search_code", "find_symbol", "find_references", "trace_flow", "call_graph"], [5, 3, 2, 1, 1])[0]
    if tool == "search_code":
        return tool, {"query": random.choice(QUESTIONS)}
    if tool == "trace_flow":
        a, b = random.choice(TRACES)
        return tool, {"source": a, "target": b}
    if tool == "call_graph":
        return tool, {"name": random.choice(SYMBOLS), "direction": random.choice(["callees", "callers"])}
    return tool, {"name": random.choice(SYMBOLS)}


async def agent(name: str, token: str, url: str, until: float, pause: float) -> int:
    n = 0
    async with mcp_client(url, token) as c:
        while time.time() < until:
            tool, args = call()
            try:
                await c.call_tool(tool, args)
                n += 1
                print(f"{time.strftime('%H:%M:%S')} {name:7} {tool:16} {args}", flush=True)
            except Exception as exc:  # noqa: BLE001 - a demo keeps going
                print(f"{name}: {tool} failed: {exc}", file=sys.stderr, flush=True)
            await asyncio.sleep(random.uniform(pause * .5, pause * 2.5))
    return n


async def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--url", default="http://127.0.0.1:18080/mcp")
    p.add_argument("--minutes", type=float, default=3)
    p.add_argument("--pause", type=float, default=2.5, help="average seconds between the calls of one agent")
    args = p.parse_args()
    e = env()
    until = time.time() + args.minutes * 60
    counts = await asyncio.gather(*(agent(name, e[var], args.url, until, args.pause * 10 / weight)
                                    for name, (var, weight) in AGENTS.items()))
    print(f"{sum(counts)} calls")


if __name__ == "__main__":
    asyncio.run(main())
