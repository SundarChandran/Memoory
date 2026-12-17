"""Talk to a Memoory agent from the command line, like another agent would.

    python -m app.agents.cli --token mem_... "Is my fridge compressor still covered?"
    python -m app.agents.cli --token mem_... --file bill.pdf "What cover do I get?"
    python -m app.agents.cli --url https://memoory.duckdns.org/api/a2a/bill-reader --token mem_... --file bill.pdf

It discovers the agent from its Agent Card, shows the card's skills, sends one
message and prints the reply (text, then the JSON data).
"""
import argparse
import asyncio
import json
import mimetypes
from pathlib import Path

import httpx
from a2a.client import A2ACardResolver, ClientConfig, create_client
from a2a.helpers.proto_helpers import get_data_parts, get_text_parts, new_message, new_raw_part, new_text_part
from a2a.types import Role, SendMessageRequest

DEFAULT_URL = "https://memoory.duckdns.org/api/a2a/advisor"


async def main(url: str, token: str, text: str, files: list[str]) -> None:
    """Discover the agent, send one message, print the reply."""
    async with httpx.AsyncClient(headers={"Authorization": f"Bearer {token}"}, timeout=300) as http:
        card = await A2ACardResolver(http, url).get_agent_card()
        print(f"Agent: {card.name}\n  {card.description}")
        for skill in card.skills:
            print(f"  skill: {skill.name}: {skill.description}")
        parts = [new_raw_part(Path(f).read_bytes(), filename=Path(f).name,
                              media_type=mimetypes.guess_type(f)[0] or "") for f in files]
        if text:
            parts.append(new_text_part(text))
        client = await create_client(card, client_config=ClientConfig(httpx_client=http, streaming=False))
        async for response in client.send_message(
                SendMessageRequest(message=new_message(parts, role=Role.ROLE_USER))):
            reply = list(response.message.parts)
            print("\n" + "\n".join(get_text_parts(reply)))
            for data in get_data_parts(reply):
                print("\n" + json.dumps(data, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Send one message to a Memoory A2A agent.")
    parser.add_argument("text", nargs="?", default="", help="The question or instruction.")
    parser.add_argument("--url", default=DEFAULT_URL, help=f"Agent URL (default: {DEFAULT_URL}).")
    parser.add_argument("--token", required=True, help="A personal access token (Connect AI in the app).")
    parser.add_argument("--file", action="append", default=[], help="A bill to send (repeatable).")
    args = parser.parse_args()
    asyncio.run(main(args.url, args.token, args.text, args.file))
