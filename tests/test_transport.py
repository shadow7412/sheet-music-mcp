"""Smoke test the public MCP HTTP endpoint (no external networking)."""
import asyncio
import base64
import os
import shutil
from io import BytesIO
import socket
import subprocess
import sys
import unittest

import httpx
from PIL import Image
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from test_score import fixture


class TransportTest(unittest.TestCase):
    def test_streamable_http(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]

        proc = subprocess.Popen(
            [sys.executable, "server.py"],
            env={**os.environ, "PORT": str(port), "SCORE_PNG_DPI": "240"},
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

        async def call():
            # Poll readiness, bound by the test runner's startup deadline.
            async with httpx.AsyncClient(trust_env=False) as client:
                async with asyncio.timeout(20):
                    while True:
                        if proc.poll() is not None:
                            raise RuntimeError("MCP server exited during startup")
                        try:
                            await client.get(f"http://127.0.0.1:{port}/mcp")
                            break
                        except httpx.ConnectError:
                            await asyncio.sleep(0.1)
                async with streamable_http_client(f"http://127.0.0.1:{port}/mcp", http_client=client) as (read, write, _):
                    async with ClientSession(read, write) as session:
                        await session.initialize()
                        tools = {t.name: t for t in (await session.list_tools()).tools}
                        self.assertIn("render_score", tools)
                        uri = tools["render_score"].meta["ui"]["resourceUri"]
                        resources = await session.list_resources()
                        resource = next(r for r in resources.resources if str(r.uri) == uri)
                        self.assertEqual(resource.mimeType, "text/html;profile=mcp-app")
                        bundle = (await session.read_resource(uri)).contents[0]
                        self.assertIn("ui/notifications/tool-result", bundle.text)
                        self.assertIn("data:image/png;base64,", bundle.text)
                        result = await session.call_tool("export_score", {"musicxml": fixture(), "format": "midi"})
                        self.assertFalse(result.isError)
                        self.assertTrue(base64.b64decode(result.content[1].resource.blob).startswith(b"MThd"))
                        # Verify the actual wire response, including the widget
                        # metadata consumed verbatim by the browser image.
                        if shutil.which("lilypond") and shutil.which("musicxml2ly"):
                            for format in ("png", "pdf"):
                                result = await session.call_tool(
                                    "render_score", {"musicxml": fixture(), "format": format}
                                )
                                self.assertFalse(result.isError)
                                preview = result.meta["scorePreview"]
                                image_file = (preview["pages"] or preview["files"])[0]
                                image = Image.open(BytesIO(base64.b64decode(image_file["data"])))
                                self.assertEqual(image.size, (1984, 2806))
                                image.verify()
                                if format == "png":
                                    self.assertEqual(result.content[1].data, image_file["data"])
                                else:
                                    self.assertEqual(result.content[1].resource.blob, preview["files"][0]["data"])


        try:
            asyncio.run(call())
        finally:
            proc.terminate()
            proc.wait(timeout=5)
