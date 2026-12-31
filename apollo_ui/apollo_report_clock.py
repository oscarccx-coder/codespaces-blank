"""Application-owned clock and evidence-only chat reports.

No inference provider or network request is needed. The OS clock is the
authority, not the model, training cutoff, conversation history or owner text.
"""
from datetime import datetime, timezone
import re


def local_now():
    return datetime.now(timezone.utc).astimezone()


def local_stamp():
    return local_now().isoformat(timespec="seconds")


def display_stamp(value):
    """Render a stored offset-aware instant; do not invent missing history."""
    try:
        date = datetime.fromisoformat(str(value))
        if date.tzinfo is None:
            return "Timestamp unavailable"
        return date.strftime("%d/%m/%Y %H:%M:%S UTC%z")
    except (ValueError, TypeError, OverflowError):
        return "Timestamp unavailable"


def message_stamp(message):
    meta = message.get("metadata") or {}
    return display_stamp(meta.get("logged_at") or message.get("created_at"))


def clock_context():
    stamp = local_stamp()
    return (
        "\nLIVE APPLICATION CLOCK (host operating system, at request start): "
        + display_stamp(stamp) + " (" + stamp + "). "
        "Use this clock for current date/time questions, not historical dates, training data or earlier replies. "
        "The application records actual message timestamps itself. Do not invent a current report timestamp. "
        "Historical dates in questions are not clock corrections. If the OS clock is wrong, advise checking its clock and time zone. "
        "Reports must distinguish proposed, queued, running, completed, failed, and unverified work. "
        "A plan, assistant response, or knowledge retrieval is not evidence of execution or fine-tuning/model-weight training. "
        "Cite actual local run IDs, saved receipts, or tool results for work claims; if none are available, say so."
    )


def _normalise(question):
    raw = str(question or "").strip()
    if not raw or len(raw) > 350 or "\n" in raw or any(c in raw for c in ('"', '“', '”', '`')):
        return ""
    q = re.sub(r"^(?:(?:hey\s+)?apollo[,!:]?\s+)?(?:(?:please|can you|could you|would you)\s+)?", "", raw, flags=re.I)
    return " ".join(q.lower().rstrip("?.!").split())


def clock_intent(question):
    q = _normalise(question)
    if not q:
        return None
    if re.fullmatch(r"(?:date and time|timestamp|time[- ]stamp|add (?:the )?(?:date and time|timestamps?)(?: (?:to|on))?) (?:each|every|all) (?:progress )?reports?(?: like a log)?", q):
        return "logging"
    if re.fullmatch(r"(?:what(?:'s| is) (?:the )?(?:current |local )?(?:date|time|date and time|time and date)(?: (?:now|today))?|(?:what day|what date) is it(?: today)?|what (?:time|date and time|time and date) is it(?: now)?|(?:show|tell) (?:me )?(?:the )?(?:current |local )?(?:date|time|date and time)|(?:current |local )?(?:date and time|time and date)|(?:what(?:'s| is) )?today's date)", q):
        return "clock"
    if re.fullmatch(r"(?:where (?:are you getting|did you get) (?:t+h?e |your )?(?:date and time|time and date|date|time|timestamp) from(?: .*)?|(?:no[, ]+)?(?:the )?(?:date|time|date and time) is \d{1,4}[-/ .]\d{1,2}[-/ .]\d{1,4}(?:\s+\d{1,2}:\d{2}(?::\d{2})?)?|(?:your|the|that) (?:date|time|timestamp|date and time) (?:is )?(?:incorrect|wrong))", q):
        return "source"
    return None


def progress_intent(question):
    """Narrow, owner-authored status requests; not work-start instructions."""
    q = _normalise(question)
    if not q:
        return False
    # Explicit work IDs and control commands stay with the existing router.
    return bool(re.fullmatch(
        r"(?:(?:show|give|send) (?:me )?(?:a |the |your )?)?"
        r"(?:(?:current |latest )?(?:(?:apollo(?:'s)? |your )?(?:upgrade|self[- ]upgrade|self[- ]improvement|fine[- ]?tuning|cognitive training|training) (?:progress|status|report|log)(?: (?:log|report))?|(?:progress|status|report|log) (?:on|of|for) (?:your |apollo(?:'s)? |the )?(?:upgrade|self[- ]upgrade|self[- ]improvement|fine[- ]?tuning|cognitive training|training)|(?:upgrade )?progress (?:report|log)|status report)|"
        r"how far have you (?:gotten|got)|how(?:'s| is) (?:the |your )?(?:upgrade|self[- ]improvement|fine[- ]?tuning|training) going|what (?:are you doing|have you done) to improve yourself|are you (?:currently )?(?:training|fine[- ]?tuning)(?: yourself| your model)?)", q))


def live_clock_reply(intent, stamp=None):
    stamp = stamp or local_stamp()
    if intent == "logging":
        return ("**Report logging enabled by default**\n\n"
                "The application timestamps chat messages, including progress reports, "
                "using the computer's clock. Saved timestamps are preserved; "
                "they are not guessed by the language model.\n\n"
                "**Current computer date/time:** " + display_stamp(stamp))
    return ("**Current computer date/time:** " + display_stamp(stamp) +
            "\n\nSource: this computer's operating-system clock and local time zone. "
            "I do not use a model's training date or an earlier message as the current time. "
            "If this differs from your actual time, check the computer's date, time and time-zone settings.")


def timestamp_report(body, stamp=None):
    return "**Report generated:** " + display_stamp(stamp or local_stamp()) + "\n\n" + str(body)


def cognitive_status(record):
    """Summarise the cognitive module's actual assessment/practice record."""
    if not isinstance(record, dict) or not record.get("enabled") or record.get("instance") is None:
        return None
    try:
        result = record["instance"].status()
        if not isinstance(result, dict) or not result.get("state"):
            return "Cognitive Skills: current status unavailable."
        lines = ["Cognitive Skills: " + str(result["state"])]
        for name, label in (("run_id", "Run"), ("mode", "Mode"), ("model", "Model"),
                            ("phase", "Phase"), ("created_at", "Started"),
                            ("completed_stages", "Completed stages"), ("total_stages", "Total stages")):
            if result.get(name) is not None:
                lines.append(label + ": " + str(result[name])[:160])
        lines.append("Cognitive assessment/practice is not model-weight fine-tuning.")
        return "\n".join(lines)
    except (ValueError, RuntimeError, KeyError, PermissionError, OSError):
        return "Cognitive Skills: current status unavailable."


def progress_report(summary=None, *, unavailable=False, temporary=False, cognitive=None):
    lines = ["**Verified progress log**"]
    if temporary:
        lines.append("Temporary chat: saved work records are not accessible here.")
    elif unavailable:
        lines.append("The linked work record could not be read. Its current status is unverified.")
    elif summary:
        lines.extend(["**Linked local work receipt (live read):**", str(summary)])
    else:
        lines.append("No verified work receipt is linked to this conversation.")
    if cognitive and not temporary:
        lines.extend(["**Latest cognitive record (live read):**", cognitive])
    lines.append("This report covers linked local records and any displayed cognitive record only. It does not establish system-wide activity "
                 "or model-weight training. I will not claim research, code changes, tests or fine-tuning "
                 "without an actual record of that work.")
    return timestamp_report("\n\n".join(lines))


def latest_work_receipt(messages):
    """Read trusted same-chat metadata only (not text or external replies)."""
    from apollo_action_router import latest_receipt
    from apollo_self_upgrade_chat import prior_receipt
    for message in reversed(messages):
        receipt = latest_receipt([message])
        if receipt:
            return ("action", receipt)
        receipt = prior_receipt([message])
        if receipt:
            return ("upgrade", receipt)
    return (None, None)
