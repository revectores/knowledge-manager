#!/usr/bin/env python3
"""The model backend the note harness runs on, in two flavours and no pip deps.

Copied in shape from paper-notes (8035) and research-domain-manager (8057),
which share it: an OpenAI-compatible endpoint over stdlib `urllib` when
`LLM_API_KEY` is set, or **the local Claude Code CLI driven headlessly** when it
is not. The CLI signs in the way you already do, so there is no second key, and
it is a subprocess rather than a library, so this app keeps its stdlib-only
rule.

`agent()` is the mode the note harness actually drafts in, and it inverts what
paper-notes does. Over there the agent may only fetch from an allow-list of
preprint hosts, because a paper lives at a small number of known addresses. A
knowledge-base note's sources are wherever they happen to be, so the research
tools are **open** here and the control moved to the other end: every tool call
is captured from the CLI's own event stream, so what a note was written from is
recorded rather than asked for, and `note_check` can refuse a citation to a page
the agent never opened.

Two tools stay off, and the second one was measured rather than assumed:

- **Write / Edit / NotebookEdit**, because a draft becomes a note by being moved
  into the store by hand, and an agent that can write files can skip that.
- **Bash**, because with `WebFetch` denied `127.0.0.1` the agent's next move was
  `Bash curl -s http://127.0.0.1:8024/…` — it walked straight around the deny and
  was stopped only by Bash being unavailable. Every other manager on this machine
  is an unauthenticated localhost service, so that deny has to hold, and it does
  not hold without this.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import threading
import urllib.request
from pathlib import Path

LLM_API_KEY = os.environ.get("LLM_API_KEY", "")
# `or`, not a get() default: start-managers.sh passes LLM_BASE_URL="${LLM_BASE_URL:-}",
# so an unset variable arrives as an empty string rather than as a missing key.
LLM_BASE_URL = os.environ.get("LLM_BASE_URL") or "https://api.openai.com/v1/chat/completions"
LLM_MODEL = os.environ.get("LLM_MODEL") or "gpt-4o-mini"

CLAUDE_CLI = os.environ.get("CLAUDE_CLI", "claude")
CLAUDE_CLI_MODEL = os.environ.get("CLAUDE_CLI_MODEL") or "opus"
CLAUDE_CLI_TIMEOUT = int(os.environ.get("CLAUDE_CLI_TIMEOUT") or "900")
HTTP_TIMEOUT = int(os.environ.get("LLM_HTTP_TIMEOUT") or "300")

_CLI_AVAILABLE = bool(shutil.which(CLAUDE_CLI))

# Plain `chat()` needs no tools at all — translating and polishing work on text
# that is already in the prompt.
_NO_TOOLS = ["Bash", "Edit", "Write", "Read", "NotebookEdit", "WebFetch", "WebSearch",
             "Task", "Glob", "Grep", "TodoWrite", "Skill", "Workflow", "ToolSearch",
             "ScheduleWakeup", "CronCreate", "CronDelete", "CronList", "Monitor",
             "SendMessage", "TaskCreate", "TaskGet", "TaskList", "TaskOutput",
             "TaskStop", "TaskUpdate", "PushNotification", "RemoteTrigger", "LSP"]

# Research is open; writing files and running commands is not. See the module
# docstring for the measurement behind Bash.
AGENT_BLOCKED = [t for t in (os.environ.get("KNOWLEDGE_AGENT_BLOCK")
                             or "Bash,Edit,Write,NotebookEdit").split(",") if t.strip()]
# The managers are reachable both as 127.0.0.1:<port> and as <name>.localhost
# through Caddy, so both spellings have to be denied.
_DENY_FETCH = ["localhost", "127.0.0.1", "0.0.0.0", "[::1]", "*.localhost"]
# Which tool inputs name a source. Anything not listed here is still recorded,
# by tool name, so a call can never contribute to a note invisibly.
_SOURCE_FIELDS = {"WebFetch": "url", "WebSearch": "query", "Read": "file_path",
                  "Glob": "pattern", "Grep": "pattern"}

_CWD: Path | None = None
_CWD_LOCK = threading.Lock()


def _pick_provider() -> str:
    """`auto` prefers an HTTP key when one is set and falls back to the CLI."""
    wanted = (os.environ.get("LLM_PROVIDER") or "auto").strip().lower()
    if wanted == "claude-cli":
        return "claude-cli" if _CLI_AVAILABLE else ""
    if wanted in ("openai", "http"):
        return "openai" if LLM_API_KEY else ""
    if LLM_API_KEY:
        return "openai"
    return "claude-cli" if _CLI_AVAILABLE else ""


PROVIDER = _pick_provider()
ENABLED = bool(PROVIDER)
LABEL = LLM_MODEL if PROVIDER == "openai" else f"claude code · {CLAUDE_CLI_MODEL}"


def _cli_cwd() -> str:
    """A neutral working directory, made once and reused."""
    global _CWD
    with _CWD_LOCK:
        if _CWD is None:
            _CWD = Path(tempfile.mkdtemp(prefix="knowledge-manager-claude-"))
        _CWD.mkdir(parents=True, exist_ok=True)
        return str(_CWD)


def _claude_cli(messages: list[dict], resume: str = "") -> tuple[str, str]:
    """One headless turn through the local CLI. Returns (reply, session id).

    System turns become `--append-system-prompt` and the rest is piped on stdin,
    so a call is one process and one pipe. `--output-format json` is what makes
    an error distinguishable from a reply — the text format is not. The session
    id comes back so a revise round can `--resume` instead of resending the
    whole source, which is the difference between sending a long note once and
    sending it four times.
    """
    system = "\n\n".join(m["content"] for m in messages if m.get("role") == "system")
    prompt = "\n\n".join(m["content"] for m in messages if m.get("role") != "system")
    command = [CLAUDE_CLI, "-p", "--model", CLAUDE_CLI_MODEL, "--output-format", "json"]
    if resume:
        command += ["--resume", resume]
    elif system:
        command += ["--append-system-prompt", system]
    command += ["--disallowed-tools", *_NO_TOOLS]
    try:
        done = subprocess.run(command, input=prompt, capture_output=True, text=True,
                              timeout=CLAUDE_CLI_TIMEOUT, cwd=_cli_cwd())
    except FileNotFoundError:
        raise RuntimeError(f"没有找到 Claude CLI（{CLAUDE_CLI}）。")
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"Claude CLI 超过 {CLAUDE_CLI_TIMEOUT} 秒没有返回。")
    if done.returncode != 0:
        raise RuntimeError(f"Claude CLI 退出码 {done.returncode}："
                           f"{(done.stderr or done.stdout or '').strip()[:300]}")
    try:
        payload = json.loads(done.stdout)
    except json.JSONDecodeError:
        raise RuntimeError(f"Claude CLI 返回无法解析：{done.stdout[:200]}")
    if payload.get("is_error"):
        raise RuntimeError(f"Claude CLI 报错：{str(payload.get('result'))[:300]}")
    text = str(payload.get("result") or "").strip()
    if not text:
        raise RuntimeError("Claude CLI 返回了空内容。")
    return text, str(payload.get("session_id") or "")


def agent(messages: list[dict], resume: str = "") -> tuple[str, str, list[dict]]:
    """A free agentic turn. Returns (reply, session id, sources it actually used).

    `--output-format stream-json --verbose` is what makes this possible: the CLI
    emits every `tool_use` with its input, so the source list is *observed*
    rather than self-reported. A model can forget to declare a page it read, or
    cite one it never opened; it cannot fetch without the fetch appearing here.
    """
    if PROVIDER != "claude-cli":
        raise RuntimeError("自由检索需要 Claude CLI：设置 LLM_PROVIDER=claude-cli。")
    system = "\n\n".join(m["content"] for m in messages if m.get("role") == "system")
    prompt = "\n\n".join(m["content"] for m in messages if m.get("role") != "system")

    settings = Path(_cli_cwd()) / f"agent-{os.getpid()}-{threading.get_ident()}.json"
    settings.write_text(json.dumps({"permissions": {
        "allow": ["WebFetch", "WebSearch", "Read", "Glob", "Grep"],
        "deny": [f"WebFetch(domain:{d})" for d in _DENY_FETCH],
        "defaultMode": "default"}}), "utf-8")

    command = [CLAUDE_CLI, "-p", "--model", CLAUDE_CLI_MODEL,
               "--output-format", "stream-json", "--verbose",
               "--settings", str(settings), "--permission-mode", "default"]
    if resume:
        command += ["--resume", resume]
    elif system:
        command += ["--append-system-prompt", system]
    # Last, and with the prompt on stdin: a positional prompt after this flag is
    # swallowed as another tool name, and the CLI then exits complaining it got
    # no input at all.
    command += ["--disallowed-tools", *AGENT_BLOCKED]
    try:
        done = subprocess.run(command, input=prompt, capture_output=True, text=True,
                              timeout=CLAUDE_CLI_TIMEOUT, cwd=_cli_cwd())
    except FileNotFoundError:
        raise RuntimeError(f"没有找到 Claude CLI（{CLAUDE_CLI}）。")
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"Claude CLI 超过 {CLAUDE_CLI_TIMEOUT} 秒没有返回。")
    finally:
        settings.unlink(missing_ok=True)
    if done.returncode != 0:
        raise RuntimeError(f"Claude CLI 退出码 {done.returncode}："
                           f"{(done.stderr or done.stdout or '').strip()[:300]}")

    text, session, sources = "", resume, []
    for line in done.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if event.get("session_id"):
            session = str(event["session_id"])
        if event.get("type") == "assistant":
            for block in event.get("message", {}).get("content", []) or []:
                if block.get("type") != "tool_use":
                    continue
                name = str(block.get("name") or "")
                field = _SOURCE_FIELDS.get(name)
                target = str((block.get("input") or {}).get(field) or "") if field else ""
                sources.append({"tool": name, "target": target})
        elif event.get("type") == "result":
            if event.get("is_error"):
                raise RuntimeError(f"Claude CLI 报错：{str(event.get('result'))[:300]}")
            text = str(event.get("result") or "").strip()
    if not text:
        raise RuntimeError("Claude CLI 返回了空内容。")
    return text, session, sources


def chat(messages: list[dict], temperature: float = 0.2,
         resume: str = "") -> tuple[str, str]:
    """Ask the configured backend. Returns (reply, session id — CLI only)."""
    if not ENABLED:
        raise RuntimeError("没有配置 LLM：在仓库 .env 里设置 LLM_API_KEY，"
                           "或装好 Claude CLI 并设置 LLM_PROVIDER=claude-cli。")
    if PROVIDER == "claude-cli":
        # No temperature: the CLI exposes none, and the prompt does that work.
        return _claude_cli(messages, resume=resume)
    payload = json.dumps({"model": LLM_MODEL, "messages": messages,
                          "temperature": temperature}).encode("utf-8")
    request = urllib.request.Request(LLM_BASE_URL, data=payload, method="POST")
    request.add_header("Content-Type", "application/json")
    request.add_header("Authorization", f"Bearer {LLM_API_KEY}")
    with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT) as response:
        body = json.loads(response.read().decode("utf-8"))
    text = ((body.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
    if not text.strip():
        raise RuntimeError("模型返回了空内容。")
    return text, ""


if __name__ == "__main__":
    print(f"provider: {PROVIDER or '（未配置）'}\nmodel:    {LABEL}")
