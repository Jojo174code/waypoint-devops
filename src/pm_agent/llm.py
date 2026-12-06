"""OpenRouter client.

- `chat()`        plain completion (optionally with tools) -> assistant message
- `structured()`  completion validated against a Pydantic model, retrying with
                  the validation error fed back to the model on failure
- Every call is appended to the JSONL log (model, tokens, cost, latency) and
  counted in STATS. `cache=True` reuses identical earlier requests from disk.
"""

from __future__ import annotations

import contextvars
import hashlib
import json
import threading
import time
from pathlib import Path
from typing import Any, Callable, TypeVar

from openai import OpenAI
from pydantic import BaseModel, ValidationError

from .config import get_settings

T = TypeVar("T", bound=BaseModel)

STATS: dict[str, float] = {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0,
                           "cost_usd": 0.0, "cache_hits": 0}

PROMPTS_DIR = Path(__file__).resolve().parents[2] / "prompts"

# Set by the eval harness so every logged call can be attributed to a run.
RUN_ID: contextvars.ContextVar[str] = contextvars.ContextVar("pm_agent_run_id", default="")

_client: OpenAI | None = None
_log_lock = threading.Lock()


class LLMError(RuntimeError):
    def __init__(self, message: str, raw: str = ""):
        super().__init__(message)
        self.raw = raw  # last model output, for diagnosing validation failures


class MissingAPIKey(LLMError):
    """No OpenRouter key: AI features are off, everything else keeps working."""


def client() -> OpenAI:
    global _client
    if _client is None:
        s = get_settings()
        if not s.api_key:
            raise MissingAPIKey("no OpenRouter API key configured (set OPENROUTER_API_KEY "
                                "in .env or the Kubernetes Secret, then restart).")
        _client = OpenAI(api_key=s.api_key, base_url=s.base_url, max_retries=3,
                         default_headers={"X-Title": "PM-Agent"})
    return _client


def load_prompt(name: str, **fmt: Any) -> str:
    """Prompts live in prompts/ as files, never inline."""
    text = (PROMPTS_DIR / name).read_text()
    return text.format(**fmt) if fmt else text


def _log(record: dict[str, Any]) -> None:
    if RUN_ID.get():
        record["run"] = RUN_ID.get()
    path = get_settings().log_path
    path.parent.mkdir(parents=True, exist_ok=True)
    with _log_lock, path.open("a") as f:
        f.write(json.dumps(record) + "\n")


def _error_detail(e: Exception) -> str:
    """OpenRouter wraps the provider's real message in body.metadata.raw."""
    body = getattr(e, "body", None)
    if isinstance(body, dict):
        raw = (body.get("metadata") or {}).get("raw")
        if raw:
            try:
                return json.loads(raw)["error"]["message"]
            except (ValueError, KeyError, TypeError):
                return str(raw)
    return str(e)


def chat(messages: list[dict[str, Any]], *, model: str | None = None,
         tools: list[dict[str, Any]] | None = None, temperature: float = 0.2,
         max_tokens: int = 4000, response_format: dict[str, Any] | None = None,
         cache: bool = False, tag: str = "") -> dict[str, Any]:
    """One completion. Returns the assistant message as a plain dict
    ({"role", "content", "tool_calls"?})."""
    model = model or get_settings().model
    body: dict[str, Any] = {"model": model, "messages": messages,
                            "temperature": temperature, "max_tokens": max_tokens}
    if tools:
        body["tools"] = tools
    if response_format:
        body["response_format"] = response_format

    slot = None
    if cache:
        key = hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()
        slot = get_settings().cache_dir / f"{key}.json"
        if slot.exists():
            STATS["cache_hits"] += 1
            return json.loads(slot.read_text())

    c = client()  # outside the try: a missing key must not become a generic call failure
    t0 = time.monotonic()
    try:
        resp = c.chat.completions.create(
            **body, extra_body={"usage": {"include": True}})
    except Exception as e:  # SDK already retried transient errors
        detail = _error_detail(e)
        _log({"ts": time.time(), "tag": tag, "model": model, "error": detail[:1000]})
        raise LLMError(f"OpenRouter call failed ({model}): {detail}") from e
    latency = time.monotonic() - t0

    if not resp.choices:
        raise LLMError(f"OpenRouter returned no choices ({model}).")
    msg = resp.choices[0].message.model_dump(exclude_none=True)
    msg.setdefault("content", "")
    # Not part of the API message format: callers pop it before reusing msg.
    msg["finish_reason"] = resp.choices[0].finish_reason

    usage = resp.usage.model_dump() if resp.usage else {}
    STATS["calls"] += 1
    STATS["prompt_tokens"] += usage.get("prompt_tokens", 0) or 0
    STATS["completion_tokens"] += usage.get("completion_tokens", 0) or 0
    STATS["cost_usd"] += usage.get("cost", 0) or 0
    _log({"ts": time.time(), "tag": tag, "model": model, "latency_s": round(latency, 2),
          "prompt_tokens": usage.get("prompt_tokens"),
          "completion_tokens": usage.get("completion_tokens"),
          "cost_usd": usage.get("cost"), "finish": resp.choices[0].finish_reason})

    if slot is not None:
        slot.parent.mkdir(parents=True, exist_ok=True)
        slot.write_text(json.dumps(msg))
    return msg


def _extract_json(text: str) -> str:
    """Strip markdown fences / prose around a JSON object if the model added any."""
    text = text.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else ""
        text = text.rsplit("```", 1)[0]
    start, end = text.find("{"), text.rfind("}")
    return text[start:end + 1] if start != -1 and end > start else text


def response_schema(schema: type[BaseModel]) -> dict[str, Any]:
    """JSON schema sent to the provider, with every property marked required.
    Pydantic leaves fields with defaults out of `required`, and some providers'
    structured-output modes (Gemini) then never emit them: every WBS estimate
    came back missing. Defaults still apply when Pydantic validates the reply."""
    out = schema.model_json_schema()

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            if node.get("type") == "object" and "properties" in node:
                node["required"] = list(node["properties"])
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(out)
    return out


def structured_with_issues(messages: list[dict[str, Any]], schema: type[T], *,
               model: str | None = None, retries: int = 2, cache: bool = False,
               tag: str = "", max_tokens: int = 8000,
               check: Callable[[T], list[str]] | None = None,
               accept_failed_check: bool = False) -> tuple[T, list[str]]:
    """Completion parsed into `schema`. On invalid output the validation error
    is sent back to the model and it gets `retries` more attempts.

    `check` adds semantic validation beyond the schema: it returns a list of
    problems (empty = OK), which are fed back to the model the same way.

    Returns (object, remaining issues). With accept_failed_check=True, an
    object that is schema-valid but still fails `check` after all retries is
    returned with its issues instead of raising."""
    last_obj: T | None = None
    last_issues: list[str] = []
    rf = {"type": "json_schema",
          "json_schema": {"name": schema.__name__, "strict": False,
                          "schema": response_schema(schema)}}
    convo = list(messages)
    last_err: Exception | None = None
    for attempt in range(retries + 1):
        msg = chat(convo, model=model, response_format=rf, cache=cache and attempt == 0,
                   tag=tag or schema.__name__, max_tokens=max_tokens, temperature=0.2)
        raw = msg.get("content") or ""
        if msg.get("finish_reason") == "length":
            last_err = LLMError(f"output truncated at max_tokens={max_tokens}")
            max_tokens = min(max_tokens * 2, 64000)
            convo = list(messages) + [{"role": "user", "content":
                "Note: a previous attempt was cut off by the length limit. "
                "Keep every description to one short sentence."}]
            continue
        try:
            obj = schema.model_validate_json(_extract_json(raw))
        except ValidationError as e:
            last_err, problems = e, str(e)
            feedback = "That JSON did not match the required schema. Errors:\n"
        else:
            issues = check(obj) if check else []
            if not issues:
                return obj, []
            last_obj, last_issues = obj, issues
            problems = "\n".join(f"- {i}" for i in issues)
            last_err = LLMError(problems)
            feedback = "That JSON is well-formed but has these problems:\n"
        convo = convo + [
            {"role": "assistant", "content": raw},
            {"role": "user", "content":
                f"{feedback}{problems}\nReturn only the corrected, complete JSON object."},
        ]
    if accept_failed_check and last_obj is not None:
        return last_obj, last_issues
    raise LLMError(f"{schema.__name__}: no valid output after {retries + 1} attempts: {last_err}",
                   raw=locals().get("raw", ""))


def structured(messages: list[dict[str, Any]], schema: type[T], *,
               model: str | None = None, retries: int = 2, cache: bool = False,
               tag: str = "", max_tokens: int = 8000,
               check: Callable[[T], list[str]] | None = None) -> T:
    """Completion parsed into `schema`; see structured_with_issues."""
    return structured_with_issues(messages, schema, model=model, retries=retries, cache=cache,
                                  tag=tag, max_tokens=max_tokens, check=check)[0]
