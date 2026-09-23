"""OpenAI-compatible chat endpoint for the Riverside Dental agent."""

from __future__ import annotations

import inspect
import json
import os
import uuid
from typing import Any

from fastapi import FastAPI, HTTPException
from google import genai
from google.genai import types
from pydantic import BaseModel

from prompt import SYSTEM_PROMPT
from tools import TOOLS, Session, ToolError, _one

app = FastAPI(title="Riverside Dental chat agent", version="1.0.0")
_sessions: dict[str, Session] = {}
MAX_TOOL_STEPS = 8


def _client() -> genai.Client:
    return genai.Client(api_key=os.environ["GEMINI_API_KEY"])


def _declarations() -> list[types.FunctionDeclaration]:
    out = []
    for name, fn in TOOLS.items():
        props: dict[str, Any] = {}
        required: list[str] = []
        for pname, param in list(inspect.signature(fn).parameters.items())[1:]:
            ann = param.annotation
            kind = "BOOLEAN" if ann is bool else "STRING"
            props[pname] = {"type": kind}
            if param.default is inspect.Parameter.empty:
                required.append(pname)
        out.append(
            types.FunctionDeclaration(
                name=name,
                description=inspect.getdoc(fn) or name,
                parameters={"type": "OBJECT", "properties": props, "required": required},
            )
        )
    return out


class Message(BaseModel):
    role: str
    content: str | None = None


class ChatRequest(BaseModel):
    messages: list[Message]
    model: str | None = None
    session_id: str | None = None
    metadata: dict[str, Any] | None = None


@app.get("/health")
def health() -> dict:
    try:
        _one("SELECT 1 AS ok")
    except Exception as exc:
        raise HTTPException(503, "db_unavailable") from exc
    return {"ok": True}


@app.post("/v1/chat/completions")
def chat(req: ChatRequest) -> dict:
    session_key = req.session_id or (req.metadata or {}).get("thread_id") or "default"
    session = _sessions.setdefault(session_key, Session())
    history: list[types.Content] = []
    for m in req.messages:
        if m.role == "system" or not m.content:
            continue
        role = "user" if m.role == "user" else "model"
        history.append(types.Content(role=role, parts=[types.Part(text=m.content)]))
    if not history:
        raise HTTPException(400, "messages required")

    config = types.GenerateContentConfig(
        system_instruction=SYSTEM_PROMPT,
        temperature=0.3,
        tools=[types.Tool(function_declarations=_declarations())],
    )
    client = _client()
    model = req.model if req.model and req.model.startswith("gemini") else os.environ.get("AGENT_LLM_MODEL", "gemini-2.5-flash")
    tool_calls: list[dict] = []
    tool_responses: list[dict] = []
    text = ""
    for _ in range(MAX_TOOL_STEPS):
        response = client.models.generate_content(model=model, contents=history, config=config)
        candidate = response.candidates[0]
        calls = [p.function_call for p in candidate.content.parts if p.function_call]
        text = "".join(p.text for p in candidate.content.parts if p.text)
        if not calls:
            break
        history.append(candidate.content)
        result_parts = []
        for call in calls:
            call_id = f"call_{uuid.uuid4().hex[:8]}"
            args = dict(call.args or {})
            tool_calls.append({"id": call_id, "name": call.name, "arguments": args})
            try:
                output = TOOLS[call.name](session, **args)
                is_error = False
            except ToolError as exc:
                output, is_error = {"error": str(exc)}, True
            except Exception as exc:
                output, is_error = {"error": f"{type(exc).__name__}"}, True
            tool_responses.append({"tool_call_id": call_id, "name": call.name, "output": output, "is_error": is_error})
            result_parts.append(types.Part.from_function_response(name=call.name, response=output))
        history.append(types.Content(role="user", parts=result_parts))
    return {
        "id": f"chatcmpl_{uuid.uuid4().hex[:12]}",
        "object": "chat.completion",
        "model": model,
        "choices": [{"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
        "tool_calls": tool_calls,
        "tool_responses": tool_responses,
    }
