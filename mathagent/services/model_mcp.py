"""In-process MCP tools with an optional newline-delimited stdio transport."""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from typing import ClassVar, cast

from mathagent.core.contracts import JsonObject, JsonValue
from mathagent.services.control_skills import SKILLS, Skill, build_control
from mathagent.services.sample_skill import SAMPLE_TOOL, build_fit

_VERSION = "2025-06-18"
_INFO = {"name": "mathagent-control", "version": "1.0"}


def _tool(skill: Skill) -> JsonObject:
    properties: JsonObject = {
        name: {
            "type": "number",
            "description": field.label,
            "minimum": field.minimum,
            "maximum": field.maximum,
            "default": field.default,
        }
        for name, field in skill.fields.items()
    }
    return {
        "name": skill.name,
        "description": skill.title + " PID 仿真，未指定值采用示例。" + skill.equation,
        "inputSchema": {"type": "object", "properties": properties, "additionalProperties": False},
    }


class ModelServer:
    def __init__(self, stop: Callable[[], bool] | None = None) -> None:
        self.stop = stop
        self.initialized = False
        self.ready = False

    info: ClassVar[JsonObject] = dict(_INFO)

    def catalog(self) -> list[JsonObject]:
        return [*(_tool(skill) for skill in SKILLS.values()), SAMPLE_TOOL]

    def execute(self, name: str, args: JsonObject) -> str:
        return (
            build_fit(dict(args), self.stop)
            if name == "fit_samples"
            else build_control(SKILLS[name], dict(args))
        )

    def handle(self, request: object) -> JsonObject | None:
        if (
            not isinstance(request, dict)
            or request.get("jsonrpc") != "2.0"
            or not isinstance(request.get("method"), str)
        ):
            return _error(None, -32600, "Invalid Request")
        method = request["method"]
        params = request.get("params", {})
        if "id" not in request:
            if method == "notifications/initialized" and self.initialized:
                self.ready = True
            return None
        uid = request["id"]
        if type(uid) not in (str, int):
            return _error(None, -32600, "Invalid request ID")
        if not isinstance(params, dict):
            return _error(uid, -32602, "Invalid params")
        result: JsonObject = {}
        if method == "initialize" and not self.initialized:
            if (
                not isinstance(params.get("protocolVersion"), str)
                or not isinstance(params.get("capabilities"), dict)
                or not isinstance(params.get("clientInfo"), dict)
            ):
                return _error(uid, -32602, "Invalid initialize parameters")
            self.initialized = True
            result = {
                "protocolVersion": _VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": self.info,
            }
        elif method == "ping":
            result = {}
        elif not self.ready:
            return _error(uid, -32002, "Server not initialized")
        elif method == "tools/list":
            result = {"tools": [*self.catalog()]}
        elif method == "tools/call":
            name, args = params.get("name"), params.get("arguments", {})
            if (
                not isinstance(name, str)
                or not any(item["name"] == name for item in self.catalog())
                or not isinstance(args, dict)
            ):
                return _error(uid, -32602, "Unknown tool or invalid arguments")
            try:
                text = self.execute(name, args)
                failed = False
            except ValueError as error:
                text = str(error)
                failed = True
            result = {"content": [{"type": "text", "text": text}], "isError": failed}
        else:
            return _error(uid, -32601, "Method not found")
        return {"jsonrpc": "2.0", "id": uid, "result": result}


def _error(uid: JsonValue, code: int, message: str) -> JsonObject:
    return {"jsonrpc": "2.0", "id": uid, "error": {"code": code, "message": message}}


class ModelTools:
    """One isolated session per proposal. The assistant can request only these tools."""

    def __init__(self, stop: Callable[[], bool] | None = None) -> None:
        self.server = ModelServer(stop)
        self.connect()

    def connect(self) -> None:
        self.seq = 0
        info = self._request(
            "initialize",
            {"protocolVersion": _VERSION, "capabilities": {}, "clientInfo": dict(_INFO)},
        )
        if info["protocolVersion"] != _VERSION:
            raise ValueError("建模工具协议版本不一致")
        self.server.handle({"jsonrpc": "2.0", "method": "notifications/initialized"})
        self.tools = cast(list[JsonObject], self._request("tools/list", {})["tools"])

    def _request(self, method: str, params: JsonObject) -> JsonObject:
        self.seq += 1
        reply = self.server.handle(
            {"jsonrpc": "2.0", "id": self.seq, "method": method, "params": params}
        )
        if not reply or reply.get("id") != self.seq or not isinstance(reply.get("result"), dict):
            raise ValueError("建模工具或参数无效，请检查技能名称和参数")
        return cast(JsonObject, reply["result"])

    def call(self, name: str, arguments: JsonObject) -> str:
        result = self._request("tools/call", {"name": name, "arguments": arguments})
        content = cast(list[JsonObject], result["content"])
        text = str(content[0]["text"])
        if result["isError"]:
            raise ValueError(text)
        return text


def main() -> None:
    server = ModelServer()
    for line in sys.stdin.buffer:
        try:
            reply = server.handle(json.loads(line.decode("utf-8")))
        except (ValueError, RecursionError):
            reply = _error(None, -32700, "Parse error")
        if reply is not None:
            sys.stdout.buffer.write((json.dumps(reply, ensure_ascii=False) + "\n").encode("utf-8"))
            sys.stdout.buffer.flush()


if __name__ == "__main__":
    main()
