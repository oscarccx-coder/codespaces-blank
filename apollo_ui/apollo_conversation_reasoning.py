"""Bounded, same-chat owner evidence. Deductions are advisory, never permissions."""
import re
import json

FOLLOW = re.compile(r"^(?:yes[, ]+)?(?:go ahead|do it|start(?: coding| work)?|build it|implement (?:it|the plan)|work on (?:it|the code)|add (?:these|those|that|it)|carry on|go for it)(?:[.!?])?$", re.I)
CONSTRAINT = re.compile(r"\b(?:must|only|never|do not|don't|without|needs? to|no (?:web|internet|release|install|code|network)|keep|not yet)\b", re.I)
CORRECTION = re.compile(r"\b(?:actually|instead|i meant|correction|rather than|change (?:it|that|the plan))\b", re.I)
GOAL = re.compile(r"\b(?:want|need|plan|build|make|create|design|improve|upgrade|research|develop|implement|fix|add|work on|investigate|learn)\b", re.I)
EXPLICIT_BUILD = re.compile(r"\b(?:coding|build|implement|work on the code)\b", re.I)
NETWORK_LOCAL = re.compile(r"\b(?:offline(?: only)?|no (?:web|internet|network)|without (?:web|internet|network)|local only)\b", re.I)
NETWORK_ONLINE = re.compile(r"\b(?:online only|must (?:use|access) (?:the )?(?:web|internet)|requires? (?:the )?(?:internet|web))\b", re.I)
PLAN_ONLY = re.compile(r"\b(?:plan only|just plan|only plan|do not (?:code|implement|build|change)|don't (?:code|implement|build|change)|no (?:coding|code changes)|not yet)\b", re.I)

def owner_turns(messages, public_only=False):
    result = []
    for m in messages:
        meta = m.get("metadata") or {}
        if (m.get("role") != "user" or m.get("status") != "complete"
                or meta.get("external_untrusted") or (public_only and meta.get("backend") != "gateway")):
            continue
        content = str(m.get("content") or "").strip()
        # Pasted instructions and quoted requests are not structured premises.
        if not content or any(x in content for x in ('```', '"""', '“', '”')) or content.startswith(('"', '>', "'")):
            continue
        result.append((m.get("id"), content[:1000]))
    return result[-18:]

def followup_topic(question, messages, public_only=False):
    """Return nearest substantive owner topic plus intervening constraints."""
    if not FOLLOW.fullmatch(str(question).strip()):
        return None, []
    constraints = []
    for ident, content in reversed(owner_turns(messages, public_only)):
        if FOLLOW.fullmatch(content) or re.fullmatch(r"(?:hi|okay|ok|thanks|yes|no)[.!?]?", content, re.I):
            continue
        if CORRECTION.search(content) and not GOAL.search(content):
            constraints.insert(0,content)
            continue
        if CONSTRAINT.search(content) and (not GOAL.search(content) or re.match(r"^(?:also|but|and|only|no|keep|it (?:must|needs)|don't|do not|never|without)\b",content,re.I)):
            constraints.insert(0, content)
            continue
        if GOAL.search(content) and not re.match(r"^(?:what is|what are|why|how does|explain|tell me about)\b", content,re.I):
            return content, constraints[-5:]
        # Never cross an unrelated substantive owner turn.
        break
    return None, constraints[-5:]

def deduce(question, messages=(), public_only=False):
    turns = owner_turns(messages, public_only)
    topic, constraints = followup_topic(question, messages, public_only)
    entries = []
    # Recent owner wording is evidence, not independently verified fact.
    for ident, content in turns[-8:]:
        label = ("Correction" if CORRECTION.search(content) else
                 "Constraint" if CONSTRAINT.search(content) else
                 "Stated goal" if GOAL.search(content) else
                 "Open question" if content.endswith("?") else "Owner context")
        if label == "Owner context":
            continue
        entries.append({"kind":label, "message_id":ident, "quote":content[:320]})
    if topic:
        entries.append({"kind":"Inference", "message_id":None, "quote":"Likely continuation of: "+topic[:260]})
    elif FOLLOW.fullmatch(str(question).strip()):
        entries.append({"kind":"Uncertainty", "message_id":None, "quote":"No unambiguous preceding owner goal; ask which task."})
    scope = " ".join([topic or "", *constraints, str(question)])
    if PLAN_ONLY.search(scope):
        entries.append({"kind":"Inference", "message_id":None, "quote":"Planning-only restriction: do not infer permission to code or deploy."})
    # A small explicit rule set, not a general theorem prover. Contradictions
    # require clarification unless the later owner statement is a correction.
    network = None
    for wording in [topic or "", *constraints, str(question)]:
        local, online = bool(NETWORK_LOCAL.search(wording)), bool(NETWORK_ONLINE.search(wording))
        if local and online:
            network = "conflict"
        elif local or online:
            new = "local" if local else "online"
            network = new if network is None or network == new or CORRECTION.search(wording) else "conflict"
    if network == "local":
        entries.append({"kind":"Inference", "message_id":None, "quote":"Proposed work must not require public network access unless owner explicitly changes the constraint."})
    elif network == "conflict":
        entries.append({"kind":"Uncertainty", "message_id":None, "quote":"Conflicting connectivity requirements: clarify offline versus online before starting work."})
    elif network == "online":
        entries.append({"kind":"Inference", "message_id":None, "quote":"The owner specified online connectivity; actual network use still needs appropriate approval."})
    return entries[-9:]

def packet(question, messages, budget=1800, public_only=False):
    result = []
    for entry in reversed(deduce(question, messages, public_only)):
        line = json.dumps(entry, ensure_ascii=False)
        if len(line)+1 > budget:
            continue
        result.insert(0,line)
        budget -= len(line)+1
    return "\n".join(result)

def review_lines(question, messages):
    return tuple(f"{e['kind']}" + (f" [message {e['message_id']}]" if e['message_id'] is not None else "") + ": " + e["quote"]
                 for e in deduce(question,messages))
