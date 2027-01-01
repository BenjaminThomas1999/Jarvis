"""The only interactive login is an explicit local --coros-login."""

import asyncio
import json
import os
import webbrowser
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
from mcp import ClientSession
from mcp.client.auth import OAuthClientProvider
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.auth import OAuthClientInformationFull, OAuthClientMetadata, OAuthToken

URL = os.getenv("COROS_MCP_URL", "https://mcpeu.coros.com/mcp")
DIR = Path.home() / ".config/jarvis/coros"
PORT = 18765
READ = {"querySportRecords", "queryActivitySummary", "queryEvoLab"}


class Store:
    def save(self, name, obj):
        DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = DIR / name
        with os.fdopen(
            os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w"
        ) as f:
            f.write(obj.model_dump_json(exclude_none=True))

    async def get_tokens(self):
        if (DIR / "tokens").exists():
            return OAuthToken.model_validate_json((DIR / "tokens").read_text())

    async def get_client_info(self):
        if (DIR / "client").exists():
            return OAuthClientInformationFull.model_validate_json(
                (DIR / "client").read_text()
            )

    async def set_tokens(self, tokens):
        self.save("tokens", tokens)

    async def set_client_info(self, client_info):
        self.save("client", client_info)


@asynccontextmanager
async def connect(login=False):
    result = asyncio.get_running_loop().create_future()

    async def handle(reader, writer):
        line = (await reader.readline()).decode().split()
        url = urlsplit(line[1])
        params = parse_qs(url.query)
        if url.path == "/callback" and not result.done():
            result.set_result(
                (params.get("code", [""])[0], params.get("state", [None])[0])
            )
        writer.write(
            b"HTTP/1.0 200 OK\r\nContent-Type: text/plain\r\n\r\nReturn to the Jarvis terminal to check the result."
        )
        await writer.drain()
        writer.close()

    async def redirect(url):
        if not login:
            raise RuntimeError("Run jarvis --coros-login")
        if not webbrowser.open(url):
            print("Open locally:", url)

    async def callback():
        return await asyncio.wait_for(result, 180)

    auth = OAuthClientProvider(
        URL,
        OAuthClientMetadata(
            client_name="Jarvis Local",
            redirect_uris=[f"http://127.0.0.1:{PORT}/callback"],
            grant_types=["authorization_code", "refresh_token"],
            response_types=["code"],
            token_endpoint_auth_method="none",
            scope="mcp.tools offline_access",
        ),
        Store(),
        redirect,
        callback,
    )
    listener = await asyncio.start_server(handle, "127.0.0.1", PORT) if login else None
    try:
        async with httpx.AsyncClient(
            auth=auth, follow_redirects=True, timeout=40
        ) as client:
            async with streamable_http_client(URL, http_client=client) as (rx, tx, _):
                async with ClientSession(rx, tx) as session:
                    await session.initialize()
                    names = {t.name for t in (await session.list_tools()).tools}

                    async def call(name, **args):
                        if name not in READ or name not in names:
                            raise ValueError("COROS read unavailable")
                        r = await session.call_tool(name, args)
                        if r.isError:
                            return ""
                        return "\n".join(
                            c.text for c in r.content if c.type == "text"
                        ) or json.dumps(r.structuredContent)

                    yield call, names
    finally:
        if listener:
            listener.close()


async def authorise():
    async with connect(True) as (_, names):
        print("Available COROS reads:", sorted(names & READ))
        if "querySportRecords" not in names:
            raise RuntimeError("Activity listing missing")
