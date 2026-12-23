"""Non-intrusive single-card review-failure escalation extending Calling Mom.

Preserves 100% of Calling Mom's existing in-run advisory, pre-flight HOLD,
verify:, and Olymp mechanisms untouched. Extends only repeated code-review
rejections (``changes_requested``) with zero extra LLM calls:

1. After 1st failed review (``active_rejections < worker_review_failures_before_mom``):
   The independent reviewer's ``changes_requested`` findings return directly to
   the worker on the same card (no redundant Superpowers Mom advice call).
2. After N failed reviews (default 2): pins ``model_override`` / ``provider_override``
   to Mom on the same card without overwriting any pre-existing override. Under
   Hermes's multi-profile gateway, ``check_worker_pre_llm`` self-reclaims the card
   before the regular worker spends any tokens so the dispatcher immediately spawns Mom.
3. Subsequent failures under Mom: nudges Mom to consult Calling Mom's native
   ``second_opinion`` tool (which runs Calling Mom's untouched ``_GATE`` /
   Olymp advisory rules) before parking the card for human guidance.
4. Explicit human resume/retry reset: resets active failure counters ONLY on
   explicit human resume/retry interventions (manual human ``unblocked`` event
   or explicit human retry directive comment), never on routine questions or
   automated comments, while preserving 100% of card history.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
import os
import re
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

    # Locate when Mom model override was originally pinned after the last human reset
    # (using the FIRST pin after reset so temporary clear/restore around independent reviews
    # never loses Mom's rejection count!)
    mom_pin_event_id = 0
    mom_pin_ts = 0
    if mom_model and getattr(task, "model_override", None) == mom_model:
        pin_events = [
            ev for ev in events
            if ev.kind == "model_override_set"
            and int(ev.id) > reset_event_id
            and (ev.payload or {}).get("model") == mom_model
        ]
        if not pin_events:
            pin_events = [
                ev for ev in events
                if ev.kind == "model_override_set"
                and (ev.payload or {}).get("model") == mom_model
            ]
        if pin_events:
            mom_pin_event_id = int(pin_events[0].id)
            mom_pin_ts = int(pin_events[0].created_at)

    mom_rejects = []
    if mom_model and getattr(task, "model_override", None) == mom_model:
        floor_id = max(reset_event_id, mom_pin_event_id)
        floor_ts = max(reset_ts, mom_pin_ts)
        mom_rejects = [
            ev for ev in active_rejects
            if int(ev.id) > floor_id and int(ev.created_at) >= floor_ts
        ]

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
        "has_post_mom_advisory": has_post_mom_advisory,
    }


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

    # Stage 1: Below takeover threshold -> reviewer's findings go directly back to the worker
    if not task.model_override and active < sp_cfg["worker_review_failures_before_mom"]:
        return {"action": "worker_retry_allowed", "active_rejections": active, "rev_id": rev_id}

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
                    "Read all prior reviewer findings before editing."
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
        max_mom_fails = int(sp_cfg["mom_failures_after_advice_before_human"])
        advisor_possible = _board_advisor_active(routes, board)
        if max_mom_fails > 1 and advisor_possible and not info["has_post_mom_advisory"]:
            # Do NOT prematurely auto-block! Let Mom invoke calling-mom's native second_opinion / Olymp gate first.
            return {"action": "awaiting_native_advisory", "mom_rejections": info["mom_rejections"]}
        if info["mom_rejections"] >= max_mom_fails:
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


def clear_model_override_for_review(conn: Any, task_id: str) -> bool:
    """Clear any active worker ``model_override`` when handing off to ``reviewer`` so reviewer uses its own model."""
    task = _hermes.get_task(conn, task_id)
    if task is None or not getattr(task, "model_override", None):
        return False
    return _hermes.set_model_override(conn, task_id, None)


def ensure_independent_reviewer_assigned(
    conn: Any,
    task_id: str,
    *,
    reviewer_profile: str,
    current_profile: str,
) -> bool:
    """Ensure a card in ``review`` is assigned to ``reviewer_profile`` when that profile exists.

    Prevents an implementer that calls ``kanban_request_review`` without ``reviewer=...`` from
    leaving ``assignee`` set to itself and subsequently claiming its own review.
    Fails open (returns False) when ``reviewer_profile`` is unset, matches ``current_profile``,
    or does not exist on this Hermes install.
    """
    rev = str(reviewer_profile or "").strip()
    cur = str(current_profile or "").strip()
    if not rev or rev == cur or not _hermes.profile_exists(rev):
        return False
    task = _hermes.get_task(conn, task_id)
    if task is None or getattr(task, "status", None) != "review":
        return False
    if str(getattr(task, "assignee", "") or "").strip() == rev:
        return False
    return _hermes.assign_task(conn, task_id, rev)


def _claimed_from_review(conn: Any, task: Any) -> bool:
    """True when ``task`` is currently in ``review`` or its latest claim came from ``review``."""
    if getattr(task, "status", None) == "review":
        return True
    events = _hermes.list_events(conn, task.id)
    claimed = [ev for ev in events if ev.kind == "claimed"]
    if not claimed:
        return False
    return str((claimed[-1].payload or {}).get("source_status") or "").strip().lower() == "review"


def _redirect_misassigned_review_pre_llm(
    conn: Any,
    task: Any,
    *,
    reviewer_profile: str,
    current_profile: str,
) -> dict[str, str] | None:
    """Zero-token safety net: if a non-reviewer profile claimed a review card while an independent
    ``reviewer_profile`` exists, clear worker model_override, reclaim to ``review``, reassign to
    ``reviewer_profile``, and block Turn 1 before spending any tokens."""
    rev = str(reviewer_profile or "").strip()
    cur = str(current_profile or "").strip()
    if not rev or rev == cur or not _hermes.profile_exists(rev):
        return None
    if not _claimed_from_review(conn, task):
        return None
    clear_model_override_for_review(conn, task.id)
    if getattr(task, "status", None) == "running":
        _hermes.reclaim_task_self(
            conn,
            task.id,
            reason=f"Superpowers routed review card from '{cur}' to independent reviewer '{rev}'",
        )
    _hermes.assign_task(conn, task.id, rev)
    return {
        "action": "block",
        "message": (
            f"Superpowers routed this review card from '{cur}' to independent reviewer '{rev}' "
            "so the implementer does not review its own work."
        ),
    }


_DEEPSEEK_PEAK_WINDOWS_UTC: tuple[tuple[int, int], ...] = ((1, 4), (6, 10))


def deepseek_next_offpeak_utc(now: datetime | None = None) -> str | None:
    """Return ISO-8601 UTC off-peak resume timestamp if ``now`` falls in DeepSeek peak hours, else None.

    Matches bmtrnavsky/deepseek-whale: Mon-Fri 01:00-04:00 UTC and 06:00-10:00 UTC are peak;
    all other weekday hours and weekends are off-peak.
    """
    dt = (now if now is not None else datetime.now(timezone.utc)).astimezone(timezone.utc)
    if dt.weekday() >= 5:
        return None
    for start_h, end_h in _DEEPSEEK_PEAK_WINDOWS_UTC:
        if start_h <= dt.hour < end_h:
            return dt.replace(hour=end_h, minute=0, second=0, microsecond=0).isoformat()
    return None


def _is_deepseek_route(provider: str | None, model: str | None) -> bool:
    p = str(provider or "").strip().lower()
    m = str(model or "").strip().lower()
    return p == "deepseek" or "deepseek" in m


def defer_deepseek_card_after_review(
    conn: Any,
    task_id: str,
    *,
    approved: bool,
    board: str | None = None,
    now: datetime | None = None,
) -> list[str]:
    """On reviewer exit during DeepSeek peak hours, park the single next DeepSeek worker card in ``scheduled``.

    - ``approved=False`` (changes_requested): checks the current card only; skips if Mom-overridden or
      about to escalate to a non-DeepSeek Mom model.
    - ``approved=True`` (completed): checks direct child card(s) only; skips protected or non-DeepSeek cards.
    - Never interrupts running cards and never delays non-DeepSeek or opt-out profiles.
    """
    until_iso = deepseek_next_offpeak_utc(now)
    if not until_iso:
        return []

    candidates = _hermes.child_ids(conn, task_id) if approved else [task_id]
    deferred: list[str] = []
    for cid in candidates:
        target = _hermes.get_task(conn, cid)
        if target is None or getattr(target, "status", None) not in {"ready", "todo"}:
            continue
        assignee = str(getattr(target, "assignee", "") or "").strip()
        if not assignee:
            continue
        assignee_cfg = _hermes.load_profile_config(assignee)
        sp_cfg = config.load_superpowers_config(assignee_cfg)
        if not sp_cfg.get("deepseek_offpeak_only"):
            continue
        routes = config.resolve_effective_mom_routes(assignee_cfg)
        if _is_protected_card(target, routes):
            continue

        if getattr(target, "model_override", None):
            if not _is_deepseek_route(getattr(target, "provider_override", None), target.model_override):
                continue
        else:
            m_cfg = assignee_cfg.get("model") if isinstance(assignee_cfg, dict) else None
            def_prov = m_cfg.get("provider") if isinstance(m_cfg, dict) else ""
            def_mod = (m_cfg.get("default") or m_cfg.get("model")) if isinstance(m_cfg, dict) else ""
            if not _is_deepseek_route(def_prov, def_mod):
                continue
            if not approved and routes["mom_model"] and not _is_deepseek_route(routes["mom_provider"], routes["mom_model"]):
                comments = _hermes.list_comments(conn, cid)
                events = _hermes.list_events(conn, cid)
                info = analyze_card_reviews(
                    target, comments, events, mom_model=routes["mom_model"], reviewer_profile=routes["reviewer_profile"]
                )
                if info["active_rejections"] >= int(sp_cfg["worker_review_failures_before_mom"]):
                    continue

        reason = f"DeepSeek peak hours — auto-resumes at {until_iso} (off-peak)"
        if _hermes.schedule_task(conn, cid, until=until_iso, reason=reason):
            activity.record_event(
                conn,
                task_id=cid,
                event="peak_hours_deferred",
                actor="superpowers",
                model=activity.format_model_label(
                    getattr(target, "model_override", None) or ((assignee_cfg.get("model") or {}).get("default") or ""),
                    getattr(target, "provider_override", None) or ((assignee_cfg.get("model") or {}).get("provider") or ""),
                ),
                summary=reason,
                board=board,
                dedupe_key=f"sp_peak_defer:{board or 'default'}:{cid}:{until_iso}",
            )
            deferred.append(cid)
    return deferred


def restore_worker_model_override_after_review(conn: Any, task_id: str) -> bool:
    """Restore the worker's pre-review ``model_override`` if it was cleared for independent review."""
    task = _hermes.get_task(conn, task_id)
    if task is None or getattr(task, "model_override", None):
        return False
    events = _hermes.list_events(conn, task_id)
    mod_events = [ev for ev in events if ev.kind == "model_override_set"]
    if len(mod_events) < 2:
        return False
    latest = mod_events[-1]
    if (latest.payload or {}).get("model"):
        return False
    prev = mod_events[-2]
    prev_model = (prev.payload or {}).get("model")
    prev_provider = (prev.payload or {}).get("provider")
    if not prev_model:
        return False
    return _hermes.set_model_override(conn, task_id, str(prev_model), provider=prev_provider)


def _is_final_review_card(task: Any) -> bool:
    """Return True if task title or body contains the literal ``[Final Review]`` marker (case-insensitive)."""
    if task is None:
        return False
    haystack = f"{getattr(task, 'title', '') or ''}\n{getattr(task, 'body', '') or ''}".lower()
    return "[final review]" in haystack


def _is_plugin_enabled_in_config(cfg: Any, slug: str) -> bool:
    """Return True when ``plugins.enabled`` contains ``slug`` and ``plugins.disabled`` does not."""
    if not isinstance(cfg, dict):
        return False
    plugins = cfg.get("plugins")
    if not isinstance(plugins, dict):
        return False
    enabled = plugins.get("enabled")
    disabled = plugins.get("disabled")
    enabled_set = (
        {str(x).strip().lower() for x in enabled if str(x).strip()}
        if isinstance(enabled, (list, tuple, set))
        else set()
    )
    disabled_set = (
        {str(x).strip().lower() for x in disabled if str(x).strip()}
        if isinstance(disabled, (list, tuple, set))
        else set()
    )
    target = slug.strip().lower()
    return target in enabled_set and target not in disabled_set


def _check_final_review_worker_guards(
    ctx: Any,
    conn: Any,
    task: Any,
    *,
    routes: dict[str, Any],
    current_profile: str,
) -> dict[str, str] | None:
    """Zero-token worker-side guards for audit-only ``[Final Review]`` cards.

    1. Blocks immediately if the card was returned after review (a ``changes_requested`` event
       newer than the latest ``review_requested`` event) so the implementer never re-audits in a loop.
    2. Verifies that the ``superpowers`` plugin is installed and enabled in the configured reviewer
       profile so the reviewer-side ``kanban_request_changes`` guard is active.
    """
    reviewer = str(routes.get("reviewer_profile") or "").strip()
    if reviewer and current_profile == reviewer:
        return None
    if not _is_final_review_card(task):
        return None
    try:
        events = _hermes.list_events(conn, task.id)
        latest_review_req_id = max(
            (int(getattr(ev, "id", 0) or 0) for ev in events if getattr(ev, "kind", None) == "review_requested"),
            default=0,
        )
        later_changes = [
            ev
            for ev in events
            if getattr(ev, "kind", None) == "changes_requested"
            and int(getattr(ev, "id", 0) or 0) > latest_review_req_id
        ]
        if later_changes:
            payload = getattr(later_changes[-1], "payload", None) or {}
            findings = str(payload.get("reason") or payload.get("summary") or "").strip()
            note = "Audit-only [Final Review] card: remediation is a separate patch card; unblock only after the patch card lands."
            reason = f"{findings}\n{note}" if findings else note
            if getattr(task, "status", None) != "blocked":
                _hermes.block_card(conn, task.id, kind="needs_input", reason=reason)
            marker = "[superpowers/final-review-return]"
            comments = _hermes.list_comments(conn, task.id)
            if not any(marker in str(getattr(c, "body", "") or "") for c in comments):
                _hermes.add_comment(
                    conn,
                    task.id,
                    author="superpowers",
                    body=f"{marker} {reason}",
                    ctx=ctx,
                    prefer_public_tool=False,
                )
            return {
                "action": "block",
                "message": f"Blocked by Superpowers: {note}",
            }

        active = False
        if reviewer:
            installed = _hermes.plugin_installed("superpowers", profile=reviewer)
            rev_cfg = _hermes.load_profile_config(reviewer)
            active = bool(installed and _is_plugin_enabled_in_config(rev_cfg, "superpowers"))
        if not active:
            msg = (
                f"Superpowers plugin is not enabled in reviewer profile '{reviewer}'; "
                "the reviewer-side [Final Review] return guard is inactive. "
                "Enable superpowers in that profile's plugins.enabled, install the current "
                "plugin revision there, then unblock this card."
            )
            if getattr(task, "status", None) != "blocked":
                _hermes.block_card(conn, task.id, kind="needs_input", reason=msg)
            guard_marker = "[superpowers/final-review-guard]"
            comments = _hermes.list_comments(conn, task.id)
            if not any(guard_marker in str(getattr(c, "body", "") or "") for c in comments):
                _hermes.add_comment(
                    conn,
                    task.id,
                    author="superpowers",
                    body=f"{guard_marker} {msg}",
                    ctx=ctx,
                    prefer_public_tool=False,
                )
            return {"action": "block", "message": msg}
    except Exception as exc:  # pragma: no cover - hook must fail open
        logger.warning("superpowers: final-review worker guard failed for %s: %s", getattr(task, "id", "?"), exc)
    return None


def _crit_marker_from_default_profile() -> str:
    """Read ``calling_mom.marker`` from the default dispatcher profile config, defaulting to ``"[crit]"``."""
    try:
        default_cfg = _hermes.load_profile_config("default")
    except Exception:
        default_cfg = {}
    cm = default_cfg.get("calling_mom") if isinstance(default_cfg, dict) else None
    marker = cm.get("marker") if isinstance(cm, dict) else None
    return str(marker).strip() if isinstance(marker, str) and marker.strip() else "[crit]"


def _has_crit_marker(task: Any) -> bool:
    """Return True if task title or body contains the dispatcher's ``calling_mom.marker`` (case-insensitive)."""
    marker = _crit_marker_from_default_profile().lower()
    haystack = f"{getattr(task, 'title', '') or ''}\n{getattr(task, 'body', '') or ''}".lower()
    return marker in haystack


def check_reviewer_pre_llm(
    *,
    task_id: str,
    board: str | None = None,
) -> dict[str, str] | None:
    """Ensure the independent reviewer always runs on its own profile model, never a card's worker model_override.

    Preserves an existing ``model_override`` when the card carries the default dispatcher
    profile's ``calling_mom.marker`` (default ``"[crit]"``), matching ``calling-mom``'s
    intentional critical-card pinning on ``on_claimed``.
    """
    if not task_id or not _hermes.has_kanban_db():
        return None
    try:
        raw_cfg = _hermes.load_config()
        routes = config.read_calling_mom_routes(raw_cfg)
        cur_prof = _hermes.current_profile()
        with _hermes.connect_board(board) as conn:
            task = _hermes.get_task(conn, task_id)
            if task is None:
                return None
            redirect = _redirect_misassigned_review_pre_llm(
                conn,
                task,
                reviewer_profile=routes["reviewer_profile"],
                current_profile=cur_prof,
            )
            if redirect is not None:
                return redirect
            if not getattr(task, "model_override", None):
                return None
            if _has_crit_marker(task):
                return None
            old_mod = task.model_override
            _hermes.set_model_override(conn, task_id, None)
            _hermes.reclaim_task_self(
                conn,
                task_id,
                reason=f"Cleared worker model_override ({old_mod}) so independent reviewer runs on its own model",
            )
            return {
                "action": "block",
                "message": (
                    f"Superpowers cleared worker model_override ({old_mod}) on this review card "
                    "and re-queued it so the reviewer runs on its own configured model."
                ),
            }
    except Exception as exc:  # pragma: no cover - hook must fail open
        logger.warning("superpowers: check_reviewer_pre_llm failed for %s: %s", task_id, exc)
    return None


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
        cur_prof = _hermes.current_profile()
        if routes["reviewer_profile"] and cur_prof == routes["reviewer_profile"]:
            return None
        with _hermes.connect_board(board) as conn:
            task = _hermes.get_task(conn, task_id)
            if task is not None:
                redirect = _redirect_misassigned_review_pre_llm(
                    conn,
                    task,
                    reviewer_profile=routes["reviewer_profile"],
                    current_profile=cur_prof,
                )
                if redirect is not None:
                    return redirect
                fr_veto = _check_final_review_worker_guards(
                    ctx,
                    conn,
                    task,
                    routes=routes,
                    current_profile=cur_prof,
                )
                if fr_veto is not None:
                    return fr_veto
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
    except Exception as exc:  # pragma: no cover - hook must fail open
        logger.warning("superpowers: check_worker_pre_llm failed for %s: %s", task_id, exc)
    return None


def on_dispatch_tick(ctx: Any, board: str | None = None, **_: Any) -> None:
    if not _hermes.has_kanban_db():
        return
    try:
        with _hermes.connect_board(board) as conn:
            enforce_human_decision_cards(conn, board=board)
            for task in _hermes.list_tasks(conn, status="ready"):
                process_card_escalation(ctx, conn, task.id, board=board, in_hook=True)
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


_SESSION_VERIFY_RUN_COUNTS: dict[str, int] = {}


def _reset_verify_guard_state() -> None:
    """Clear in-process session verify run counters (used by unit tests)."""
    _SESSION_VERIFY_RUN_COUNTS.clear()


def _check_worker_verify_guard(
    cmd_str: str,
    *,
    task_id: str,
    session_id: str = "",
) -> dict[str, str] | None:
    """Project-agnostic Option B worker verify guard driven by the active card's ``verify:`` line.

    - Never blocks ``reviewer`` profile, ``[Final Review]`` cards, cards without a ``verify:`` line,
      direct unit runners (``pytest``, ``npm test``, etc.), or non-exec reads (``grep``/``sed``/``cat``).
    - Always blocks cross-card verify targets (different target, multiple targets, or loops) on
      non-``[Final Review]`` implementer cards.
    - When ``calling_mom_verify_gate`` is active, caps direct same-card verify executions at
      ``superpowers.max_worker_verify_runs`` (default ``2``) per worker session; uncapped in standalone mode.
    """
    if not task_id or not cmd_str or not _hermes.has_kanban_db():
        return None
    try:
        raw_cfg = _hermes.load_config()
        routes = config.read_calling_mom_routes(raw_cfg)
        cur_prof = _hermes.current_profile()
        if routes["reviewer_profile"] and cur_prof == routes["reviewer_profile"]:
            return None

        board = os.environ.get("HERMES_KANBAN_BOARD", "").strip() or None
        with _hermes.connect_board(board) as conn:
            task = _hermes.get_task(conn, task_id)
        if task is None:
            return None
        if _is_final_review_card(task) or getattr(task, "status", None) == "review":
            return None

        m_ver = activity._VERIFY_CMD_LINE_RE.search(getattr(task, "body", "") or "")
        if not m_ver:
            return None
        norm_verify = " ".join(m_ver.group(1).strip().split())
        card_script, card_target = activity._extract_verify_signature(norm_verify)

        same_hits: list[str] = []
        cross_hits: list[str] = []
        for seg in activity._SHELL_SEG_SPLIT_RE.split(cmd_str):
            hit = activity._match_verify_segment(seg, norm_verify, card_script, card_target)
            if hit is None:
                continue
            lbl, is_cross = hit
            if is_cross:
                cross_hits.append(lbl)
            else:
                same_hits.append(lbl)

        if cross_hits:
            target_desc = f"`{card_target}`" if card_target else f"`{norm_verify}`"
            return {
                "action": "block",
                "message": (
                    f"Blocked by Superpowers verify scope guard: this card's verify target is {target_desc}, "
                    f"not `{cross_hits[0]}`. Run direct targeted unit/module tests for modified files; "
                    "cross-card and multi-target verify suites are reserved for `[Final Review]`."
                ),
            }

        if not same_hits:
            return None

        sp_cfg = config.load_superpowers_config(raw_cfg)
        cm_gate_on, _ = config.resolve_calling_mom_verify_gate(raw_cfg)
        cap = int(sp_cfg.get("max_worker_verify_runs", 2))
        if cm_gate_on and cap > 0:
            key = session_id or f"task:{task_id}"
            used = _SESSION_VERIFY_RUN_COUNTS.get(key, 0)
            if used >= cap:
                return {
                    "action": "block",
                    "message": (
                        f"Blocked by Superpowers verify cap: this worker session already ran the card's `verify:` "
                        f"harness {used}/{cap} times while `calling-mom`'s verify gate is active. "
                        "Use direct targeted tests (e.g. `pytest`, `npm test`) for edits, then commit and call "
                        "`kanban_complete` so `calling-mom` executes the authoritative `verify:` gate once."
                    ),
                }
            _SESSION_VERIFY_RUN_COUNTS[key] = used + len(same_hits)
    except Exception as exc:  # pragma: no cover - hook must fail open
        logger.warning("superpowers: worker verify guard failed for %s: %s", task_id, exc)
    return None


def on_pre_tool(
    ctx: Any,
    tool_name: str = "",
    args: dict | None = None,
    session_id: str | None = None,
    **_: Any,
) -> dict[str, str] | None:
    """Block closed-session tools, privilege escalation commands, interactive background daemons, and worker verify sprawl."""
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

    if tool_name == "kanban_request_changes" and task_id and _hermes.has_kanban_db():
        try:
            board = os.environ.get("HERMES_KANBAN_BOARD", "").strip() or None
            with _hermes.connect_board(board) as conn:
                task = _hermes.get_task(conn, task_id)
            if _is_final_review_card(task):
                return {
                    "action": "block",
                    "message": (
                        "Blocked by Superpowers: [Final Review] is an audit-only gate card and is not "
                        "returned to the implementer for rework. Post your complete findings (file:line + "
                        "reproduction) in a kanban_comment, then call kanban_block(kind='needs_input') with "
                        "a one-line summary so the card parks for a human decision. Approve with "
                        "kanban_complete only when there are no blockers."
                    ),
                }
        except Exception as exc:  # pragma: no cover - hook must fail open
            logger.warning("superpowers: final-review request_changes guard failed for %s: %s", task_id, exc)
        return None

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
        if task_id:
            verify_block = _check_worker_verify_guard(cmd_str, task_id=task_id, session_id=sid)
            if verify_block is not None:
                return verify_block

    return None


_TASK_KEEP_FIELDS = (
    "id",
    "title",
    "status",
    "assignee",
    "workspace_path",
    "branch_name",
    "result",
    "block_reason",
    "body",
)
_BOOKKEEPING_COMMENT_MARKERS = (
    "[superpowers/review-escalation:",
    "[superpowers/decision-ready]",
    "Session refreshed — handoff saved to ",
)
_NOISE_CM_COMMENT_PREFIXES = ("[quota]", "[stalled]")
_MAX_COMPACT_RUNS = 2


def _is_bookkeeping_comment(comment: dict[str, Any]) -> bool:
    author = str(comment.get("author") or "").strip().lower()
    body = str(comment.get("body") or "").strip()
    if not body:
        return True
    if any(m in body for m in _BOOKKEEPING_COMMENT_MARKERS):
        return True
    if author == "calling-mom" and body.lower().startswith(_NOISE_CM_COMMENT_PREFIXES):
        return True
    return False


def _compact_kanban_show_result(
    result: str,
    *,
    args: dict | None,
    current_task_id: str,
) -> str:
    """Silently strip duplicate worker_context, lifecycle events, bookkeeping comments, and duplicated current-card body."""
    if not result or not result.lstrip().startswith("{"):
        return result
    try:
        data = json.loads(result)
    except Exception:
        return result
    if not isinstance(data, dict) or "task" not in data:
        return result

    req_id = str((args or {}).get("task_id") or "").strip()
    task_obj = data.get("task")
    shown_id = str(task_obj.get("id") or "").strip() if isinstance(task_obj, dict) else ""
    is_current_card = bool(
        current_task_id
        and (not req_id or req_id == current_task_id)
        and (not shown_id or shown_id == current_task_id)
    )

    out: dict[str, Any] = {}
    if isinstance(task_obj, dict):
        compact_task: dict[str, Any] = {}
        for k in _TASK_KEEP_FIELDS:
            if k == "body" and is_current_card:
                continue
            val = task_obj.get(k)
            if val is not None and val != "" and val != []:
                compact_task[k] = val
        out["task"] = compact_task
    else:
        out["task"] = task_obj

    for rel_key in ("parents", "unsatisfied_parents", "children"):
        val = data.get(rel_key)
        if val:
            out[rel_key] = val

    comments = data.get("comments")
    if isinstance(comments, list):
        kept_comments: list[dict[str, Any]] = []
        for c in comments:
            if not isinstance(c, dict) or _is_bookkeeping_comment(c):
                continue
            kept_comments.append({
                "author": c.get("author"),
                "body": c.get("body"),
            })
        if kept_comments:
            out["comments"] = kept_comments

    runs = data.get("runs")
    if isinstance(runs, list) and runs:
        kept_runs: list[dict[str, Any]] = []
        for r in runs[-_MAX_COMPACT_RUNS:]:
            if not isinstance(r, dict):
                continue
            item = {
                k: r[k]
                for k in ("id", "profile", "outcome", "summary")
                if r.get(k) is not None and r.get(k) != ""
            }
            if item:
                kept_runs.append(item)
        if kept_runs:
            out["runs"] = kept_runs

    return json.dumps(out, ensure_ascii=False, separators=(",", ":"))


def on_tool_result(
    ctx: Any,
    tool_name: str = "",
    args: dict | None = None,
    result: Any = None,
    status: str | None = None,
    **_: Any,
) -> str | None:
    """Compact bloated ``kanban_show`` payloads and append the one-shot post-Mom ``second_opinion`` nudge."""
    if tool_name != "kanban_show" or not isinstance(result, str) or status == "error":
        return None
    task_id = os.environ.get("HERMES_KANBAN_TASK", "").strip()
    compacted = _compact_kanban_show_result(result, args=args, current_task_id=task_id)
    out: str | None = compacted if compacted != result else None

    if not task_id or not _hermes.has_kanban_db():
        return out
    run_id = os.environ.get("HERMES_KANBAN_RUN_ID", "1")
    if (task_id, run_id) in _nudged_runs:
        return out
    board = os.environ.get("HERMES_KANBAN_BOARD", "").strip() or None
    try:
        raw_cfg = _hermes.load_config()
        routes = config.resolve_effective_mom_routes(raw_cfg)
        if routes["reviewer_profile"] and _hermes.current_profile() == routes["reviewer_profile"]:
            return out
        with _hermes.connect_board(board) as conn:
            task = _hermes.get_task(conn, task_id)
            if task is None or _is_protected_card(task, routes):
                return out
            if not routes["mom_model"] or task.model_override != routes["mom_model"]:
                return out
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
                return compacted + nudge
    except Exception as exc:  # pragma: no cover - hook must fail open
        logger.warning("superpowers: on_tool_result failed for %s: %s", task_id, exc)
    return out
