"""
llm.py
------
Dünne Schicht über die Anthropic API. Zwei Aufrufarten:

  research_memo()   Freitext-Recherche MIT Websuche. Hier wird bewusst kein
                    JSON verlangt, sondern ein Memo, das später strukturiert wird.
  structured_call() Erzwungener Tool-Aufruf OHNE Websuche. Die API liefert die
                    Felder als fertiges Objekt, ein Text-Parsing entfällt.

Der Client ist austauschbar (Parameter `client`), damit Tests ohne Netzwerk
und ohne API-Key laufen können.
"""

import os
import re

import anthropic

# Die Websuche kann Zitat-Markup in den Text mischen, z.B. <cite index="1-2">...</cite>.
_CITE_TAG = re.compile(r"</?cite[^>]*>")


class LLMError(RuntimeError):
    """Claude-Antwort unbrauchbar (abgeschnitten, leer, falsches Format)."""


def strip_markup(text: str) -> str:
    return _CITE_TAG.sub("", text).strip()


def clean_strings(obj):
    """Entfernt Zitat-Markup rekursiv aus allen Strings eines Ergebnisobjekts."""
    if isinstance(obj, str):
        return strip_markup(obj)
    if isinstance(obj, list):
        return [clean_strings(x) for x in obj]
    if isinstance(obj, dict):
        return {k: clean_strings(v) for k, v in obj.items()}
    return obj


def _get_client():
    return anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])


def research_memo(
    system: str,
    user: str,
    model: str,
    max_searches: int = 12,
    max_tokens: int = 8000,
    max_continuations: int = 5,
    client=None,
) -> tuple[str, list[dict]]:
    """Recherchiert per Websuche. Gibt (Memo-Text, Quellenliste) zurück."""
    client = client or _get_client()
    messages = [{"role": "user", "content": user}]
    tools = [{"type": "web_search_20250305", "name": "web_search", "max_uses": max_searches}]
    texts: list[str] = []
    sources: dict[str, str] = {}

    for _ in range(max_continuations + 1):
        resp = client.messages.create(
            model=model, max_tokens=max_tokens, system=system, messages=messages, tools=tools,
        )
        for block in resp.content:
            if block.type == "text":
                texts.append(block.text)
                for cit in getattr(block, "citations", None) or []:
                    url = getattr(cit, "url", None)
                    if url:
                        sources[url] = getattr(cit, "title", "") or ""

        if resp.stop_reason == "pause_turn":
            # Lange Websuche-Runde wurde serverseitig pausiert: einfach fortsetzen.
            messages.append({"role": "assistant", "content": resp.content})
            continue
        if resp.stop_reason == "max_tokens":
            raise LLMError(
                f"Recherche-Antwort abgeschnitten (max_tokens={max_tokens}). "
                "Erhöhe max_tokens oder reduziere research.max_new_candidates in config.yaml."
            )
        break
    else:
        raise LLMError("Recherche wurde zu oft pausiert, Abbruch.")

    memo = strip_markup("".join(texts))
    if not memo:
        raise LLMError("Recherche lieferte keinen Text.")
    return memo, [{"url": u, "title": t} for u, t in sources.items()]


def structured_call(
    system: str,
    user: str,
    model: str,
    tool: dict,
    max_tokens: int = 4000,
    client=None,
) -> dict:
    """Erzwingt einen Aufruf von `tool` und gibt dessen (bereinigte) Eingabe zurück."""
    client = client or _get_client()
    resp = client.messages.create(
        model=model,
        max_tokens=max_tokens,
        system=system,
        messages=[{"role": "user", "content": user}],
        tools=[tool],
        tool_choice={"type": "tool", "name": tool["name"]},
    )
    if resp.stop_reason == "max_tokens":
        raise LLMError(f"Strukturierte Antwort abgeschnitten (max_tokens={max_tokens}).")
    for block in resp.content:
        if block.type == "tool_use" and block.name == tool["name"]:
            return clean_strings(dict(block.input))
    raise LLMError(f"Claude hat das Tool '{tool['name']}' nicht aufgerufen.")
