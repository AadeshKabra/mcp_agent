"""Minimal MCP JSON-RPC (stdio, Content-Length framing) client for subprocess servers."""

from __future__ import annotations

import json
import subprocess
import threading
from typing import Any

_JSONRPC = "2.0"


def _drain_stderr(stream: Any) -> None:
    try:
        for _ in iter(stream.readline, b""):
            pass
    except Exception:
        pass


class MCPStdioClient:
    def __init__(
        self,
        args: list[str],
        *,
        env: dict[str, str] | None = None,
        cwd: str | None = None,
    ) -> None:
        creationflags = 0
        if hasattr(subprocess, "CREATE_NO_WINDOW"):
            creationflags = subprocess.CREATE_NO_WINDOW  # type: ignore[attr-defined]
        self._proc = subprocess.Popen(
            args,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            cwd=cwd,
            bufsize=0,
            creationflags=creationflags,
        )
        assert self._proc.stdin and self._proc.stdout
        self._stdin = self._proc.stdin
        self._stdout = self._proc.stdout
        t = threading.Thread(target=_drain_stderr, args=(self._proc.stderr,), daemon=True)
        t.start()
        self._next_id = 1

    def close(self) -> None:
        if self._proc.poll() is None:
            self._proc.terminate()
            try:
                self._proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self._proc.kill()
        for stream in (self._proc.stdin, self._proc.stdout, self._proc.stderr):
            if stream:
                try:
                    stream.close()
                except Exception:
                    pass

    def __enter__(self) -> MCPStdioClient:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def _write(self, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        header = f"Content-Length: {len(body)}\r\n\r\n".encode("ascii")
        self._stdin.write(header + body)
        self._stdin.flush()

    def _read_one(self) -> dict[str, Any]:
        headers: dict[str, str] = {}
        while True:
            line = self._stdout.readline()
            if not line:
                raise EOFError("MCP stdout closed")
            if line in (b"\r\n", b"\n"):
                break
            if b":" in line:
                k, v = line.split(b":", 1)
                headers[k.decode("ascii").strip().lower()] = v.decode("ascii").strip()
        length = int(headers["content-length"])
        buf = b""
        while len(buf) < length:
            chunk = self._stdout.read(length - len(buf))
            if not chunk:
                raise EOFError("short read from MCP")
            buf += chunk
        return json.loads(buf.decode("utf-8"))

    def _read_response(self, req_id: int) -> dict[str, Any]:
        while True:
            res = self._read_one()
            if res.get("method"):
                continue
            if res.get("id") == req_id:
                return res
            if res.get("id") is not None:
                raise RuntimeError(f"Unexpected MCP message id: {res}")

    def initialize(self) -> dict[str, Any]:
        req_id = self._next_id
        self._next_id += 1
        self._write(
            {
                "jsonrpc": _JSONRPC,
                "id": req_id,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "DevProfile", "version": "1.0.0"},
                },
            }
        )
        res = self._read_response(req_id)
        if "error" in res:
            raise RuntimeError(res["error"])
        self._write({"jsonrpc": _JSONRPC, "method": "notifications/initialized", "params": {}})
        return res.get("result") or {}

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        req_id = self._next_id
        self._next_id += 1
        self._write(
            {
                "jsonrpc": _JSONRPC,
                "id": req_id,
                "method": "tools/call",
                "params": {"name": name, "arguments": arguments or {}},
            }
        )
        res = self._read_response(req_id)
        if "error" in res:
            raise RuntimeError(res["error"])
        return res.get("result") or {}
