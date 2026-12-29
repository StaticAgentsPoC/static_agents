"""Gemini API client with tool loop, Pydantic schema parsing, and HTTP 429/503 retry."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
import json
import os
import random
import re
import time
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError

SchemaT = TypeVar("SchemaT", bound=BaseModel)

DEFAULT_MODEL = "gemini-3.5-flash-lite"


class LLMClientError(RuntimeError):
    """Raised when the Gemini call fails after retries or returns invalid output."""


@dataclass
class LLMConfig:
    """Configuration for Gemini API calls."""

    api_key: str = ""
    model: str = DEFAULT_MODEL
    temperature: float = 0.0
    max_retries: int = 6
    base_retry_delay_seconds: float = 15.0

    @classmethod
    def from_env(cls) -> LLMConfig:
        model = os.environ.get("AGENT_LLM_MODEL", DEFAULT_MODEL).strip() or DEFAULT_MODEL
        api_key = (
            os.environ.get("GEMINI_API_KEY", "").strip()
            or os.environ.get("GOOGLE_API_KEY", "").strip()
        )
        return cls(api_key=api_key, model=model)


@dataclass
class ToolCallRecord:
    name: str
    args: dict[str, Any]
    result_preview: str


@dataclass
class LLMCallStats:
    total_requests: int = 0
    retry_attempts: int = 0
    prompt_tokens: int = 0
    output_tokens: int = 0
    tool_calls: list[ToolCallRecord] = field(default_factory=list)


def _strip_json_fences(raw_text: str) -> str:
    stripped = raw_text.strip()
    fenced = re.match(r"^```(?:json)?\s*\n(.*?)\n```\s*$", stripped, flags=re.DOTALL)
    return fenced.group(1).strip() if fenced else stripped


def _is_retryable_error(exc: Exception) -> bool:
    msg = f"{type(exc).__name__}: {exc}".lower()
    markers = ("429", "resource_exhausted", "rate limit", "quota", "503", "unavailable", "overloaded")
    return any(marker in msg for marker in markers)


def _extract_retry_delay(exc: Exception) -> float | None:
    text = str(exc)
    for pattern in (
        r"retry in\s+([0-9]+(?:\.[0-9]+)?)s",
        r"['\"]retryDelay['\"]\s*:\s*['\"]([0-9]+(?:\.[0-9]+)?)s['\"]",
    ):
        match = re.search(pattern, text, flags=re.IGNORECASE)
        if match:
            return min(float(match.group(1)), 120.0)
    return None


class GeminiLLMClient:
    """Wrapper around google-genai supporting Pydantic outputs and bounded tool loops."""

    def __init__(
        self,
        config: LLMConfig | None = None,
        *,
        sdk_client: Any | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self.config = config or LLMConfig.from_env()
        self._sleep = sleep_fn
        self.stats = LLMCallStats()

        if sdk_client is not None:
            self._client = sdk_client
        else:
            if not self.config.api_key:
                raise LLMClientError("Missing GEMINI_API_KEY environment variable.")
            from google import genai

            self._client = genai.Client(api_key=self.config.api_key)

    def _record_usage(self, response: Any) -> None:
        usage = getattr(response, "usage_metadata", None)
        if usage is not None:
            self.stats.prompt_tokens += int(getattr(usage, "prompt_token_count", 0) or 0)
            self.stats.output_tokens += int(getattr(usage, "candidates_token_count", 0) or 0)

    def _call_with_retry(self, *, contents: Any, gen_config: dict[str, Any]) -> Any:
        model = self.config.model
        for attempt in range(self.config.max_retries + 1):
            try:
                self.stats.total_requests += 1
                response = self._client.models.generate_content(
                    model=model,
                    contents=contents,
                    config=gen_config,
                )
                self._record_usage(response)
                return response
            except Exception as exc:
                if attempt >= self.config.max_retries or not _is_retryable_error(exc):
                    raise LLMClientError(f"Gemini request failed on '{model}': {exc}") from exc
                self.stats.retry_attempts += 1
                backoff = min(65.0, self.config.base_retry_delay_seconds * (2**attempt)) + random.uniform(0.0, 0.4)
                hinted = _extract_retry_delay(exc)
                delay = max(backoff, hinted + 3.0) if hinted is not None else backoff
                self._sleep(delay)
        raise LLMClientError("Gemini request exhausted retries.")

    def _parse_response(self, response: Any, response_schema: type[SchemaT]) -> SchemaT:
        parsed = getattr(response, "parsed", None)
        if isinstance(parsed, response_schema):
            return parsed
        if isinstance(parsed, dict):
            return response_schema.model_validate(parsed)

        raw_text = getattr(response, "text", "") or ""
        try:
            return response_schema.model_validate_json(_strip_json_fences(raw_text))
        except ValidationError as exc:
            raise LLMClientError(
                f"Output from '{self.config.model}' failed {response_schema.__name__} validation: {exc}"
            ) from exc

    def _json_config(self, response_schema: type[SchemaT], system_instruction: str) -> dict[str, Any]:
        cfg: dict[str, Any] = {
            "temperature": self.config.temperature,
            "response_mime_type": "application/json",
            "response_schema": response_schema,
        }
        if system_instruction:
            cfg["system_instruction"] = system_instruction
        return cfg

    def generate_structured(
        self,
        prompt: str,
        response_schema: type[SchemaT],
        *,
        system_instruction: str = "",
    ) -> SchemaT:
        """Run a single JSON-constrained call and validate against response_schema."""
        response = self._call_with_retry(
            contents=prompt,
            gen_config=self._json_config(response_schema, system_instruction),
        )
        return self._parse_response(response, response_schema)

    def run_tool_loop_then_structured(
        self,
        prompt: str,
        tools: dict[str, Callable[..., str]],
        response_schema: type[SchemaT],
        *,
        system_instruction: str = "",
        max_tool_rounds: int = 4,
    ) -> SchemaT:
        """Run read-only tool turns, then emit a validated Pydantic object.

        Gemini rejects requests that combine `tools` and `response_mime_type='application/json'`.
        Tool turns run first; if the model finishes with valid JSON, it is parsed directly,
        otherwise one final schema-constrained turn runs without tools.
        """
        if not tools:
            return self.generate_structured(
                prompt,
                response_schema,
                system_instruction=system_instruction,
            )

        schema_json = json.dumps(response_schema.model_json_schema(), indent=2)
        augmented_prompt = (
            f"{prompt}\n\n"
            f"When ready, output ONLY a JSON object matching this JSON Schema:\n{schema_json}"
        )

        contents: list[Any] = [{"role": "user", "parts": [{"text": augmented_prompt}]}]
        tool_cfg: dict[str, Any] = {
            "temperature": self.config.temperature,
            "tools": list(tools.values()),
            "automatic_function_calling": {"disable": True},
        }
        if system_instruction:
            tool_cfg["system_instruction"] = system_instruction

        last_text = ""
        tool_transcript: list[str] = []
        for _ in range(max_tool_rounds):
            response = self._call_with_retry(contents=contents, gen_config=tool_cfg)
            fn_calls = getattr(response, "function_calls", None) or []
            if not fn_calls:
                last_text = getattr(response, "text", "") or ""
                if last_text.strip():
                    try:
                        return response_schema.model_validate_json(_strip_json_fences(last_text))
                    except ValidationError:
                        pass
                break

            candidates = getattr(response, "candidates", None) or []
            if candidates and getattr(candidates[0], "content", None) is not None:
                contents.append(candidates[0].content)

            response_parts: list[dict[str, Any]] = []
            for call in fn_calls:
                fn_name = getattr(call, "name", "")
                raw_args = dict(getattr(call, "args", {}) or {})
                tool_fn = tools.get(fn_name)
                if tool_fn is None:
                    result_str = f"Error: unknown tool '{fn_name}'."
                else:
                    try:
                        result_str = str(tool_fn(**raw_args))
                    except Exception as exc:
                        result_str = f"Error executing '{fn_name}': {exc}"

                self.stats.tool_calls.append(
                    ToolCallRecord(name=fn_name, args=raw_args, result_preview=result_str[:200])
                )
                tool_transcript.append(
                    f"### Tool `{fn_name}` ({json.dumps(raw_args, ensure_ascii=False)})\n{result_str}"
                )
                response_parts.append(
                    {"function_response": {"name": fn_name, "response": {"result": result_str}}}
                )

            # Gemini Developer API requires role='user' for function_response turns
            contents.append({"role": "user", "parts": response_parts})

        # Format final structured output via a clean text prompt (avoids functionCall history without tools)
        final_parts = [prompt]
        if tool_transcript:
            final_parts.append("## Collected Tool Outputs\n" + "\n\n".join(tool_transcript))
        if last_text.strip():
            final_parts.append(f"## Draft Output\n{last_text.strip()}")
        final_parts.append(f"Emit the validated {response_schema.__name__} JSON object now.")

        return self.generate_structured(
            "\n\n".join(final_parts),
            response_schema,
            system_instruction=system_instruction,
        )
