"""Sprachmodelle und Embeddings – lokal über Ollama, in der App (fastembed) oder über eine OpenAI-kompatible API.

Alle anderen Module rufen nur llm() und embedder() auf und wissen nicht, wer dahinter steckt.
llm(rolle="hilfe") liefert für Hilfsaufgaben das Hilfsmodell, falls eines eingestellt ist.
Embeddings unterscheiden Fragen und Dokumente (embed(texte, art="frage")), damit Präfixe und Parameter greifen.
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
        self.context = int(section.get("kontext") or 0)  # num_ctx bei Ollama, 0 = Standard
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

    def _options(self, temperature: float) -> dict:
        options = {"temperature": temperature}
        if self.context:
            options["num_ctx"] = self.context  # sonst schneidet Ollama lange Prompts vorne ab
        return options

    def chat(self, messages: list[dict], temperature: float | None = None) -> str:
        return "".join(self.stream(messages, temperature))

    def stream(self, messages: list[dict], temperature: float | None = None) -> Iterator[str]:
        temperature = self.temperature if temperature is None else temperature
        if self._ollama:
            for part in self._ollama.chat(model=self.model, messages=messages, stream=True, options=self._options(temperature)):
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
            response = self._ollama.chat(model=self.model, messages=messages, format=schema, options=self._options(0))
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
        self.id = einstellungen.embedding_id({**settings, "embedding": section})  # ändert sie sich: neu einlesen
        self.label = f"{self.model} ({ANBIETER[self.provider]['name']})"
        self.prefix = {"frage": section.get("praefix_frage") or "", "dokument": section.get("praefix_dokument") or ""}
        self.params = {"frage": einstellungen.parameter(section.get("parameter_frage")),
                       "dokument": einstellungen.parameter(section.get("parameter_dokument"))}
        self._ollama = self._openai = self._fast = None
        art = ANBIETER[self.provider]["art"]
        if art == "ollama":
            self._ollama = ollama.Client(host=self.url)
        elif art == "fastembed":
            self._fast = self.model  # erst beim ersten embed() laden (Download beim ersten Mal)
        else:
            key = einstellungen.api_key(self.provider, settings) or "nicht-gesetzt"
            self._openai = openai.OpenAI(base_url=self.url, api_key=key, timeout=120, max_retries=2)
        self._encoding = None  # None = Standard des SDK (base64); fällt bei Bedarf auf "float" zurück

    def embed(self, texts: list[str], art: str = "dokument") -> list[list[float]]:
        """art = "frage" für Suchanfragen, "dokument" für das, was gespeichert und durchsucht wird."""
        prefix, params = self.prefix.get(art, ""), self.params.get(art) or None
        texts = [prefix + t for t in texts] if prefix else list(texts)
        vectors: list[list[float]] = []
        for start in range(0, len(texts), EMBED_BATCH):
            batch = texts[start : start + EMBED_BATCH]
            if self._ollama:
                vectors += self._ollama.embed(model=self.model, input=batch)["embeddings"]
            elif self._fast:
                import modelle_lokal

                vectors += [v.tolist() for v in modelle_lokal.laden("embedding", self.model).embed(batch)]
            else:
                vectors += self._openai_embed(batch, params)
        return vectors

    def _openai_embed(self, batch: list[str], params: dict | None) -> list[list[float]]:
        kwargs = {"encoding_format": self._encoding} if self._encoding else {}
        try:
            data = self._openai.embeddings.create(model=self.model, input=batch, extra_body=params, **kwargs).data
        except openai.BadRequestError:
            if self._encoding:
                raise
            # Manche Server kennen das base64-Format des SDK nicht: dann einmal mit "float" versuchen
            self._encoding = "float"
            data = self._openai.embeddings.create(model=self.model, input=batch, extra_body=params, encoding_format="float").data
        return [d.embedding for d in sorted(data, key=lambda d: d.index)]


def llm(settings: dict | None = None, rolle: str = "antwort") -> LLM:
    """rolle="hilfe": Folgefrage, Umformulieren, Varianten, LLM-Ranking – nimmt das Hilfsmodell, falls eingestellt."""
    settings = settings or einstellungen.load()
    return LLM(einstellungen.llm_section(settings, rolle), settings)


def embedder(settings: dict | None = None) -> Embedder:
    settings = settings or einstellungen.load()
    return Embedder(settings["embedding"], settings)


EMBED_HINTS = ("embed", "bge", "e5", "minilm", "nomic", "gte", "mxbai", "arctic", "granite-embedding")


def list_models(section: dict, kind: str, settings: dict | None = None) -> list[str]:
    """Modelle, die der Anbieter kennt. kind = "text" oder "embedding"."""
    settings = settings or einstellungen.load()
    provider = section["anbieter"]
    url = einstellungen.base_url(section)
    if ANBIETER[provider]["art"] == "fastembed":
        import modelle_lokal

        return [m["id"] for m in sorted(modelle_lokal.liste("embedding"), key=lambda m: (not m["mehrsprachig"], m["id"].lower()))]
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
    if kind in ("llm", "llm_hilfe"):
        reply = LLM(settings[kind], settings).chat([{"role": "user", "content": "Antworte nur mit dem Wort OK."}], temperature=0)
        return {"ok": True, "antwort": THINK.sub("", reply).strip()[:80], "sekunden": round(time.perf_counter() - start, 2)}
    e = embedder(settings)
    vectors = e.embed(["Darf ich Kunden duzen?"], art="frage") + e.embed(["Kunden werden geduzt."], art="dokument")
    return {"ok": True, "dimensionen": len(vectors[0]), "sekunden": round(time.perf_counter() - start, 2)}
