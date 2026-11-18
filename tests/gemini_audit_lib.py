"""Shared Gemini API helpers for Touch Footy (The Wrap) test and audit suites.

Trial-key & zero-quota resilient helpers across:
- ASR fallback chain: gemini-3.5-transcribe -> gemini-3.5-flash-lite -> gemini-2.5-flash
- gemini-embedding-2 (semantic similarity matrices)
- gemini-decision-1 (binary/score rubric evaluation)
- aqa (attributed QA grounding against match records)
"""

from __future__ import annotations

import base64
import datetime
import hashlib
import io
import json
import math
import os
import tempfile
import urllib.error
import urllib.request
import wave
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
ASR_MODEL_CHAIN = ("gemini-3.5-transcribe", "gemini-3.5-flash-lite", "gemini-2.5-flash")

_COOLDOWN_MODELS: set[str] = {
    m.strip() for m in (os.environ.get("GEMINI_AUDIT_SKIP_MODELS") or "").split(",") if m.strip()
}


def _cooldown_file_for_key(api_key: str) -> Path:
    kh = hashlib.sha256(api_key.encode("utf-8")).hexdigest()[:10]
    day = datetime.date.today().isoformat()
    return Path(tempfile.gettempdir()) / f"gemini_trial_cooldown_{day}_{kh}.json"


def _load_persisted_cooldowns(api_key: str) -> Dict[str, str]:
    fp = _cooldown_file_for_key(api_key)
    if not fp.exists():
        return {}
    try:
        return json.loads(fp.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _quota_key(model_tag: str, tool_scope: str = "default") -> str:
    return f"{model_tag}|{tool_scope}" if tool_scope and tool_scope != "default" else model_tag


def is_model_blocked(model_tag: str, api_key: str = "", tool_scope: str = "default") -> bool:
    qkey = _quota_key(model_tag, tool_scope)
    if model_tag in _COOLDOWN_MODELS or qkey in _COOLDOWN_MODELS:
        return True
    if api_key:
        persisted = _load_persisted_cooldowns(api_key)
        if qkey in persisted or model_tag in persisted:
            _COOLDOWN_MODELS.add(qkey)
            return True
    return False


def mark_model_blocked(model_tag: str, reason: str, api_key: str = "", tool_scope: str = "default") -> None:
    qkey = _quota_key(model_tag, tool_scope)
    _COOLDOWN_MODELS.add(qkey)
    if not api_key:
        return
    fp = _cooldown_file_for_key(api_key)
    data = _load_persisted_cooldowns(api_key)
    data[qkey] = reason
    try:
        fp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except Exception:
        pass


def load_gemini_key(repo_root: Path) -> str:
    """Resolve Gemini API key from environment or .env files."""
    for env_var in ("GEMINI_API_KEY", "VITE_GEMINI_API_KEY", "GEMINI_TRIAL_KEY", "GOOGLE_API_KEY"):
        val = (os.environ.get(env_var) or "").strip()
        if val:
            return val

    for candidate in (repo_root / ".env", repo_root / ".env.local"):
        if not candidate.exists():
            continue
        parsed: Dict[str, str] = {}
        for line in candidate.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            parsed[k.strip()] = v.strip().strip('"').strip("'")
        for env_var in ("GEMINI_API_KEY", "VITE_GEMINI_API_KEY", "GEMINI_TRIAL_KEY", "GOOGLE_API_KEY"):
            if parsed.get(env_var):
                return parsed[env_var]
    return ""


def _post_json(
    url: str,
    payload: Dict[str, Any],
    model_tag: str,
    api_key: str = "",
    timeout: float = 45.0,
    tool_scope: str = "default",
) -> Optional[Dict[str, Any]]:
    if is_model_blocked(model_tag, api_key, tool_scope=tool_scope):
        return {"_http_error": 429, "_message": f"{model_tag}|{tool_scope} in daily quota/tier cooldown", "_skipped": True}
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        body = err.read().decode("utf-8", errors="ignore")[:320]
        if err.code == 429:
            reason = "quota_zero_on_trial_tier" if "limit: 0" in body else "quota_429_exhausted"
            mark_model_blocked(model_tag, reason, api_key, tool_scope=tool_scope)
        elif err.code == 404:
            mark_model_blocked(model_tag, "model_unavailable_404", api_key, tool_scope=tool_scope)
        return {"_http_error": err.code, "_message": body}
    except Exception as exc:
        return {"_http_error": -1, "_message": str(exc)}


def slice_wav_bytes(wav_path: Path, start_sec: float = 0.0, duration_sec: float = 28.0) -> bytes:
    """Extract a short PCM WAV slice using Python stdlib wave to stay well below payload/token limits."""
    with wave.open(str(wav_path), "rb") as wf:
        params = wf.getparams()
        fr = params.framerate or 24000
        start_frame = min(int(start_sec * fr), params.nframes)
        num_frames = min(int(duration_sec * fr), max(0, params.nframes - start_frame))
        wf.setpos(start_frame)
        frames = wf.readframes(num_frames)

    buf = io.BytesIO()
    with wave.open(buf, "wb") as out:
        out.setnchannels(params.nchannels)
        out.setsampwidth(params.sampwidth)
        out.setframerate(fr)
        out.writeframes(frames)
    return buf.getvalue()


def transcribe_wav(wav_bytes: bytes, api_key: str, prompt: Optional[str] = None) -> Dict[str, Any]:
    """Transcribe a WAV clip with automatic fallback across ASR-capable trial models."""
    if not api_key:
        return {"skipped": True, "reason": "missing_key"}
    b64 = base64.b64encode(wav_bytes).decode("ascii")
    ask = prompt or (
        "Produce a verbatim transcript of the spoken Australian English podcast dialogue. "
        "Transcribe exact spoken words including any accidentally spoken stage tags (like gasp, laugh, sigh, chuckle). "
        "Do NOT insert speaker labels or commentary unless actually spoken aloud."
    )

    last_err = None
    for model in ASR_MODEL_CHAIN:
        if is_model_blocked(model, api_key, tool_scope="asr"):
            continue
        payload: Dict[str, Any] = {
            "contents": [{
                "parts": [
                    {"inlineData": {"mimeType": "audio/wav", "data": b64}},
                    {"text": ask},
                ]
            }]
        }
        if model == "gemini-3.5-transcribe":
            payload["generationConfig"] = {
                "responseModalities": ["TEXT"],
                "audioTranscriptionConfig": {"wordTimestamp": True},
            }
        else:
            payload["generationConfig"] = {"temperature": 0.0, "maxOutputTokens": 1024}

        res = _post_json(
            f"{BASE_URL}/models/{model}:generateContent?key={api_key}",
            payload,
            model,
            api_key=api_key,
            timeout=35.0,
            tool_scope="asr",
        )
        if not res or res.get("_http_error"):
            last_err = res
            continue

        parts = res.get("candidates", [{}])[0].get("content", {}).get("parts", [])
        texts = []
        words: List[Dict[str, Any]] = []
        for p in parts:
            at = p.get("audioTranscription") or {}
            seg = p.get("text") or at.get("text") or ""
            if seg:
                texts.append(seg)
            if isinstance(at.get("words"), list):
                words.extend(at["words"])
        joined = " ".join(texts).strip()
        if joined:
            return {"text": joined, "words": words, "model": model}

    return {"skipped": True, "reason": "all_asr_models_unavailable_or_zero_quota", "error": last_err}


def embed_text(
    text: str,
    api_key: str,
    model: str = "gemini-embedding-2",
    task_type: str = "SEMANTIC_SIMILARITY",
    dim: int = 768,
) -> Optional[List[float]]:
    """Compute a normalized vector embedding with gemini-embedding-2."""
    if not api_key or is_model_blocked(model, api_key):
        return None
    payload = {
        "model": f"models/{model}",
        "content": {"parts": [{"text": text[:16000]}]},
        "taskType": task_type,
        "outputDimensionality": dim,
    }
    res = _post_json(
        f"{BASE_URL}/models/{model}:embedContent?key={api_key}",
        payload,
        model,
        api_key=api_key,
        timeout=30.0,
    )
    if not res or res.get("_http_error"):
        return None
    return res.get("embedding", {}).get("values")


def cosine_similarity(a: Sequence[float], b: Sequence[float]) -> float:
    """Cosine similarity between two dense vectors."""
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


def decide(input_text: str, questions: Dict[str, Dict[str, Any]], api_key: str) -> Optional[Dict[str, Any]]:
    """Evaluate zero-output-token binary/choice/score questions via gemini-decision-1."""
    if not api_key or is_model_blocked("gemini-decision-1", api_key):
        return None
    payload = {
        "model": "gemini-decision-1",
        "input": [{"type": "text", "text": input_text[:60000]}],
        "questions": questions,
    }
    res = _post_json(
        f"{BASE_URL}/decisions?key={api_key}",
        payload,
        "gemini-decision-1",
        api_key=api_key,
        timeout=25.0,
    )
    if not res or res.get("_http_error"):
        return None
    return res.get("answers")


def aqa_verify(question: str, passages: List[str], api_key: str) -> Dict[str, Any]:
    """Run Attributed Question Answering (models/aqa) against grounded inline passages."""
    if not api_key or is_model_blocked("aqa", api_key):
        return {"skipped": True, "reason": "missing_key_or_quota"}
    payload = {
        "contents": [{"parts": [{"text": question}]}],
        "answerStyle": "ABSTRACTIVE",
        "inlinePassages": {
            "passages": [
                {"id": f"p{i+1}", "content": {"parts": [{"text": p[:3500]}]}}
                for i, p in enumerate(passages) if p.strip()
            ]
        },
        "temperature": 0.1,
    }
    res = _post_json(
        f"{BASE_URL}/models/aqa:generateAnswer?key={api_key}",
        payload,
        "aqa",
        api_key=api_key,
        timeout=25.0,
    )
    if not res or res.get("_http_error"):
        return {"error": res}
    parts = res.get("answer", {}).get("content", {}).get("parts", [])
    return {
        "answerableProbability": res.get("answerableProbability", 0.0),
        "answer": " ".join(p.get("text", "") for p in parts).strip(),
    }
