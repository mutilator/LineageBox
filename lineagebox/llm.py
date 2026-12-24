"""Minimal Ollama client: one chat call with a JSON-schema answer and optional images; whether the chosen model can
look at pictures; the models it has; embeddings of words (search by meaning, embeddings.py); pulling a model."""
import base64
import json
import math
import re
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime

import httpx

from lineagebox.config import Config

VISION_MODELS = "qwen3.5:4b or gemma3"  # suggested when the chosen model has no vision


class OllamaError(Exception):
    """Ollama answered, with an error: its own message, e.g. "model 'x' not found"."""


class CutOff(ValueError):
    """The answer reached max_tokens before it was finished, so it isn't whole JSON: it repeated itself, or the
    question needed a longer answer than allowed for."""


@dataclass
class Usage:
    prompt_tokens: int
    output_tokens: int
    seconds: float
    # the answer's tokens, each {"token", "logprob", "top_logprobs": [{"token", "logprob"}...]}, when asked for
    # (chat_json's logprobs) and this Ollama gives them; else empty
    tokens: list = field(default_factory=list)


@dataclass
class ModelProblem:
    """Why the chosen model can't describe photos. text_ok: it can still read folder names (it only lacks vision).
    missing: Ollama has no model of that name (else it answered an error about it, which may pass)."""
    message: str
    text_ok: bool = False
    missing: bool = False


class Ollama:
    def __init__(self, cfg: Config, timeout: float = 600):
        self.model = cfg.ollama_model
        self.embed_model = cfg.ollama_embed_model  # search by meaning: "" when it is off
        self.read_model = cfg.ollama_read_model  # reading documents: "" for the one above
        self.keep_alive = cfg.ollama_keep_alive
        # a sleeping or switched-off Ollama PC should fail fast, not after the long answer timeout
        self.http = httpx.Client(base_url=cfg.ollama_url, timeout=httpx.Timeout(timeout, connect=10))
        self._thinks: bool | None = None

    def thinks(self) -> bool:
        """Whether the model thinks before it answers (qwen3, deepseek-r1), asked of Ollama once. Its thinking is
        switched off: it spends the answer's tokens on it. Measured on Ollama 0.40: qwen3.5:4b, left to think, thought
        through all 4,096 on a three-sentence obituary and never answered; told not to, it answered in 321.
        deepseek-r1 thinks all the same, then answers."""
        if self._thinks is None:
            try:
                r = self.http.post("/api/show", json={"model": self.model, "name": self.model}, timeout=30)
                self._thinks = r.is_success and "thinking" in (r.json().get("capabilities") or [])
            except (httpx.HTTPError, ValueError):
                return False  # asked again next time
        return self._thinks

    def reachable(self) -> bool:
        """Whether Ollama answers there: with its version, as another program's page, or a sign-in page in front of
        it, answers anything too."""
        try:
            r = self.http.get("/api/version", timeout=10)
            return r.is_success and "version" in r.json()
        except (httpx.HTTPError, ValueError, TypeError):  # TypeError: JSON, but a number
            return False

    def graphics_card(self) -> str | None:
        """How much of the models it has loaded Ollama keeps on a graphics card: "all", "part" or "none" (the
        processor alone), for usage reports (telemetry.py); None when it has none loaded or doesn't answer."""
        try:
            loaded = self.http.get("/api/ps", timeout=5).json().get("models") or []
            size = sum(int(m.get("size") or 0) for m in loaded)
            on_card = sum(int(m.get("size_vram") or 0) for m in loaded)
        except (httpx.HTTPError, ValueError, AttributeError, TypeError):
            return None
        if not size:
            return None
        return "all" if on_card >= size else "part" if on_card else "none"

    def model_problem(self, model: str | None = None) -> ModelProblem | None:
        """None when the model (the one that describes, or another named) is there and can look at pictures (or this
        Ollama is too old to say)."""
        model = model or self.model
        try:
            r = self.http.post("/api/show", json={"model": model, "name": model}, timeout=30)
        except httpx.HTTPError:
            return None  # not answering: the worker deals with that on its own
        if r.status_code == 404:
            return ModelProblem(f"Ollama has no model named {model}. Download it with the button on the Settings "
                                f"page, or pick another model.", missing=True)
        if not r.is_success:
            return ModelProblem(f"Ollama could not say what {model} is: {_error_text(r)}")
        try:
            capabilities = r.json().get("capabilities")
        except (ValueError, AttributeError):
            return ModelProblem(f"What answers at {self.http.base_url} doesn't answer like Ollama: is the address "
                                "right?")
        if capabilities is not None and "vision" not in capabilities:
            return ModelProblem(f"{model} can't look at pictures (it can do: {', '.join(capabilities) or 'nothing'})."
                                f" Pick a model with vision, such as {VISION_MODELS}.", text_ok=True)
        return None

    def check(self) -> str:
        """A sentence for the Settings page: does Ollama answer, does it have the model, can the model see."""
        try:
            version = self.http.get("/api/version", timeout=10).json().get("version", "?")
            names = [m.get("name", "") for m in self.http.get("/api/tags", timeout=10).json().get("models", [])]
        except (httpx.HTTPError, ValueError, AttributeError) as e:  # AttributeError: JSON, but not Ollama's
            return f"Not answering ({type(e).__name__}). Is the machine on and Ollama running?"
        has = lambda model: any(n == model or n.split(":")[0] == model for n in names)
        if not has(self.model):
            if not names:  # "pick one of those" with none to pick read oddly on a new Ollama
                return (f"Ollama {version} answers, but has no models yet. Download {self.model} with the button"
                        " below.")
            return (f"Ollama {version} answers, but has no model named {self.model}. It has: {', '.join(names)}."
                    " Download it with the button below, or pick one of those.")
        if problem := self.model_problem():
            return f"Ollama {version} answers and has {self.model}, but: {problem.message}"
        others = ""
        if self.embed_model and not has(self.embed_model):
            others = (f" It has no {self.embed_model} for search by meaning yet: download it with the button below,"
                      f" and until then search finds words only.")
        if self.read_model and not has(self.read_model):
            others += (f" It has no {self.read_model} for reading documents yet: download it with the button below, and"
                       f" until then papers and the backs of prints aren't read.")
        elif self.read_model and (problem := self.model_problem(self.read_model)):
            others += f" Papers and the backs of prints aren't read, though: {problem.message}"
        return f"Ollama {version} answers and has {self.model}, which can look at pictures.{others}"

    def models(self) -> list[dict]:
        """The models this Ollama has, each with what it can do: [{"name", "vision", "embedding"}], by name. Empty
        when it doesn't answer. One question for the list and one per model (Ollama 0.6 and later say what a model
        can do; an older one is taken to see, as model_problem does)."""
        try:
            names = sorted(m.get("name", "") for m in self.http.get("/api/tags", timeout=10).json().get("models", []))
        except (httpx.HTTPError, ValueError):
            return []
        out = []
        for name in filter(None, names):
            try:
                r = self.http.post("/api/show", json={"model": name, "name": name}, timeout=10)
                can = r.json().get("capabilities") if r.is_success else None
            except (httpx.HTTPError, ValueError):
                can = None
            out.append({"name": name.removesuffix(":latest"), "vision": can is None or "vision" in can,
                        "embedding": bool(can) and "embedding" in can})
        return out

    def embed(self, texts: Sequence[str], timeout: float | httpx.Timeout | None = None) -> list[list[float]]:
        """What each text means, as the embedding model reads it: one list of numbers a text, in order (Ollama 0.3
        and later). Raises OllamaError when Ollama answers with an error (no such model), httpx.HTTPError when it
        doesn't answer in time."""
        body = {"model": self.embed_model, "input": list(texts), "keep_alive": self.keep_alive}
        r = self.http.post("/api/embed", json=body, **({"timeout": timeout} if timeout is not None else {}))
        if not r.is_success:
            raise OllamaError(f"Ollama answered {r.status_code}: {_error_text(r)}")
        vectors = r.json().get("embeddings")
        if not isinstance(vectors, list) or len(vectors) != len(texts):
            raise OllamaError("Ollama's answer had no embeddings (an Ollama older than 0.3 can't make them)")
        return vectors

    def chat_json(self, system: str, user: str, schema: dict, images: Sequence[bytes] = (),
                  temperature: float = 0.1, max_tokens: int = 1024, logprobs: int = 0) -> tuple[dict, Usage]:
        """images: JPEGs, in order (a video's frames). max_tokens stops an answer that repeats itself until
        it is cut off; the longest photo descriptions are about 400 tokens, and a question whose answer grows
        with it (a batch of folders) passes more. logprobs: also how likely each token of the answer was, with that
        many others the model could have written there, in Usage.tokens (an Ollama too old to give them leaves it
        empty). Raises ValueError for an answer that is not a JSON object (CutOff when it stopped at max_tokens),
        OllamaError when Ollama answers with an error. What the catalog can't keep is out of the answer (_storable),
        and one thing where a list was asked for is a list of one; a field may still be of another type than asked for,
        from an Ollama that doesn't hold the model to the schema (words, word_list)."""
        message = {"role": "user", "content": user}
        if images:
            message["images"] = [base64.b64encode(im).decode() for im in images]
        body = {
            "model": self.model, "stream": False, "keep_alive": self.keep_alive, "format": schema,
            # No num_ctx: other clients (Open WebUI, say) may share this server, and a context size that differs
            # from the server default makes Ollama reload the model every time requests alternate.
            "options": {"temperature": temperature, "num_predict": max_tokens},
            "messages": [{"role": "system", "content": system}, message],
        }
        if self.thinks():
            body["think"] = False
        if logprobs:
            body["logprobs"], body["top_logprobs"] = True, logprobs
        r = self.http.post("/api/chat", json=body)
        if not r.is_success:
            raise OllamaError(f"Ollama answered {r.status_code}: {_error_text(r)}")
        body = r.json()
        if not isinstance(body, dict) or not isinstance(body.get("message"), dict):
            raise ValueError("not an answer of Ollama's")
        usage = Usage(body.get("prompt_eval_count", 0), body.get("eval_count", 0), body.get("total_duration", 0) / 1e9,
                      body.get("logprobs") or [])
        try:
            answer = json.loads(body["message"].get("content") or "")
        except ValueError as e:
            if body.get("done_reason") == "length":
                raise CutOff(f"the answer was cut off at {max_tokens} tokens ({e})") from e
            raise
        if not isinstance(answer, dict):
            raise ValueError("the answer isn't the JSON object asked for")
        for key, kind in schema.get("properties", {}).items():
            if kind.get("type") == "array" and answer.get(key) is not None and not isinstance(answer[key], list):
                answer[key] = [answer[key]]
        return _storable(answer), usage


_HALF = re.compile("[\ud800-\udfff]")  # half of a character written as two, such as an emoji


def _storable(value):
    """An answer as the catalog can keep it. JSON allows what SQLite doesn't: half an emoji, where an answer was cut
    in the middle of one, becomes the sign for a character that can't be shown; a number of more than 64 bits, or
    none at all (NaN), is left out (None)."""
    if isinstance(value, str):
        return _HALF.sub("\ufffd", value)
    if isinstance(value, list):
        return [_storable(v) for v in value]
    if isinstance(value, dict):
        return {_storable(k): _storable(v) for k, v in value.items()}
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    return None if isinstance(value, int) and not -2 ** 63 <= value < 2 ** 63 else value


def words(value) -> str | None:
    """What an answer says in a field for words, whatever type it came as; None for nothing."""
    if isinstance(value, list):
        return ", ".join(word_list(value)) or None
    return None if value is None or isinstance(value, (dict, bool)) else str(value)


def word_list(value) -> list[str]:
    """What an answer says in a field for a list of words, whatever type it came as."""
    return [w for v in (value if isinstance(value, list) else [value]) if (w := words(v))]


def pull(cfg: Config, con: sqlite3.Connection, model: str | None = None) -> None:
    """Have Ollama download the chosen model (or another: the one for search by meaning), with its progress on the
    Status page. Runs in a thread of the web app, with a connection of its own, which it closes. When it is done, the
    worker starts a pass to use it."""
    from lineagebox import downloads, settings

    model = model or cfg.ollama_model
    progress = downloads.Progress(con, "ollama" if model == cfg.ollama_model else f"ollama:{model}",
                                  f"{model}, for Ollama")
    layers: dict[str, tuple[int, int]] = {}  # digest -> (done, total): a model is several files
    try:
        # long waits between lines while Ollama checks what it downloaded
        with httpx.stream("POST", f"{cfg.ollama_url}/api/pull", json={"model": model, "stream": True},
                          timeout=httpx.Timeout(900, connect=10)) as r:
            if not r.is_success:
                r.read()
                raise OllamaError(f"Ollama answered {r.status_code}: {_error_text(r)}")
            for line in r.iter_lines():
                if not line.strip():
                    continue
                msg = json.loads(line)
                if msg.get("error"):
                    raise OllamaError(msg["error"])
                if msg.get("digest") and msg.get("total"):
                    layers[msg["digest"]] = (int(msg.get("completed") or 0), int(msg["total"]))
                    progress.update(sum(d for d, _ in layers.values()), sum(t for _, t in layers.values()))
        progress.finish()
        settings.put(con, "run_requested", datetime.now().isoformat(timespec="seconds"))
    except (httpx.HTTPError, ValueError, OllamaError) as e:
        progress.fail(f"{type(e).__name__}: {e}" if not isinstance(e, OllamaError) else str(e))
    finally:
        con.close()


def _error_text(r: httpx.Response) -> str:
    try:
        text = str(r.json().get("error") or r.text)[:300]
    except ValueError:
        text = r.text[:300] or r.reason_phrase
    if any(words in text.lower() for words in KILLED):
        return f"{text}. {OUT_OF_MEMORY}"
    return text


# What Ollama says when the program running the model was stopped, nearly always because memory ran out as it loaded
# it: a container's memory limit, or the machine's. Ollama checks the memory first and says "requires more system
# memory" when it can tell, but a limit it can't see stops the model part way (measured: qwen3-vl:2b, a 1.9 GB
# download, in a container limited to 2.4 GB, as it turned its vision weights into F32).
KILLED = ("signal: killed", "out of memory")
OUT_OF_MEMORY = ("The model most likely ran out of memory: pick a smaller one, or give Ollama more memory "
                 "(docs/ollama.md, Which model)")
