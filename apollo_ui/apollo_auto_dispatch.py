"""Owner-composer-only automatic work grants, separate from model proposals.

Explicit local new projects and explicitly public research can start without a
second click. Ambiguous, multi-action, protected and externally sensitive scopes
remain in the existing review/clarification path. Never auto-select old projects.
"""
import re

from dataclasses import replace
from apollo_action_router import (Proposal, conversation_only_reason, validate_proposal, latest_receipt)
from apollo_conversation_reasoning import PLAN_ONLY, NETWORK_LOCAL, followup_topic

PREFIX = re.compile(r"^(?:(?:hey\s+)?apollo\s*[,!:]?\s+)?(?:(?:please|can you|could you|would you|i want you to)\s+)?", re.I)
BUILD = re.compile(r"^(?P<verb>build|create|make|develop|implement|design|plan)\s+(?:me\s+)?(?:a|an|new|a new|an original)\s+(?P<scope>.+)$", re.I)
ARTIFACT = re.compile(r"\b(?:app(?:lication)?|program|software|website|dashboard|simulator|simulation|tool|game|script|booking system)\b", re.I)
PUBLIC = re.compile(r"^(?P<verb>research|investigate|study|keep researching|keep studying|keep learning)\s+(?:using\s+)?public\s+(?:sources|information|research)\s+(?:on|about|for)\s+(?P<topic>.+)$", re.I)
# Refuse auto execution when scope mentions Apollo itself or high-impact operations.
PROTECTED = re.compile(
    r"\b(?:apollo|yourself|your own|your (?:code|software|memory|settings|system|tools|permissions|model|behaviour|behavior|architecture|intelligence|responses|reasoning|personality|capabilities)|"
    r"self[- ]?(?:upgrade|improvement|modify)|core files?|production|deploy|publish|release|"
    r"install|uninstall|purchase|buy|pay|payment|transfer|send|email|message|delete|remove|overwrite|"
    r"passwords?|credentials?|api[- ]?keys?|tokens?|medical|diagnos\w*|prescri\w*|insulin|patient|"
    r"control (?:a |the )?(?:robot|motor|device)|physical control|hardware control|"
    r"disable (?:safety|security|approval)|bypass|admin|root access|git|github|shell|terminal)\b", re.I)
RISKY_RESEARCH = re.compile(r"\b(?:my|mine|our|ours|partner|family|address|phone|personal|private|confidential|account|"
                            r"bank|health|medical|record|patient|password|secret|credential|token)\b|[@:/\\£$€]|\d{5,}", re.I)
VETO = re.compile(r"\b(?:what if|hypothetical|for example|pretend|quote|discuss|not yet|before (?:starting|building)|"
                  r"do not|don't|never|without permission|wait|only (?:explain|talk|discuss)|"
                  r"existing|previous|current (?:app|project)|another thing|and then|then (?:run|start|build|create))\b", re.I)


def automatic_proposal(question, history=()):
    """Derive scope from the exact current OWNER input, never model output."""
    raw = str(question or "").strip()
    # Only a direct build imperative may inherit a bounded, adjacent OWNER
    # scope. Never infer from assistant prose or restart an existing receipt.
    if re.fullmatch(r"(?:build it|start coding|implement it|implement the plan)[.!]?", raw, re.I):
        if latest_receipt(history):
            return None
        topic, constraints = followup_topic(raw, history)
        if not topic or constraints or PLAN_ONLY.search(topic):
            return None
        prior = automatic_proposal(topic)
        if prior is None or prior.route not in ("foundry_plan", "foundry_build"):
            return None
        return replace(prior, route="foundry_build", understanding=
                       "Explicit build continuation of the nearest owner-stated goal; no existing project selected.")
    if (not 8 <= len(raw) <= 1000 or "\n" in raw or any(c in raw for c in ('`', '"', '“', '”', '\x00'))
            or conversation_only_reason(raw) or PROTECTED.search(raw) or VETO.search(raw)):
        return None
    # Avoid interpreting punctuation-delimited additional commands or pasted text.
    if raw.count("?") > 1 or "?" in raw[:-1] or ";" in raw:
        return None
    q = PREFIX.sub("", raw, count=1).rstrip(".!?").strip()
    q = re.sub(r"^i (?:want|need|would like)\s+(?=a[n]?\s)", "build ", q, flags=re.I)
    m = BUILD.fullmatch(q)
    if m and ARTIFACT.search(m["scope"]):
        route = "foundry_plan" if (m["verb"].lower() in ("plan", "design") or PLAN_ONLY.search(q)
                                    or re.match(r"(?:plan|roadmap)\b", m["scope"], re.I)) else "foundry_build"
        # A verb embedded in a report or question is not a fresh build.
        if re.search(r"\b(?:how to|whether|example of|tutorial for|instructions for|description of|report about)\b", m["scope"], re.I):
            return None
        return validate_proposal(Proposal(route, raw, m["scope"][:100],
                 "Explicit owner request; new local project, no external execution or release.", "Owner direct command"))
    m = PUBLIC.fullmatch(q)
    # Familiar, general scientific topics can be inferred as public without
    # transmitting arbitrary conversation text. Other topics require "public sources".
    if m is None:
        generic = re.fullmatch(r"(?:research|investigate|study) (?:the )?(casimir effect|fusion reactors?|nuclear fusion|solar energy|robotics|computer vision|quantum entanglement|machine learning|local ai|robot arm kinematics)", q, re.I)
        if generic:
            topic = generic[1]
            return validate_proposal(Proposal("research_report", topic, topic[:100],
                        "Explicit general scientific research request; public sources only.", "Owner direct command"))
    if m and not NETWORK_LOCAL.search(q):
        topic = m["topic"].strip()
        ongoing = m["verb"].lower().startswith("keep ")
        if ongoing:
            # Only a clearly stated indefinite mission authorises continuing work.
            suffix = re.search(r"\s+until i (?:say )?stop$", topic, re.I)
            if not suffix:
                return None
            topic = topic[:suffix.start()].strip()
        if not 5 <= len(topic) <= 180 or RISKY_RESEARCH.search(topic):
            return None
        route = ("learning" if ongoing else "deep_research_report" if
                 re.search(r"\b(?:deep|in depth|in-depth|comprehensive|compare)\b",topic,re.I)
                 else "research_report")
        return validate_proposal(Proposal(route, topic, topic[:100], "Owner explicitly requested public-source research.", "Owner direct command"))
    return None
