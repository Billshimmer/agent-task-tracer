#!/usr/bin/env python3
"""Trace Codex and Claude Code sessions from hook stdin.

The tracer is intentionally dependency-free. It stores complete session content
locally and appends lightweight indexes for later LLM retrieval.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


TRACING_ROOT = Path(os.environ.get("AGENT_TASK_TRACING_ROOT", "~/tracing")).expanduser()
AGENT_DIRS = {
    "codex": ".codex",
    "claude": ".claude",
}

CONTENT_KEYWORDS = {
    "code_change": [
        "开发",
        "实现",
        "修改",
        "变更",
        "修复",
        "重构",
        "接入",
        "新增",
        "删除",
        "edit",
        "implement",
        "fix",
        "refactor",
        "build",
    ],
    "debug": ["排查", "定位", "调查", "debug", "bug", "error", "报错", "异常", "失败"],
    "test": ["测试", "验证", "单测", "e2e", "test", "verify", "qa"],
    "planning": ["方案", "计划", "设计", "确认", "review", "plan", "design"],
    "multi_step": ["先", "然后", "再", "最后", "分阶段", "end-to-end", "workflow"],
    "release": ["部署", "发布", "上线", "PR", "commit", "push", "merge", "deploy", "release"],
}


def utc_now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def epoch_ms() -> int:
    return int(time.time() * 1000)


def read_stdin_json() -> dict[str, Any]:
    raw = sys.stdin.read()
    if not raw.strip():
        return {"_raw_stdin": ""}
    try:
        data = json.loads(raw)
        if isinstance(data, dict):
            data["_raw_stdin"] = raw
            return data
        return {"value": data, "_raw_stdin": raw}
    except json.JSONDecodeError:
        return {"_raw_stdin": raw, "_parse_error": "invalid_json"}


def stable_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()


def short_text(text: str, limit: int = 280) -> str:
    compact = re.sub(r"\s+", " ", text).strip()
    if len(compact) <= limit:
        return compact
    return compact[: limit - 1].rstrip() + "..."


def safe_session_id(payload: dict[str, Any]) -> str:
    for key in ("session_id", "sessionId", "conversation_id", "conversationId"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return re.sub(r"[^A-Za-z0-9_.-]+", "_", value.strip())
    transcript = payload.get("transcript_path")
    if isinstance(transcript, str) and transcript.strip():
        return re.sub(r"[^A-Za-z0-9_.-]+", "_", Path(transcript).stem)
    cwd = str(payload.get("cwd") or "")
    raw = payload.get("_raw_stdin") or json.dumps(payload, sort_keys=True, ensure_ascii=False)
    return "unknown-" + stable_hash(cwd + raw)[:16]


def extract_prompt(payload: dict[str, Any]) -> str:
    for key in ("user_prompt", "prompt", "message", "input"):
        value = payload.get(key)
        if isinstance(value, str):
            return value
    value = payload.get("value")
    if isinstance(value, str):
        return value
    return ""


def text_from_content(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        parts = []
        for item in value:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                text = item.get("text") or item.get("content")
                if isinstance(text, str):
                    parts.append(text)
        return "\n".join(parts)
    if isinstance(value, dict):
        text = value.get("text") or value.get("content")
        if isinstance(text, str):
            return text
    return ""


def extract_user_text_from_record(record: dict[str, Any]) -> str:
    prompt = extract_prompt(record)
    if prompt:
        return prompt

    role = record.get("role")
    if role == "user":
        return text_from_content(record.get("content") or record.get("message"))

    message = record.get("message")
    if isinstance(message, dict) and message.get("role") == "user":
        return text_from_content(message.get("content"))

    event = record.get("type") or record.get("event")
    if event in {"user", "user_message", "user_prompt"}:
        return text_from_content(record.get("content") or record.get("message"))

    return ""


def extract_prompts_from_transcript(transcript_path: Any) -> list[dict[str, Any]]:
    if not isinstance(transcript_path, str) or not transcript_path.strip():
        return []
    path = Path(transcript_path).expanduser()
    if not path.exists() or not path.is_file():
        return []

    prompts = []
    try:
        with path.open("r", encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(record, dict):
                    continue
                text = extract_user_text_from_record(record)
                if not text:
                    continue
                observed_at = (
                    record.get("timestamp")
                    or record.get("created_at")
                    or record.get("time")
                    or record.get("ts")
                    or utc_now()
                )
                prompts.append(
                    {
                        "id": str(record.get("uuid") or record.get("id") or uuid.uuid4()),
                        "observed_at": str(observed_at),
                        "observed_at_ms": None,
                        "content": text,
                        "content_hash": stable_hash(text),
                        "summary": short_text(text),
                        "source": "transcript",
                    }
                )
    except OSError:
        return []
    return prompts


def paths_for(agent: str, session_id: str) -> dict[str, Path]:
    agent_dir = TRACING_ROOT / AGENT_DIRS[agent]
    return {
        "root": TRACING_ROOT,
        "agent": agent_dir,
        "sessions": agent_dir / "sessions",
        "active": agent_dir / "active",
        "events": agent_dir / "events.jsonl",
        "tasks": agent_dir / "tasks.jsonl",
        "content_index": TRACING_ROOT / "content-index.jsonl",
        "session_index": TRACING_ROOT / "sessions-index.jsonl",
        "agent_index": agent_dir / "index.jsonl",
        "errors": agent_dir / "errors.log",
        "session_file": agent_dir / "sessions" / f"{session_id}.json",
        "active_file": agent_dir / "active" / f"{session_id}.json",
    }


def ensure_dirs(paths: dict[str, Path]) -> None:
    for key in ("root", "agent", "sessions", "active"):
        paths[key].mkdir(parents=True, exist_ok=True)


def append_jsonl(path: Path, record: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")


def write_json(path: Path, record: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + f".{os.getpid()}.tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(record, f, ensure_ascii=False, indent=2, sort_keys=True)
        f.write("\n")
    tmp.replace(path)


def read_json(path: Path) -> dict[str, Any] | None:
    try:
        with path.open("r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except FileNotFoundError:
        return None
    except json.JSONDecodeError:
        return None


def estimate_complexity(text: str, prompt_count: int, duration_ms: int | None) -> dict[str, Any]:
    lowered = text.lower()
    signals: dict[str, Any] = {
        "prompt_chars": len(text),
        "prompt_lines": len(text.splitlines()) if text else 0,
        "prompt_count": prompt_count,
        "duration_ms": duration_ms,
    }
    score = 0

    char_count = len(text)
    if char_count > 4000:
        score += 30
    elif char_count > 1500:
        score += 20
    elif char_count > 500:
        score += 10

    if prompt_count >= 8:
        score += 25
    elif prompt_count >= 4:
        score += 15
    elif prompt_count >= 2:
        score += 5

    if duration_ms is not None:
        minutes = duration_ms / 60000
        if minutes >= 60:
            score += 25
        elif minutes >= 20:
            score += 15
        elif minutes >= 5:
            score += 5

    for signal, keywords in CONTENT_KEYWORDS.items():
        matched = [kw for kw in keywords if kw.lower() in lowered]
        signals[f"has_{signal}_intent"] = bool(matched)
        if matched:
            signals[f"{signal}_keywords"] = matched[:8]
            score += 8

    if re.search(r"```|/[\w.-]+/|\.tsx?\b|\.py\b|\.json\b|\.md\b", text):
        signals["has_code_or_file_reference"] = True
        score += 10
    else:
        signals["has_code_or_file_reference"] = False

    if score >= 60:
        level = "high"
    elif score >= 25:
        level = "medium"
    else:
        level = "low"

    return {
        "level": level,
        "score": score,
        "signals": signals,
        "method": "local_heuristic_v1",
    }


def maybe_llm_complexity(session: dict[str, Any]) -> dict[str, Any]:
    """Optional LLM evaluator hook.

    Set AGENT_TASK_TRACER_LLM_EVAL_CMD to a command that reads session JSON from
    stdin and writes a JSON object to stdout. Disabled by default.
    """

    command = os.environ.get("AGENT_TASK_TRACER_LLM_EVAL_CMD", "").strip()
    if not command:
        return {"enabled": False, "status": "not_configured"}
    try:
        proc = subprocess.run(
            command,
            input=json.dumps(session, ensure_ascii=False),
            text=True,
            shell=True,
            capture_output=True,
            timeout=int(os.environ.get("AGENT_TASK_TRACER_LLM_TIMEOUT", "20")),
            check=False,
        )
        if proc.returncode != 0:
            return {
                "enabled": True,
                "status": "failed",
                "returncode": proc.returncode,
                "stderr": short_text(proc.stderr, 500),
            }
        try:
            result = json.loads(proc.stdout)
        except json.JSONDecodeError:
            result = {"raw": short_text(proc.stdout, 1000)}
        return {"enabled": True, "status": "ok", "result": result}
    except Exception as exc:  # noqa: BLE001 - hook must never block agent work.
        return {"enabled": True, "status": "error", "error": repr(exc)}


def new_session(agent: str, session_id: str, payload: dict[str, Any], now: str, now_ms: int) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "agent": agent,
        "session_id": session_id,
        "status": "active",
        "started_at": now,
        "started_at_ms": now_ms,
        "last_observed_at": now,
        "last_observed_at_ms": now_ms,
        "last_response_completed_at": None,
        "ended_at": None,
        "ended_at_ms": None,
        "duration_ms": 0,
        "cwd": payload.get("cwd"),
        "transcript_path": payload.get("transcript_path"),
        "permission_mode": payload.get("permission_mode"),
        "prompts": [],
        "content": "",
        "content_hash": "",
        "complexity": estimate_complexity("", 0, 0),
        "llm_complexity": {"enabled": False, "status": "not_configured"},
        "event_counts": {},
        "last_hook_payload_summary": {},
    }


def update_session(
    session: dict[str, Any],
    agent: str,
    event: str,
    payload: dict[str, Any],
    now: str,
    now_ms: int,
) -> dict[str, Any]:
    session["agent"] = agent
    session["last_observed_at"] = now
    session["last_observed_at_ms"] = now_ms
    session["cwd"] = session.get("cwd") or payload.get("cwd")
    session["transcript_path"] = session.get("transcript_path") or payload.get("transcript_path")
    session["permission_mode"] = session.get("permission_mode") or payload.get("permission_mode")

    event_counts = session.setdefault("event_counts", {})
    event_counts[event] = int(event_counts.get(event, 0)) + 1

    prompt = extract_prompt(payload)
    if event == "UserPromptSubmit" and prompt:
        prompt_record = {
            "id": str(uuid.uuid4()),
            "observed_at": now,
            "observed_at_ms": now_ms,
            "content": prompt,
            "content_hash": stable_hash(prompt),
            "summary": short_text(prompt),
        }
        session.setdefault("prompts", []).append(prompt_record)

    if event == "SessionEnd" and not session.get("prompts"):
        transcript_prompts = extract_prompts_from_transcript(
            payload.get("transcript_path") or session.get("transcript_path")
        )
        if transcript_prompts:
            session["prompts"] = transcript_prompts

    if event == "Stop":
        session["last_response_completed_at"] = now
        session["last_response_completed_at_ms"] = now_ms
        session["status"] = "active"

    if event == "SessionEnd":
        session["ended_at"] = now
        session["ended_at_ms"] = now_ms
        session["status"] = "ended"

    started_ms = int(session.get("started_at_ms") or now_ms)
    duration_ms = max(0, now_ms - started_ms)
    session["duration_ms"] = duration_ms

    prompts = session.get("prompts") or []
    content = "\n\n".join(str(item.get("content", "")) for item in prompts if item.get("content"))
    session["content"] = content
    session["content_hash"] = stable_hash(content) if content else ""
    session["complexity"] = estimate_complexity(content, len(prompts), duration_ms)
    session["llm_complexity"] = maybe_llm_complexity(session)
    session["last_hook_payload_summary"] = {
        "hook_event_name": payload.get("hook_event_name"),
        "payload_keys": sorted(k for k in payload.keys() if not k.startswith("_")),
        "raw_stdin_hash": stable_hash(str(payload.get("_raw_stdin", ""))),
    }
    return session


def index_record(session: dict[str, Any], event: str, final: bool = False) -> dict[str, Any]:
    prompts = session.get("prompts") or []
    return {
        "record_type": "session",
        "agent": session.get("agent"),
        "session_id": session.get("session_id"),
        "status": session.get("status"),
        "event": event,
        "final": final,
        "cwd": session.get("cwd"),
        "started_at": session.get("started_at"),
        "last_observed_at": session.get("last_observed_at"),
        "ended_at": session.get("ended_at"),
        "duration_ms": session.get("duration_ms"),
        "prompt_count": len(prompts),
        "content_hash": session.get("content_hash"),
        "content_summary": short_text(session.get("content") or "", 500),
        "complexity": session.get("complexity"),
        "session_file": str(
            TRACING_ROOT / AGENT_DIRS[str(session.get("agent"))] / "sessions" / f"{session.get('session_id')}.json"
        ),
    }


def content_index_records(session: dict[str, Any], event: str) -> list[dict[str, Any]]:
    records = []
    for index, prompt in enumerate(session.get("prompts") or [], start=1):
        records.append(
            {
                "record_type": "prompt",
                "agent": session.get("agent"),
                "session_id": session.get("session_id"),
                "prompt_index": index,
                "prompt_id": prompt.get("id"),
                "observed_at": prompt.get("observed_at"),
                "event": event,
                "cwd": session.get("cwd"),
                "content_hash": prompt.get("content_hash"),
                "content": prompt.get("content"),
                "summary": prompt.get("summary"),
                "session_file": str(
                    TRACING_ROOT
                    / AGENT_DIRS[str(session.get("agent"))]
                    / "sessions"
                    / f"{session.get('session_id')}.json"
                ),
            }
        )
    return records


def log_error(path: Path, message: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(f"{utc_now()} {message}\n")


def run(agent: str, event_arg: str | None) -> int:
    payload = read_stdin_json()
    event = str(payload.get("hook_event_name") or event_arg or "Unknown")
    session_id = safe_session_id(payload)
    paths = paths_for(agent, session_id)
    ensure_dirs(paths)

    now = utc_now()
    now_ms = epoch_ms()

    try:
        session = read_json(paths["session_file"]) or read_json(paths["active_file"])
        if not session:
            session = new_session(agent, session_id, payload, now, now_ms)
        session["session_id"] = session_id
        session = update_session(session, agent, event, payload, now, now_ms)

        write_json(paths["session_file"], session)
        if session.get("status") == "ended":
            try:
                paths["active_file"].unlink()
            except FileNotFoundError:
                pass
        else:
            write_json(paths["active_file"], session)

        append_jsonl(
            paths["events"],
            {
                "record_type": "hook_event",
                "agent": agent,
                "session_id": session_id,
                "event": event,
                "observed_at": now,
                "cwd": payload.get("cwd"),
                "payload_hash": stable_hash(payload.get("_raw_stdin", "")),
            },
        )

        final = event == "SessionEnd"
        record = index_record(session, event, final=final)
        append_jsonl(paths["tasks"], record)
        append_jsonl(paths["agent_index"], record)
        append_jsonl(paths["session_index"], record)

        if event == "SessionEnd":
            for item in content_index_records(session, event):
                append_jsonl(paths["content_index"], item)

        return 0
    except Exception as exc:  # noqa: BLE001 - hooks must not interrupt agent usage.
        log_error(paths["errors"], repr(exc))
        return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Trace Codex/Claude Code hook events.")
    parser.add_argument("--agent", choices=sorted(AGENT_DIRS), required=True)
    parser.add_argument("--event", default=None)
    args = parser.parse_args()
    return run(args.agent, args.event)


if __name__ == "__main__":
    raise SystemExit(main())
