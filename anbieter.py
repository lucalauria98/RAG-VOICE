"""Sprachmodelle und Embeddings – lokal über Ollama oder über eine OpenAI-kompatible API (Venice, OpenAI, …).

Alle anderen Module rufen nur llm() und embedder() auf und wissen nicht, wer dahinter steckt.
"""

import json
import re
import time
from collections.abc import Iterator

import ollama
import openai

import einstellungen
from einstellungen import ANBIETER

EMBED_BATCH = 64
THINK = re.compile(r"<think>.*?</think>", re.DOTALL)  # Denkprozess von Reasoning-Modellen


def _extra_body(provider: str) -> dict | None:
    # Venice hängt sonst einen eigenen Systemprompt an und liefert bei Reasoning-Modellen <think>-Blöcke mit.
    if provider == "venice":
        return {"venice_parameters": {"include_venice_system_prompt": False, "strip_thinking_response": True}}
    return None


def _parse_json(text: str) -> dict:
    text = THINK.sub("", text).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", text, re.DOTALL)  # z. B. in ```json … ``` eingepackt
        if not match:
            raise ValueError(f"Keine JSON-Antwort vom Modell: {text[:200]}")
        return json.loads(match.group(0))


class LLM:
    def __init__(self, section: dict, settings: dict) -> None:
        self.provider = section["anbieter"]
        self.model = section["modell"]
        self.temperature = float(section.get("temperatur", 0.2))
        self.url = einstellungen.base_url(section)
        self.local = einstellungen.is_local(section)
        self.label = f"{self.model} ({ANBIETER[self.provider]['name']})"
        if ANBIETER[self.provider]["art"] == "ollama":
            self._ollama = ollama.Client(host=self.url)
            self._openai = None
        else:
            self._ollama = None
            key = einstellungen.api_key(self.provider, settings) or "nicht-gesetzt"
            self._openai = openai.OpenAI(base_url=self.url, api_key=key, timeout=120, max_retries=1)
        self._json_mode = "json_schema"  # fällt bei Bedarf auf json_object bzw. reinen Text zurück

    def chat(self, messages: list[dict], temperature: float | None = None) -> str:
        return "".join(self.stream(messages, temperature))

    def stream(self, messages: list[dict], temperature: float | None = None) -> Iterator[str]:
        temperature = self.temperature if temperature is None else temperature
        if self._ollama:
            for part in self._ollama.chat(model=self.model, messages=messages, stream=True, options={"temperature": temperature}):
                yield part["message"]["content"]
            return
        response = self._openai.chat.completions.create(
            model=self.model, messages=messages, temperature=temperature, stream=True,
            extra_body=_extra_body(self.provider),
        )
        for chunk in response:
            if chunk.choices and chunk.choices[0].delta.content:
                yield chunk.choices[0].delta.content

    def json(self, prompt: str, schema: dict) -> dict:
        """Antwort, die per JSON-Schema garantiert dieses Format hat (bzw. so gut es das Modell kann)."""
        messages = [{"role": "user", "content": prompt}]
        if self._ollama:
            response = self._ollama.chat(model=self.model, messages=messages, format=schema, options={"temperature": 0})
            return _parse_json(response["message"]["content"])
        formats = {
            "json_schema": {"type": "json_schema", "json_schema": {"name": "antwort", "schema": schema}},
            "json_object": {"type": "json_object"},
            "text": None,
        }
        order = list(formats)[list(formats).index(self._json_mode):]
        last_error: Exception | None = None
        for mode in order:
            try:
                kwargs = {"response_format": formats[mode]} if formats[mode] else {}
                response = self._openai.chat.completions.create(
                    model=self.model, messages=messages, temperature=0, extra_body=_extra_body(self.provider), **kwargs
                )
                result = _parse_json(response.choices[0].message.content or "")
                self._json_mode = mode  # beim nächsten Mal gleich das Format nehmen, das funktioniert hat
                return result
            except (openai.BadRequestError, ValueError, json.JSONDecodeError) as exc:
                last_error = exc
        raise RuntimeError(f"{self.label} liefert kein gültiges JSON: {last_error}")


class Embedder:
    def __init__(self, section: dict, settings: dict) -> None:
        self.provider = section["anbieter"]
        self.model = section["modell"]
        self.url = einstellungen.base_url(section)
        self.local = einstellungen.is_local(section)
        # Ändert sich die ID, muss neu eingelesen werden. "bge-m3" und "bge-m3:latest" sind bei Ollama dasselbe.
        model_id = self.model.removesuffix(":latest") if self.provider == "ollama" else self.model
        self.id = f"{self.provider}:{model_id}"
        self.label = f"{self.model} ({ANBIETER[self.provider]['name']})"
        if ANBIETER[self.provider]["art"] == "ollama":
            self._ollama, self._openai = ollama.Client(host=self.url), None
        else:
            key = einstellungen.api_key(self.provider, settings) or "nicht-gesetzt"
            self._ollama, self._openai = None, openai.OpenAI(base_url=self.url, api_key=key, timeout=120, max_retries=2)

    def embed(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for start in range(0, len(texts), EMBED_BATCH):
            batch = texts[start : start + EMBED_BATCH]
            if self._ollama:
                vectors += self._ollama.embed(model=self.model, input=batch)["embeddings"]
            else:
                data = self._openai.embeddings.create(model=self.model, input=batch).data
                vectors += [d.embedding for d in sorted(data, key=lambda d: d.index)]
        return vectors


def llm(settings: dict | None = None) -> LLM:
    settings = settings or einstellungen.load()
    return LLM(settings["llm"], settings)


def embedder(settings: dict | None = None) -> Embedder:
    settings = settings or einstellungen.load()
    return Embedder(settings["embedding"], settings)


EMBED_HINTS = ("embed", "bge", "e5", "minilm", "nomic", "gte", "mxbai", "arctic", "granite-embedding")


def list_models(section: dict, kind: str, settings: dict | None = None) -> list[str]:
    """Modelle, die der Anbieter kennt. kind = "text" oder "embedding"."""
    settings = settings or einstellungen.load()
    provider = section["anbieter"]
    url = einstellungen.base_url(section)
    if ANBIETER[provider]["art"] == "ollama":
        names = [m.model for m in ollama.Client(host=url).list().models]
    else:
        client = openai.OpenAI(base_url=url, api_key=einstellungen.api_key(provider, settings) or "nicht-gesetzt", timeout=20)
        query = {"type": kind} if provider == "venice" else None  # Venice filtert selbst nach Art
        names = [m.id for m in client.models.list(extra_query=query)]
        if provider == "venice":
            return sorted(names)
    is_embed = [any(h in n.lower() for h in EMBED_HINTS) for n in names]
    return sorted(n for n, e in zip(names, is_embed) if e == (kind == "embedding"))


def test(kind: str, settings: dict | None = None) -> dict:
    """Kurzer Probeaufruf, damit Fehler (falscher Key, falsches Modell) sofort sichtbar werden."""
    settings = settings or einstellungen.load()
    start = time.perf_counter()
    if kind == "llm":
        reply = llm(settings).chat([{"role": "user", "content": "Antworte nur mit dem Wort OK."}], temperature=0)
        return {"ok": True, "antwort": THINK.sub("", reply).strip()[:80], "sekunden": round(time.perf_counter() - start, 2)}
    vectors = embedder(settings).embed(["Darf ich Kunden duzen?"])
    return {"ok": True, "dimensionen": len(vectors[0]), "sekunden": round(time.perf_counter() - start, 2)}
