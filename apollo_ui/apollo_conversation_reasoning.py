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

# These are read-only requests about the conversation, not an instruction to
# modify software or replay an old project task.
_OWNER_ONLY_REVIEW = re.compile(
    r"\b(?:my (?:previous|earlier|past|original) (?:messages|statements|requests)(?:\s+only)?|"
    r"my own (?:messages|words)|only (?:what|the information) i (?:said|provided|told you)|"
    r"(?:ignore|ignoring|exclude|excluding) your (?:own )?(?:previous|earlier|past) (?:answers|responses|messages))\b",
    re.I,
)
_REVIEW_VERB = re.compile(r"\b(?:review|recall|list|summari[sz]e|extract|identify|remember|what did|what have|what do)\b", re.I)
_CONVERSATION_REVIEW = re.compile(
    r"\b(?:review (?:everything we(?:'ve| have) discussed|our conversation|(?:my|your|the) (?:previous|earlier) (?:messages|responses?|answers?))|"
    r"(?:check|verify|recheck) your (?:previous |earlier )?(?:calculations|answer|response)|"
    r"what (?:have|did) (?:i|we) (?:already )?(?:said|discussed|agreed|told you)|"
    r"(?:list|recall) (?:the )?(?:equipment|components|parts|information|facts) i (?:already )?(?:own|have|provided))\b",
    re.I,
)

def owner_history_review(question):
    text = str(question or "")
    return bool(_OWNER_ONLY_REVIEW.search(text) and _REVIEW_VERB.search(text))


def conversation_review(question):
    """Return true for recall and answer-audit requests, not code review tasks."""
    text = str(question or "").strip()
    return (owner_history_review(text) or bool(_CONVERSATION_REVIEW.search(text)) or
            bool(re.match(r"^(?:please\s+)?(?:make (?:some |a few )?(?:recommendations|suggestions)|improve my understanding)\b", text, re.I)))


def working_memory_packet(question, messages, budget=2300):
    """Verbatim, bounded same-chat owner evidence; never promote guesses to facts.

    The stored conversation is the source of truth; this is a transient
    working-memory view. Labels identify wording, not verified external facts.
    """
    if budget <= 0:
        return ""
    rows = []
    for ident, content in owner_turns(messages, limit=60):
        # Keep each statement with its original speaker/source. Prior assistant
        # prose is never used as evidence of inventory, budgets or constraints.
        for sentence in re.split(r"(?<=[.!?])\s+|\n+", content):
            wording = sentence.strip()
            if len(wording) < 8:
                continue
            labels = []
            if re.search(r"\b(?:budget|maximum|afford|spend|cost limit)\b|[£$€]\s*\d", wording, re.I):
                labels.append("budget")
            if re.search(r"\b(?:i (?:have|own|already|possess)|we (?:have|own|already)|(?:using|salvaged|available)\b)", wording, re.I):
                labels.append("resources")
            if CONSTRAINT.search(wording):
                labels.append("constraint")
            if GOAL.search(wording) or re.search(r"\b(?:objective|target|eventually|i am considering)\b", wording, re.I):
                labels.append("goal")
            if CORRECTION.search(wording):
                labels.append("correction")
            rows.append({"message_id":ident, "kind":",".join(labels) or "owner wording",
                         "quote":wording[:550]})
    chosen = []
    # Keep important owner statements ahead of model prose or generic chat
    # requests. Prefer recent wording when evidence is too large to include.
    ranked = sorted(range(len(rows)), key=lambda i: (
        rows[i]["kind"] != "owner wording", i), reverse=True)
    first = []
    # Reserve a chance for each key evidence category so a long run of
    # goal-related chatter does not crowd out the latest budget/resources.
    for kind in ("constraint", "budget", "resources", "correction", "goal"):
        match = next((i for i in ranked if kind in rows[i]["kind"].split(",")), None)
        if match is not None and match not in first:
            first.append(match)
    order = first + [i for i in ranked if i not in first]
    for i in order:
        line = json.dumps(rows[i], ensure_ascii=False)
        if len(line) + 1 <= budget:
            chosen.append((i,line))
            budget -= len(line) + 1
    return "\n".join(line for _, line in sorted(chosen))


def owner_turns(messages, public_only=False, *, limit=18):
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
    return result[-limit:] if limit > 0 else []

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
