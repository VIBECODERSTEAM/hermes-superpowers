"""Non-intrusive single-card review-failure escalation extending Calling Mom.

Preserves 100% of Calling Mom's existing in-run advisory, pre-flight HOLD,
verify:, and Olymp mechanisms untouched. Extends only repeated code-review
rejections (``changes_requested``):

1. After 1st failed review (``active_rejections == 1``): Mom provides a
   Mom-only second-opinion comment on the same card (no execution takeover,
   no Olymp escalation), deduplicated persistently via ``state.py`` and gated
   in ``pre_tool_call`` so Attempt 2 waits until advice arrives or the
   configurable timeout definitively expires.
2. After 2nd failed review (``active_rejections == 2``): pins ``model_override``
   / ``provider_override`` to Mom on the same card without overwriting any
   pre-existing override.
3. Subsequent failures under Mom: nudges Mom to consult Calling Mom's native
   ``second_opinion`` tool (which runs Calling Mom's untouched ``_GATE`` /
   Olymp advisory rules) before ever parking the card for human guidance.
4. Explicit human resume/retry reset: resets active failure counters ONLY on
   explicit human resume/retry interventions (manual human ``unblocked`` event
   or explicit human retry directive comment), never on routine questions or
   automated comments, while preserving 100% of card history.
"""

from __future__ import annotations

import logging
import os
import re
import threading
import time
from typing import Any

try:
    from . import _hermes, activity, config, state
except ImportError:
    import _hermes
    import activity
    import config
    import state

logger = logging.getLogger(__name__)

_BOT_AUTHORS = {"superpowers", "advisor", "escalation", "calling-mom"}
_CALLING_MOM_ADVICE_RE = re.compile(r"^\[[a-z_]+/[a-z_]+\]\s+run\s+", re.I)
_CALLING_MOM_OWN_PREFIXES = (
    "[advisor unavailable]",
    "[pre-flight] hold:",
    "[mom answered]",
    "[olymp answered]",
    "[for you]",
    "[quota]",
    "[stalled]",
    "[guarded]",
)
_EXPLICIT_HUMAN_RETRY_RE = re.compile(
    r"(?im)^\s*(?:/retry\b|/reset-retries\b|\[retry\]|\[reset\]|\[you via calling-mom\])"
)
_CONTEXT_LENGTH_ERR_RE = re.compile(
    r"(?i)(?:context[_\s-]?length[_\s-]?exceeded|maximum\s+context\s+(?:length|window)|"
    r"max[_\s-]?context[_\s-]?(?:length|window)|exceeds?\s+(?:the\s+)?(?:model'?s?\s+)?context\s+(?:window|length|limit)|"
    r"prompt\s+is\s+too\s+long|input\s+(?:length|tokens?).{0,40}exceed|too\s+many\s+input\s+tokens|"
    r"context\s+window.{0,30}(?:exceeded|too\s+small|full|limit)|reduce\s+the\s+length\s+of\s+the\s+messages)"
)
_MAX_TOKENS_ERR_RE = re.compile(
    r"(?i)(?:max[_\s-]?output[_\s-]?tokens|max[_\s-]?tokens|output\s+token\s+limit|"
    r"finish[_\s-]?reason[\"':=\s]+length|stop[_\s-]?reason[\"':=\s]+max[_\s-]?tokens|"
    r"incomplete[_\s-]?reason[\"':=\s]+max[_\s-]?output[_\s-]?tokens)"
)
_MAX_TOKENS_REASONS = {"length", "max_tokens", "max_output_tokens"}
_MOM_FIRST_REVIEW_SYSTEM = (
    "You are Mom, a senior engineering advisor helping a worker agent address its first code "
    "review rejection on a Kanban card. Do NOT take over the task and do NOT suggest delegating "
    "to another model. Address EVERY Critical and Important finding raised by the reviewer "
    "(never stop after the first finding). In at most 220 words, explain the root cause of each "
    "finding and give concrete, minimal fixes and verification tests the worker must run before "
    "requesting review again."
)

_nudged_runs: set[tuple[str, str]] = set()


def _is_protected_card(task: Any, routes: dict[str, Any]) -> bool:
    text = f"{getattr(task, 'title', '') or ''}\n{getattr(task, 'body', '') or ''}".lower()
    human_m = (routes.get("human_marker") or "[human]").lower()
    local_m = (routes.get("local_only_marker") or "[local-only]").lower()
    return (bool(human_m) and human_m in text) or (bool(local_m) and local_m in text)


def _is_bot_comment(comment: Any, *, assignee: str | None, reviewer_profile: str) -> bool:
    author = (getattr(comment, "author", "") or "").strip().lower()
    body = (getattr(comment, "body", "") or "").lstrip()
    body_l = body.lower()
    if body_l.startswith("[you via calling-mom]"):
        return False
    if author in _BOT_AUTHORS:
        return True
    if assignee and author == assignee.strip().lower():
        return True
    if reviewer_profile and author == reviewer_profile.strip().lower():
        return True
    if body_l.startswith("[superpowers/") or body_l.startswith(_CALLING_MOM_OWN_PREFIXES):
        return True
    if _CALLING_MOM_ADVICE_RE.match(body):
        return True
    return False


def _is_calling_mom_advice(comment: Any) -> bool:
    body = (getattr(comment, "body", "") or "").lstrip()
    body_l = body.lower()
    author = (getattr(comment, "author", "") or "").strip().lower()
    if body_l.startswith("[superpowers/"):
        return False
    return bool(
        _CALLING_MOM_ADVICE_RE.match(body)
        or body_l.startswith(("[mom answered]", "[olymp answered]"))
        or author == "advisor"
    )


def _is_automated_unblock(events: list[Any], idx: int, comments: list[Any]) -> bool:
    """Detect calling-mom automated unblocks (paired with model_override_set or [mom answered])."""
    ev = events[idx]
    ev_ts = int(ev.created_at)
    for other in events:
        if other.kind == "model_override_set" and abs(ev_ts - int(other.created_at)) <= 5:
            return True
    for c in comments:
        body_l = (getattr(c, "body", "") or "").lstrip().lower()
        if body_l.startswith(("[mom answered]", "[olymp answered]")):
            if abs(ev_ts - int(c.created_at)) <= 5:
                return True
    return False


def analyze_card_reviews(
    task: Any,
    comments: list[Any],
    events: list[Any],
    *,
    mom_model: str,
    reviewer_profile: str,
) -> dict[str, Any]:
    """Compute active rejection counts, Mom pin state, advisory presence, and explicit human resets."""
    assignee = getattr(task, "assignee", None)
    reset_ts = 0
    reset_event_id = 0

    # 1. Explicit manual human unblock events
    for idx, ev in enumerate(events):
        if ev.kind == "unblocked" and not _is_automated_unblock(events, idx, comments):
            if int(ev.created_at) >= reset_ts:
                reset_ts = int(ev.created_at)
                reset_event_id = max(reset_event_id, int(ev.id))

    # 2. Explicit human retry/resume directive comments (NEVER routine questions/comments)
    for c in comments:
        if _is_bot_comment(c, assignee=assignee, reviewer_profile=reviewer_profile):
            continue
        if _EXPLICIT_HUMAN_RETRY_RE.search(getattr(c, "body", "") or ""):
            if int(c.created_at) >= reset_ts:
                reset_ts = int(c.created_at)

    # Active changes_requested events strictly after explicit human reset
    active_rejects = [
        ev for ev in events
        if ev.kind == "changes_requested"
        and int(ev.id) > reset_event_id
        and int(ev.created_at) > reset_ts
    ]
    latest_rev = active_rejects[-1] if active_rejects else None
    latest_rev_id = int(latest_rev.id) if latest_rev is not None else None
    latest_rev_ts = int(latest_rev.created_at) if latest_rev is not None else 0

    # Locate when Mom model override was pinned (either by superpowers or calling-mom)
    mom_pin_event_id = 0
    mom_pin_ts = 0
    if mom_model and getattr(task, "model_override", None) == mom_model:
        pin_events = [
            ev for ev in events
            if ev.kind == "model_override_set"
            and (ev.payload or {}).get("model") == mom_model
        ]
        if pin_events:
            mom_pin_event_id = int(pin_events[-1].id)
            mom_pin_ts = int(pin_events[-1].created_at)

    mom_rejects = []
    if mom_model and getattr(task, "model_override", None) == mom_model:
        floor_id = max(reset_event_id, mom_pin_event_id)
        floor_ts = max(reset_ts, mom_pin_ts)
        mom_rejects = [
            ev for ev in active_rejects
            if int(ev.id) > floor_id and int(ev.created_at) >= floor_ts
        ]

    sp_marker = f"[superpowers/mom-advice:rev-{latest_rev_id}]" if latest_rev_id is not None else ""
    sp_timeout_marker = f"[superpowers/mom-advice-timeout:rev-{latest_rev_id}]" if latest_rev_id is not None else ""
    sp_error_marker = f"[superpowers/mom-advice-error:rev-{latest_rev_id}]" if latest_rev_id is not None else ""
    has_sp_advice = bool(
        latest_rev_id is not None
        and any(
            sp_marker in (c.body or "")
            or sp_timeout_marker in (c.body or "")
            or sp_error_marker in (c.body or "")
            for c in comments
        )
    )
    has_cm_advice_since_latest = bool(
        latest_rev_id is not None
        and any(_is_calling_mom_advice(c) and int(c.created_at) >= latest_rev_ts for c in comments)
    )

    # Post-Mom native advisory check (e.g. calling-mom second_opinion / Olymp / advisor after Mom took over)
    post_mom_floor_ts = max(reset_ts, mom_pin_ts)
    has_post_mom_advisory = bool(
        mom_model
        and getattr(task, "model_override", None) == mom_model
        and any(_is_calling_mom_advice(c) and int(c.created_at) >= post_mom_floor_ts for c in comments)
    )

    return {
        "reset_after_ts": reset_ts,
        "reset_after_event_id": reset_event_id,
        "active_rejections": len(active_rejects),
        "latest_rejection_event_id": latest_rev_id,
        "latest_rejection_ts": latest_rev_ts,
        "mom_pinned_at_event_id": mom_pin_event_id,
        "mom_rejections": len(mom_rejects),
        "has_superpowers_advice_for_latest": has_sp_advice,
        "has_calling_mom_advice_since_latest": has_cm_advice_since_latest,
        "has_post_mom_advisory": has_post_mom_advisory,
    }


def _format_card_body_for_mom(body: str) -> str:
    """Preserve both the card header/links and the task-specific section at the tail."""
    text = (body or "").strip()
    if len(text) <= 2800:
        return text
    return f"{text[:1000]}\n\n[... middle contract omitted ...]\n\n{text[-1800:]}"


def _build_first_review_messages(
    task: Any,
    comments: list[Any],
    *,
    reviewer_profile: str = "",
) -> list[dict[str, str]]:
    recent = comments[-8:]
    rev_author = (reviewer_profile or "").strip().lower()
    reviewer_indices: list[int] = []
    for idx in range(len(recent) - 1, -1, -1):
        author_l = (getattr(recent[idx], "author", "") or "").strip().lower()
        body_l = (getattr(recent[idx], "body", "") or "").lstrip().lower()
        if (
            (rev_author and author_l == rev_author)
            or author_l == "reviewer"
            or body_l.startswith(("changes requested", "[review] changes requested"))
        ):
            reviewer_indices.append(idx)
            if len(reviewer_indices) >= 2:
                break
    full_indices = set(reviewer_indices) if reviewer_indices else ({len(recent) - 1} if recent else set())

    lines: list[str] = []
    for idx, c in enumerate(recent):
        limit = 4000 if idx in full_indices else 600
        body = (getattr(c, "body", "") or "")
        snippet = body if len(body) <= limit else f"{body[:limit]}... [truncated]"
        lines.append(f"- [{c.author}] {snippet}")
    comment_text = "\n".join(lines)

    summary = (getattr(task, "summary", None) or "").strip()
    summary_block = f"\nLatest card summary:\n{summary[:1200]}\n" if summary else ""
    body_block = _format_card_body_for_mom(getattr(task, "body", "") or "")
    raw_user = (
        f"Card: {getattr(task, 'title', '')}\n"
        f"{body_block}\n"
        f"{summary_block}\n"
        f"Recent card comments & full reviewer findings:\n{comment_text}"
    )
    redacted = _hermes.redact_text(raw_user)
    return [
        {"role": "system", "content": _MOM_FIRST_REVIEW_SYSTEM},
        {"role": "user", "content": redacted},
    ]


def _detect_context_length_exceeded(exc: BaseException | None) -> str | None:
    """Detect when Mom's context window is too small to fit the card prompt/history."""
    if exc is None:
        return None
    msg = str(exc)
    if _CONTEXT_LENGTH_ERR_RE.search(msg):
        return f"provider reported context window exceeded ({type(exc).__name__}: {msg[:180]})"
    return None


def _escalate_context_length_error_to_human(
    *,
    board: str | None,
    task_id: str,
    rev_id: int,
    provider: str,
    model: str,
    reason: str,
) -> None:
    """Record context-window overflow on the card and block it so the human can choose a bigger-context model."""
    logger.error(
        "superpowers: Mom first-review advice exceeded context window on %s/%s for %s: %s",
        provider,
        model,
        task_id,
        reason,
    )
    with _hermes.connect_board(board) as conn:
        marker = f"[superpowers/mom-advice-error:rev-{rev_id}]"
        existing = _hermes.list_comments(conn, task_id)
        if not any(marker in (c.body or "") for c in existing):
            _hermes.add_comment(
                conn,
                task_id,
                author="superpowers",
                body=(
                    f"{marker} Mom ({provider}/{model}) does not have a large enough context window "
                    f"to send all card data: {reason}.\n"
                    "Action required: configure a Mom model with a larger context window "
                    "(e.g. `hermes superpowers setup` or update `calling_mom.mom` / `superpowers.mom`), "
                    "then unblock this card or post `/retry`."
                ),
            )
        _hermes.block_card(
            conn,
            task_id,
            reason=(
                f"Mom ({provider}/{model}) context window is too small for this card ({reason}). "
                "Choose a model with a larger context window and unblock or post /retry."
            ),
            kind="needs_input",
        )
        activity.record_event(
            conn,
            task_id=task_id,
            event="mom_advice_error",
            actor="superpowers",
            model=activity.format_model_label(model, provider),
            summary=f"Context window exceeded: {reason}",
            board=board,
        )


def _detect_max_tokens_exhausted(
    res: Any = None,
    exc: BaseException | None = None,
    *,
    max_tokens: int,
) -> str | None:
    """Detect when Mom exhausted ``max_tokens`` / ``max_output_tokens`` (reasoning starvation, truncation, or provider error)."""
    if exc is not None:
        msg = str(exc)
        if _MAX_TOKENS_ERR_RE.search(msg):
            return f"provider reported max_tokens exhaustion ({type(exc).__name__}: {msg[:180]})"
        return None
    if res is None:
        return None

    audit = getattr(res, "audit", None)
    audit_dict = audit if isinstance(audit, dict) else {}
    for attr in ("finish_reason", "stop_reason", "incomplete_reason"):
        raw_reason = getattr(res, attr, None)
        if raw_reason is None:
            raw_reason = audit_dict.get(attr)
        reason_s = str(raw_reason or "").strip().lower()
        if reason_s in _MAX_TOKENS_REASONS:
            return f"response stopped due to {attr}={reason_s!r} at max_tokens={max_tokens}"

    usage = getattr(res, "usage", None)
    try:
        out_tokens = int(getattr(usage, "output_tokens", 0) or 0)
    except (TypeError, ValueError):
        out_tokens = 0
    text = (getattr(res, "text", None) or "").strip()
    if max_tokens > 0 and out_tokens >= max_tokens:
        if not text:
            return (
                f"empty reply after consuming {out_tokens}/{max_tokens} output tokens "
                "(likely exhausted by reasoning tokens)"
            )
        return f"output hit max_tokens ceiling ({out_tokens}/{max_tokens} output tokens — likely truncated)"
    if max_tokens > 0 and not text and out_tokens >= max(1, int(max_tokens * 0.95)):
        return (
            f"empty reply after consuming {out_tokens}/{max_tokens} output tokens "
            "(likely exhausted by reasoning tokens)"
        )
    return None


def _escalate_max_tokens_error_to_human(
    *,
    board: str | None,
    task_id: str,
    rev_id: int,
    provider: str,
    model: str,
    max_tokens: int,
    reason: str,
) -> None:
    """Record the max_tokens failure on the card and block it for human config remediation."""
    logger.error(
        "superpowers: Mom first-review advice hit max_tokens (%d) on %s/%s for %s: %s",
        max_tokens,
        provider,
        model,
        task_id,
        reason,
    )
    with _hermes.connect_board(board) as conn:
        marker = f"[superpowers/mom-advice-error:rev-{rev_id}]"
        existing = _hermes.list_comments(conn, task_id)
        if not any(marker in (c.body or "") for c in existing):
            _hermes.add_comment(
                conn,
                task_id,
                author="superpowers",
                body=(
                    f"{marker} Mom ({provider}/{model}) exhausted `mom_advice_max_output_tokens={max_tokens}`: "
                    f"{reason}.\n"
                    "Did NOT fall back to Alt Mom because switching models with the same output-token ceiling "
                    "would hit the same configuration issue.\n"
                    "Action required: increase `superpowers.mom_advice_max_output_tokens` "
                    "(e.g. `hermes superpowers setup --max-tokens 8000` or in `config.yaml`), "
                    "then unblock this card or post `/retry`."
                ),
            )
        _hermes.block_card(
            conn,
            task_id,
            reason=(
                f"Mom ({provider}/{model}) exhausted mom_advice_max_output_tokens={max_tokens} ({reason}). "
                "Raise superpowers.mom_advice_max_output_tokens and unblock or post /retry."
            ),
            kind="needs_input",
        )
        activity.record_event(
            conn,
            task_id=task_id,
            event="mom_advice_error",
            actor="superpowers",
            model=activity.format_model_label(model, provider),
            summary=f"Exhausted mom_advice_max_output_tokens={max_tokens}: {reason}",
            board=board,
        )


def _run_mom_advisory_bg(
    ctx: Any,
    *,
    board: str | None,
    task_id: str,
    rev_id: int,
    key: str,
    messages: list[dict[str, str]],
    mom_provider: str,
    mom_model: str,
    timeout_s: float,
    max_tokens: int,
    done_event: threading.Event,
    alt_mom_provider: str = "",
    alt_mom_model: str = "",
) -> None:
    """Execute Mom-only LLM call (falling back to Alt Mom on transient failures; escalating max_tokens errors to human)."""
    try:
        llm = getattr(ctx, "llm", None)
        if llm is None or not hasattr(llm, "complete"):
            state.finish_advisory(key, "failed", note="ctx.llm unavailable")
            return

        attempts: list[tuple[str, str]] = [(mom_provider, mom_model)]
        if alt_mom_provider and alt_mom_model and (alt_mom_provider, alt_mom_model) != (mom_provider, mom_model):
            attempts.append((alt_mom_provider, alt_mom_model))

        started = time.monotonic()
        used_provider, used_model = mom_provider, mom_model
        text = ""
        last_err = ""
        for idx, (prov, mod) in enumerate(attempts):
            remaining_t = max(0.5, float(timeout_s) - (time.monotonic() - started))
            try:
                res = llm.complete(
                    messages,
                    provider=prov,
                    model=mod,
                    max_tokens=max_tokens,
                    timeout=remaining_t,
                    purpose="superpowers-review-advice",
                )
                max_tok_reason = _detect_max_tokens_exhausted(res=res, max_tokens=max_tokens)
                if max_tok_reason:
                    _escalate_max_tokens_error_to_human(
                        board=board,
                        task_id=task_id,
                        rev_id=rev_id,
                        provider=prov,
                        model=mod,
                        max_tokens=max_tokens,
                        reason=max_tok_reason,
                    )
                    state.finish_advisory(key, "config_error", note=max_tok_reason)
                    return
                candidate = (getattr(res, "text", None) or "").strip()
                if candidate:
                    text = candidate
                    used_provider, used_model = prov, mod
                    break
                last_err = f"empty reply from {prov}/{mod}"
            except Exception as exc:
                ctx_reason = _detect_context_length_exceeded(exc)
                if ctx_reason:
                    _escalate_context_length_error_to_human(
                        board=board,
                        task_id=task_id,
                        rev_id=rev_id,
                        provider=prov,
                        model=mod,
                        reason=ctx_reason,
                    )
                    state.finish_advisory(key, "config_error", note=f"context_length: {ctx_reason}")
                    return
                max_tok_reason = _detect_max_tokens_exhausted(exc=exc, max_tokens=max_tokens)
                if max_tok_reason:
                    _escalate_max_tokens_error_to_human(
                        board=board,
                        task_id=task_id,
                        rev_id=rev_id,
                        provider=prov,
                        model=mod,
                        max_tokens=max_tokens,
                        reason=max_tok_reason,
                    )
                    state.finish_advisory(key, "config_error", note=f"max_tokens: {max_tok_reason}")
                    return
                last_err = f"{type(exc).__name__}: {str(exc)[:160]}"
                logger.warning(
                    "superpowers: Mom first-review advice attempt %d (%s/%s) failed for %s: %s",
                    idx + 1,
                    prov,
                    mod,
                    task_id,
                    exc,
                )

        if not text:
            state.finish_advisory(key, "failed", note=last_err or "empty reply")
            return
        current = state.get_advisory(key)
        if current and current.get("status") == "timed_out":
            return
        with _hermes.connect_board(board) as conn:
            marker = f"[superpowers/mom-advice:rev-{rev_id}]"
            existing = _hermes.list_comments(conn, task_id)
            if not any(marker in (c.body or "") for c in existing):
                _hermes.add_comment(
                    conn,
                    task_id,
                    author="superpowers",
                    body=(
                        f"{marker} Mom second opinion after failed review #1 "
                        f"({used_provider}/{used_model}, worker retains execution):\n{text}"
                    ),
                )
            fallback_tag = " (Alt Mom fallback)" if (used_provider, used_model) != (mom_provider, mom_model) else ""
            activity.record_event(
                conn,
                task_id=task_id,
                event="mom_advice",
                actor="superpowers",
                model=activity.format_model_label(used_model, used_provider),
                summary=f"1st-review Mom advice posted{fallback_tag}: {text}",
                board=board,
                dedupe_key=f"sp_advice:{board or 'default'}:{task_id}:{rev_id}",
            )
        state.finish_advisory(key, "completed", note="advice posted")
    except Exception as exc:
        logger.warning("superpowers: Mom first-review advice failed for %s: %s", task_id, exc)
        state.finish_advisory(key, "failed", note=f"{type(exc).__name__}: {str(exc)[:160]}")
    finally:
        done_event.set()


def request_mom_first_review_advice(
    ctx: Any,
    task: Any,
    comments: list[Any],
    *,
    board: str | None,
    rev_id: int,
    mom_provider: str,
    mom_model: str,
    timeout_s: float,
    wait_s: float,
    max_tokens: int,
    alt_mom_provider: str = "",
    alt_mom_model: str = "",
    reviewer_profile: str = "",
) -> str:
    """Start (or attach to) a persistent, deduplicated Mom-only consultation.

    Returns one of: ``"mom_advice_posted"``, ``"mom_advice_pending"``,
    ``"mom_advice_timed_out"``, ``"mom_advice_failed"``, ``"already_done"``.
    """
    key = state.advisory_key(board, task.id, rev_id)
    outcome, rec = state.claim_advisory(key, timeout_s=timeout_s)
    if outcome == "already_done":
        return "already_done"
    if outcome == "timed_out":
        return "mom_advice_timed_out"
    if outcome == "in_flight":
        return "mom_advice_pending"

    messages = _build_first_review_messages(task, comments, reviewer_profile=reviewer_profile)
    done_event = threading.Event()
    t = threading.Thread(
        target=_run_mom_advisory_bg,
        kwargs={
            "ctx": ctx,
            "board": board,
            "task_id": task.id,
            "rev_id": rev_id,
            "key": key,
            "messages": messages,
            "mom_provider": mom_provider,
            "mom_model": mom_model,
            "alt_mom_provider": alt_mom_provider,
            "alt_mom_model": alt_mom_model,
            "timeout_s": timeout_s,
            "max_tokens": max_tokens,
            "done_event": done_event,
        },
        name=f"superpowers-mom-{task.id}",
        daemon=True,
    )
    t.start()
    finished = done_event.wait(timeout=max(0.0, float(wait_s)))
    latest = state.get_advisory(key) or rec
    status = latest.get("status")
    if finished and status == "completed":
        return "mom_advice_posted"
    if finished and status == "config_error":
        note = str(latest.get("note") or "")
        if note.startswith("context_length:"):
            return "blocked_context_length_error"
        return "blocked_max_tokens_error"
    if status == "timed_out" or time.time() >= float(latest.get("deadline_at") or 0.0):
        state.finish_advisory(key, "timed_out", note="timeout reached")
        return "mom_advice_timed_out"
    if finished and status == "failed":
        return "mom_advice_failed"
    return "mom_advice_pending"


def _board_advisor_active(routes: dict[str, Any], board: str | None) -> bool:
    if not routes.get("advisor_enabled"):
        return False
    boards = routes.get("advisor_boards") or []
    return "*" in boards or (board or "default") in boards


def process_card_escalation(
    ctx: Any,
    conn: Any,
    task_id: str,
    *,
    board: str | None = None,
    in_hook: bool = True,
    max_wait_s: float | None = None,
) -> dict[str, Any]:
    """Evaluate and apply Superpowers' review-failure escalation ladder for one card."""
    task = _hermes.get_task(conn, task_id)
    if task is None:
        return {"action": "not_found"}

    raw_cfg = _hermes.load_config()
    sp_cfg = config.load_superpowers_config(raw_cfg)
    routes = config.resolve_effective_mom_routes(raw_cfg)

    if _is_protected_card(task, routes):
        return {"action": "skipped_protected"}
    if task.status in {"review", "done", "archived"}:
        return {"action": "skipped_status", "status": task.status}

    mom_model = routes["mom_model"]
    mom_provider = routes["mom_provider"]
    alt_mom_model = routes["mom_fallback_model"]
    alt_mom_provider = routes["mom_fallback_provider"]
    reviewer_profile = routes["reviewer_profile"]
    comments = _hermes.list_comments(conn, task.id)
    events = _hermes.list_events(conn, task.id)
    info = analyze_card_reviews(
        task, comments, events, mom_model=mom_model, reviewer_profile=reviewer_profile
    )

    active = info["active_rejections"]
    rev_id = info["latest_rejection_event_id"]
    if active == 0 or rev_id is None:
        return {"action": "noop", "active_rejections": 0}

    # Already pinned to a non-Mom override (e.g. custom user/calling-mom override) -> never overwrite
    if task.model_override and mom_model and task.model_override != mom_model:
        return {"action": "skipped_existing_override", "model_override": task.model_override}

    # Stage 1: After 1st failed review -> Mom-only second_opinion (no takeover, no Olymp)
    if (
        not task.model_override
        and active < sp_cfg["worker_review_failures_before_mom"]
        and active >= 1
    ):
        if not sp_cfg["mom_advice_on_first_review_failure"] or not (mom_model and mom_provider):
            return {"action": "skipped_mom_unconfigured"}
        if info["has_superpowers_advice_for_latest"]:
            return {"action": "already_advised"}
        key = state.advisory_key(board, task.id, rev_id)
        if info["has_calling_mom_advice_since_latest"]:
            state.finish_advisory(key, "completed", note="calling_mom_advised")
            return {"action": "skipped_calling_mom_advised"}

        timeout_s = float(sp_cfg["mom_advice_timeout_s"])
        wait_s = _hermes.effective_hook_timeout(timeout_s, in_hook=in_hook, raw_config=raw_cfg)
        if max_wait_s is not None:
            wait_s = max(0.0, min(wait_s, float(max_wait_s)))
        outcome = request_mom_first_review_advice(
            ctx,
            task,
            comments,
            board=board,
            rev_id=rev_id,
            mom_provider=mom_provider,
            mom_model=mom_model,
            alt_mom_provider=alt_mom_provider,
            alt_mom_model=alt_mom_model,
            timeout_s=timeout_s,
            wait_s=wait_s,
            max_tokens=int(sp_cfg["mom_advice_max_output_tokens"]),
            reviewer_profile=reviewer_profile,
        )
        if outcome == "mom_advice_timed_out":
            _record_timeout_note_once(conn, task.id, rev_id, timeout_s)
        return {"action": outcome, "rev_id": rev_id}

    # Stage 2: After N failed reviews (default 2) on regular worker -> pin Mom model on same card
    if not task.model_override and active >= sp_cfg["worker_review_failures_before_mom"]:
        if not (mom_model and mom_provider):
            return {"action": "skipped_mom_unconfigured"}
        _hermes.set_model_override(conn, task.id, mom_model, provider=mom_provider)
        marker = f"[superpowers/review-escalation:rev-{rev_id}]"
        if not any(marker in (c.body or "") for c in comments):
            _hermes.add_comment(
                conn,
                task.id,
                author="superpowers",
                body=(
                    f"{marker} Card failed code review {active} times under the regular worker. "
                    f"Escalated execution model to Mom ({mom_provider}/{mom_model}) on this same card. "
                    "Read all prior reviewer findings and Mom advice before editing."
                ),
            )
        activity.record_event(
            conn,
            task_id=task.id,
            event="mom_takeover",
            actor="superpowers",
            model=activity.format_model_label(mom_model, mom_provider),
            summary=f"Escalated execution model to Mom after {active} failed reviews",
            board=board,
            dedupe_key=f"sp_takeover:{board or 'default'}:{task.id}:{rev_id}",
        )
        return {"action": "escalated_to_mom", "model": mom_model, "provider": mom_provider}

    # Stage 3: Card already running on Mom and failed review again
    if mom_model and task.model_override == mom_model and info["mom_rejections"] >= 1:
        advisor_possible = _board_advisor_active(routes, board)
        if advisor_possible and not info["has_post_mom_advisory"]:
            # Do NOT prematurely auto-block! Let Mom invoke calling-mom's native second_opinion / Olymp gate first.
            return {"action": "awaiting_native_advisory", "mom_rejections": info["mom_rejections"]}
        if info["mom_rejections"] >= sp_cfg["mom_failures_after_advice_before_human"]:
            if task.status != "blocked":
                _hermes.block_card(
                    conn,
                    task.id,
                    reason=(
                        f"Failed code review {info['mom_rejections']} times after Mom escalation and advisory guidance. "
                        "Human guidance required (unblock or post /retry with instructions to reset counters)."
                    ),
                    kind="needs_input",
                )
            activity.record_event(
                conn,
                task_id=task.id,
                event="human_pause",
                actor="superpowers",
                model=activity.format_model_label(mom_model, mom_provider),
                summary=f"Paused for human guidance after {info['mom_rejections']} failed Mom reviews",
                board=board,
                dedupe_key=f"sp_human_pause:{board or 'default'}:{task.id}:{rev_id}",
            )
            return {"action": "blocked_for_human", "mom_rejections": info["mom_rejections"]}
        return {"action": "mom_retry_allowed", "mom_rejections": info["mom_rejections"]}

    return {"action": "noop", "active_rejections": active}


def _record_timeout_note_once(conn: Any, task_id: str, rev_id: int, timeout_s: float) -> None:
    marker = f"[superpowers/mom-advice-timeout:rev-{rev_id}]"
    existing = _hermes.list_comments(conn, task_id)
    if not any(marker in (c.body or "") for c in existing):
        _hermes.add_comment(
            conn,
            task_id,
            author="superpowers",
            body=(
                f"{marker} Mom first-review advice timed out after {timeout_s:g}s; "
                "failing open so the worker proceeds using the reviewer's findings."
            ),
        )


def enforce_human_decision_cards(conn: Any, *, board: str | None = None) -> list[str]:
    """Ensure [Decision] human cards remain safely held in blocked (needs_input) once Final Review passes."""
    held: list[str] = []
    ready_marker = "[superpowers/decision-ready]"
    routes = config.read_calling_mom_routes()
    human_marker = (routes.get("human_marker") or "[human]").lower()
    for task in _hermes.list_tasks(conn):
        title = task.title or ""
        if "[Decision]" not in title or human_marker not in title.lower():
            continue
        if task.status in {"done", "archived"}:
            continue
        parents = _hermes.parent_ids(conn, task.id)
        if not parents:
            continue
        parents_done = all(
            (p := _hermes.get_task(conn, pid)) is not None and p.status == "done"
            for pid in parents
        )
        if parents_done:
            if task.status != "blocked" or task.block_kind != "needs_input":
                _hermes.block_card(
                    conn,
                    task.id,
                    reason="Implementation and independent Final Whole-Branch Review are complete! Ready for your final branch decision.",
                    kind="needs_input",
                )
            comments = _hermes.list_comments(conn, task.id)
            if not any(ready_marker in (c.body or "") for c in comments):
                _hermes.add_comment(
                    conn,
                    task.id,
                    author="superpowers",
                    body=(
                        f"{ready_marker} All tasks and Final Whole-Branch Review passed. "
                        "This plan is ready for your final branch decision in Hermes chat "
                        "(1: Merge locally, 2: Push & PR, 3: Keep branch, 4: Discard)."
                    ),
                )
            held.append(task.id)
    return held


def on_task_claimed(ctx: Any, task_id: str | None = None, board: str | None = None, **_: Any) -> None:
    if not task_id or not _hermes.has_kanban_db():
        return
    try:
        with _hermes.connect_board(board) as conn:
            process_card_escalation(ctx, conn, task_id, board=board, in_hook=True)
    except Exception as exc:  # pragma: no cover - hook must fail open
        logger.warning("superpowers: on_task_claimed failed for %s: %s", task_id, exc)


def check_worker_pre_llm(
    ctx: Any,
    *,
    task_id: str,
    board: str | None = None,
) -> dict[str, str] | None:
    """Evaluate review-failure escalation inside the worker before its first LLM call.

    Essential under Hermes's multi-profile gateway multiplexer, where ``on_kanban_dispatch_tick``
    and ``kanban_task_claimed`` run in the ``default`` profile without this profile's plugin/config.
    If Stage 2 (Mom takeover) fires here, we pin ``model_override`` to Mom, self-reclaim the card
    back to ``ready`` (clearing ``consecutive_failures``), and veto the current turn with zero LLM
    tokens spent so the dispatcher immediately spawns Mom on the next tick.
    """
    if not task_id or not _hermes.has_kanban_db():
        return None
    try:
        raw_cfg = _hermes.load_config()
        routes = config.resolve_effective_mom_routes(raw_cfg)
        if routes["reviewer_profile"] and _hermes.current_profile() == routes["reviewer_profile"]:
            return None
        with _hermes.connect_board(board) as conn:
            res = process_card_escalation(ctx, conn, task_id, board=board, in_hook=True)
            action = res.get("action")
            if action == "escalated_to_mom":
                prov = res.get("provider") or routes["mom_provider"]
                mod = res.get("model") or routes["mom_model"]
                _hermes.reclaim_task_self(
                    conn,
                    task_id,
                    reason=f"Superpowers escalated card to Mom ({prov}/{mod}) after repeated review failures",
                )
                return {
                    "action": "block",
                    "message": (
                        f"Superpowers escalated this card to Mom ({prov}/{mod}) after repeated failed reviews "
                        "and re-queued it for Mom dispatch."
                    ),
                }
            if action == "blocked_for_human":
                return {
                    "action": "block",
                    "message": (
                        "Superpowers paused this card for human guidance after repeated Mom review failures."
                    ),
                }
            if action in {"blocked_max_tokens_error", "blocked_context_length_error"}:
                return {
                    "action": "block",
                    "message": (
                        f"Superpowers paused this card for human model-configuration remediation ({action})."
                    ),
                }
    except Exception as exc:  # pragma: no cover - hook must fail open
        logger.warning("superpowers: check_worker_pre_llm failed for %s: %s", task_id, exc)
    return None


def on_dispatch_tick(ctx: Any, board: str | None = None, **_: Any) -> None:
    if not _hermes.has_kanban_db():
        return
    try:
        raw_cfg = _hermes.load_config()
        sp_cfg = config.load_superpowers_config(raw_cfg)
        tick_budget = _hermes.effective_hook_timeout(
            float(sp_cfg["mom_advice_timeout_s"]), in_hook=True, raw_config=raw_cfg
        )
        tick_deadline = time.monotonic() + tick_budget
        with _hermes.connect_board(board) as conn:
            enforce_human_decision_cards(conn, board=board)
            for task in _hermes.list_tasks(conn, status="ready"):
                remaining = max(0.0, tick_deadline - time.monotonic())
                process_card_escalation(
                    ctx, conn, task.id, board=board, in_hook=True, max_wait_s=remaining
                )
    except Exception as exc:  # pragma: no cover - hook must fail open
        logger.warning("superpowers: on_dispatch_tick failed on %s: %s", board, exc)


_CMD_SEP_RE = re.compile(r"(?:&&|\|\||\$\(|[;&|\n(`])")
_ENV_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_WRAPPER_BINS = frozenset({"e" + "nv", "nohup", "command"})
_PRIV_ESC_BINS = frozenset({"su" + "do", "pkexec", "doas", "su"})


def _strip_plain_quotes(command: str) -> str:
    """Replace single/double quoted literals with spaces while keeping command substitutions inspectable."""
    out: list[str] = []
    i = 0
    n = len(command)
    in_single = False
    in_double = False
    while i < n:
        ch = command[i]
        if in_single:
            if ch == "'":
                in_single = False
            out.append(" ")
            i += 1
        elif in_double:
            if ch == "\\" and i + 1 < n:
                out.append("  ")
                i += 2
            elif ch == '"':
                in_double = False
                out.append(" ")
                i += 1
            elif ch == "$" and i + 1 < n and command[i + 1] == "(":
                out.append("$(")
                i += 2
                depth = 1
                while i < n and depth > 0:
                    c2 = command[i]
                    if c2 == "(":
                        depth += 1
                    elif c2 == ")":
                        depth -= 1
                    out.append(c2)
                    i += 1
            else:
                out.append(" ")
                i += 1
        else:
            if ch == "'":
                in_single = True
                out.append(" ")
                i += 1
            elif ch == '"':
                in_double = True
                out.append(" ")
                i += 1
            else:
                out.append(ch)
                i += 1
    return "".join(out)


def _detect_privilege_escalation(command: str) -> str | None:
    """Return the matched root/privilege-escalation binary name, or None."""
    if not command or not command.strip():
        return None
    cleaned = _strip_plain_quotes(command)
    for segment in _CMD_SEP_RE.split(cleaned):
        tokens = segment.strip().split()
        idx = 0
        while idx < len(tokens):
            tok = tokens[idx].rstrip(")")
            if _ENV_ASSIGN_RE.match(tok) or tok in _WRAPPER_BINS:
                idx += 1
                continue
            base = os.path.basename(tok)
            if base in _PRIV_ESC_BINS:
                return base
            break
    return None


def on_pre_tool(
    ctx: Any,
    tool_name: str = "",
    args: dict | None = None,
    session_id: str | None = None,
    **_: Any,
) -> dict[str, str] | None:
    """Block closed-session tools, privilege escalation, chat background daemons, and gate Worker Attempt-2."""
    sid = str(session_id or "").strip()
    if sid:
        closed = state.get_closed_session(sid)
        if closed is not None:
            return {
                "action": "block",
                "message": (
                    "This session is closed after /refresh-session. "
                    "Do not call additional tools — finish your brief closing handoff confirmation "
                    "and ask the user to start a new chat session."
                ),
            }
    task_id = os.environ.get("HERMES_KANBAN_TASK", "").strip()

    if tool_name == "terminal" and isinstance(args, dict):
        cmd_str = str(args.get("command") or "")
        priv = _detect_privilege_escalation(cmd_str)
        if priv:
            return {
                "action": "block",
                "message": (
                    f"Blocked by Superpowers: `{priv}` / root privilege-escalation commands are disabled "
                    "(they trigger interactive modal prompts and fail in unattended Kanban workers). "
                    "Use user-space tools (venv, uv, nvm, embedded DB) or ask the user to install system packages manually."
                ),
            }
        if not task_id and bool(args.get("background")):
            return {
                "action": "block",
                "message": (
                    "Blocked by Superpowers: background terminal processes (`background=True`) are disabled "
                    "in interactive chat so sessions stay clean with no dangling tasks. Run commands synchronously "
                    "in the foreground and start/stop any temporary service (e.g., embedded DB) inside a single "
                    "self-cleaning command or test fixture."
                ),
            }

    if not task_id or not _hermes.has_kanban_db():
        return None
    board = os.environ.get("HERMES_KANBAN_BOARD", "").strip() or None
    try:
        raw_cfg = _hermes.load_config()
        sp_cfg = config.load_superpowers_config(raw_cfg)
        routes = config.resolve_effective_mom_routes(raw_cfg)
        if not sp_cfg["mom_advice_on_first_review_failure"]:
            return None
        if routes["reviewer_profile"] and _hermes.current_profile() == routes["reviewer_profile"]:
            return None

        with _hermes.connect_board(board) as conn:
            task = _hermes.get_task(conn, task_id)
            if task is None or _is_protected_card(task, routes) or task.model_override:
                return None
            if task.status in {"review", "done", "archived"}:
                return None
            comments = _hermes.list_comments(conn, task_id)
            events = _hermes.list_events(conn, task_id)
            info = analyze_card_reviews(
                task, comments, events, mom_model=routes["mom_model"], reviewer_profile=routes["reviewer_profile"]
            )
            active = info["active_rejections"]
            rev_id = info["latest_rejection_event_id"]
            if active < 1 or active >= sp_cfg["worker_review_failures_before_mom"] or rev_id is None:
                return None
            if info["has_superpowers_advice_for_latest"] or info["has_calling_mom_advice_since_latest"]:
                return None

            timeout_s = float(sp_cfg["mom_advice_timeout_s"])
            hook_slice = _hermes.effective_hook_timeout(timeout_s, in_hook=True, raw_config=raw_cfg)
            hook_start = time.monotonic()

            key = state.advisory_key(board, task_id, rev_id)
            rec = state.get_advisory(key)
            if rec is None:
                # Direct worker start without a prior dispatch tick -> trigger Mom advice now
                res = process_card_escalation(ctx, conn, task_id, board=board, in_hook=True)
                if res["action"] != "mom_advice_pending":
                    return None
                rec = state.get_advisory(key)

            if rec is None:
                return None
            if rec.get("status") == "timed_out":
                _record_timeout_note_once(conn, task_id, rev_id, timeout_s)
                return None
            if rec.get("status") in {"completed", "failed", "config_error"}:
                return None

            # Still pending: wait only for remaining share of this single hook slice and overall deadline
            deadline_at = float(rec.get("deadline_at") or (time.time() + timeout_s))
            slice_end = min(
                hook_start + hook_slice,
                time.monotonic() + max(0.0, deadline_at - time.time()),
            )
            while time.monotonic() < slice_end:
                cur = state.get_advisory(key)
                if cur is None or cur.get("status") in {"completed", "timed_out", "failed", "config_error"}:
                    if cur and cur.get("status") == "timed_out":
                        _record_timeout_note_once(conn, task_id, rev_id, timeout_s)
                    return None
                time.sleep(0.02)

            # Re-check after bounded wait slice
            cur = state.get_advisory(key)
            if cur is None or cur.get("status") in {"completed", "failed", "config_error"}:
                return None
            if cur.get("status") == "timed_out" or time.time() >= deadline_at:
                state.finish_advisory(key, "timed_out", note="deadline reached in pre_tool_call")
                _record_timeout_note_once(conn, task_id, rev_id, timeout_s)
                return None

            remaining = max(1, round(deadline_at - time.time()))
            return {
                "action": "block",
                "message": (
                    f"Waiting for Mom's first-review advice (~{remaining}s remaining before timeout). "
                    "Do not edit files yet; call `kanban_show` again to read Mom's advice once posted."
                ),
            }
    except Exception as exc:  # pragma: no cover - hook must fail open
        logger.warning("superpowers: on_pre_tool failed for %s: %s", task_id, exc)
        return None


def on_tool_result(
    ctx: Any,
    tool_name: str = "",
    args: dict | None = None,
    result: Any = None,
    status: str | None = None,
    **_: Any,
) -> str | None:
    """Append a one-shot nudge on Mom's first ``kanban_show`` after a Mom review failure to use native ``second_opinion``."""
    if tool_name != "kanban_show" or not isinstance(result, str) or status == "error":
        return None
    task_id = os.environ.get("HERMES_KANBAN_TASK", "").strip()
    if not task_id or not _hermes.has_kanban_db():
        return None
    run_id = os.environ.get("HERMES_KANBAN_RUN_ID", "1")
    if (task_id, run_id) in _nudged_runs:
        return None
    board = os.environ.get("HERMES_KANBAN_BOARD", "").strip() or None
    try:
        raw_cfg = _hermes.load_config()
        routes = config.resolve_effective_mom_routes(raw_cfg)
        if routes["reviewer_profile"] and _hermes.current_profile() == routes["reviewer_profile"]:
            return None
        with _hermes.connect_board(board) as conn:
            task = _hermes.get_task(conn, task_id)
            if task is None or _is_protected_card(task, routes):
                return None
            if not routes["mom_model"] or task.model_override != routes["mom_model"]:
                return None
            comments = _hermes.list_comments(conn, task_id)
            events = _hermes.list_events(conn, task_id)
            info = analyze_card_reviews(
                task, comments, events, mom_model=routes["mom_model"], reviewer_profile=routes["reviewer_profile"]
            )
            if info["mom_rejections"] >= 1 and not info["has_post_mom_advisory"]:
                _nudged_runs.add((task_id, run_id))
                nudge = (
                    "\n\n[superpowers] This card already failed review while running on Mom. "
                    "Before editing files, consult `calling-mom`'s native `second_opinion` tool "
                    "with the unresolved review conflict so architectural/Olymp advisory guidance "
                    "can be recorded on the card."
                )
                return result + nudge
    except Exception as exc:  # pragma: no cover - hook must fail open
        logger.warning("superpowers: on_tool_result failed for %s: %s", task_id, exc)
    return None
