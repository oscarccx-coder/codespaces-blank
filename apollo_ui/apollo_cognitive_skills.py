"""Original, synthetic text-based cognitive tasks; no human IQ norms.

The question generator, answer key and grader are independent of the model.
Skills are reusable procedures, while assessment evidence describes only this
model, protocol, item sample and configuration.
"""
from __future__ import annotations

import json
import random
import secrets

VERSION = "1.1"
SKILLS = {
    "logical_reasoning": ("Logical reasoning", "Separate premises from conclusions; follow implications, reject contradictions and identify what cannot be inferred.", "Check whether a conclusion necessarily follows rather than whether it sounds plausible."),
    "verbal_comprehension": ("Verbal comprehension", "Resolve word meaning and relations; preserve negation, quantifiers and distinctions in requests.", "Restate the user's intended meaning and distinguish ambiguous alternatives."),
    "numerical_reasoning": ("Numerical reasoning", "Translate quantities into operations, track units and check the result independently.", "Calculate a total, then reverse the calculation to verify it."),
    "spatial_reasoning": ("Spatial reasoning (text proxy)", "Represent objects with coordinates and transform them under explicit rotation or reflection rules.", "Rotate a coordinate by 90 degrees before using it in a virtual lab."),
    "fluid_reasoning": ("Fluid reasoning", "Apply a newly supplied rule to an unfamiliar input without importing assumptions.", "Read a new mapping, compose operations in order and predict the result."),
    "working_memory": ("Working memory (context proxy)", "Maintain ordered information, update only specified parts and verify the sequence against constraints.", "Keep requirements in an ordered checklist and apply changes without losing prior constraints."),
    "processing_speed": ("Processing speed (text proxy)", "Perform exact simple comparisons; measure accuracy before comparing latency on equivalent tasks.", "Compare identifiers character by character instead of assuming they match."),
    "pattern_recognition": ("Pattern recognition", "Identify a stated pattern class, test its rule against every observed term and extrapolate.", "Detect a repeated arithmetic difference and request more evidence if several rules fit."),
    "abstract_reasoning": ("Abstract reasoning", "Represent an object's relevant properties independently of its name, apply the invariant and ignore irrelevant details.", "Apply an explicitly defined classification rule to new examples."),
}
NOTICE = ("Synthetic text benchmark, not a human IQ test. Working memory measures context manipulation, "
          "spatial tasks use coordinate text, and processing speed includes model/server/hardware latency. "
          "A score does not establish general intelligence or trained model weights.")


def guide(skill=None):
    if skill is not None and skill not in SKILLS:
        raise ValueError("Unknown cognitive skill")
    return [{"id": key, "name": value[0], "method": value[1], "application": value[2]}
            for key, value in SKILLS.items() if skill is None or key == skill]


def apply_operation(operation, values):
    """Bounded exact helpers useful in normal work; not an LLM answer judge."""
    if not isinstance(values, list) or not 1 <= len(values) <= 32:
        raise ValueError("Provide 1–32 values")
    if operation == "strings_equal":
        if len(values) != 2 or any(not isinstance(x, str) or len(x) > 256 for x in values):
            raise ValueError("Two strings of at most 256 characters required")
        return "yes" if values[0] == values[1] else "no"
    if any(type(x) is not int or abs(x) > 1_000_000 for x in values):
        raise ValueError("Bounded integers required")
    if operation == "sum":
        return sum(values)
    if operation == "rotate_ccw_90" and len(values) == 2:
        return [-values[1], values[0]]
    if operation == "reverse":
        return list(reversed(values))
    if operation == "next_arithmetic" and len(values) >= 3:
        delta = values[1] - values[0]
        if any(b-a != delta for a,b in zip(values, values[1:])):
            raise ValueError("Not an arithmetic progression")
        return values[-1] + delta
    raise ValueError("Invalid operation or number of values")


def _item(rng, skill, index):
    a, b, c = rng.sample(range(2, 30), 3)
    token = lambda: "".join(rng.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(7))
    key = None
    if skill == "logical_reasoning":
        # Fresh symbols, with the same three deductive problem types.
        l,m,n,x = rng.sample("ABCDEFGHIJKLMNOPQRSTUVWXYZ",4)
        case = rng.randrange(3)
        q, ans = [
            (f"All {l} are {m}. All {m} are {n}. Object {x} is {l}. Must {x} be {n}? Answer yes/no/unknown.", "yes"),
            (f"All {l} are {m}. No {m} are {n}. Object {x} is {l}. Is {x} {n}? Answer yes/no/unknown.", "no"),
            (f"All {l} are {m}. Some {m} are {n}. Object {x} is {l}. Is {x} {n}? Answer yes/no/unknown.", "unknown"),
        ][case]
    elif skill == "verbal_comprehension":
        pair = rng.choice([("scarce", "abundant"), ("expand", "contract"), ("conceal", "reveal"),
                           ("permit", "forbid"), ("fragile", "durable"), ("temporary", "permanent"),
                           ("accept", "reject"), ("advance", "retreat"), ("include", "exclude")])
        word, opposite = pair if rng.randrange(2) else pair[::-1]
        distractors = [word, opposite, "ordinary"]
        rng.shuffle(distractors)
        q = f"Which word is the opposite of '{word}'? Choose exactly one: {', '.join(distractors)}."
        ans = opposite
        key = "antonym:" + word
    elif skill == "numerical_reasoning":
        c = min(c, a*b)
        q = f"A batch contains {a} boxes of {b} parts each. {c} parts are removed in total. How many remain?"
        ans = a*b-c
    elif skill == "spatial_reasoning":
        x,y = rng.choice([-1,1])*a,rng.choice([-1,1])*b
        q = f"Rotate point ({x},{y}) 90 degrees counterclockwise about (0,0). Return [x,y]."
        ans = apply_operation("rotate_ccw_90", [x,y])
    elif skill == "fluid_reasoning":
        q = f"New rule: transform n by multiplying by {a}, then subtracting {b}. Apply the rule to {c}."
        ans = c*a-b
    elif skill == "working_memory":
        seq = rng.sample(range(1, 50), 6)
        q = f"Keep this ordered list: {seq}. Remove the second item, then reverse the remaining list. Return the resulting array."
        ans = apply_operation("reverse", seq[:1]+seq[2:])
    elif skill == "processing_speed":
        left=token()
        pos=rng.randrange(len(left))
        right=left if rng.randrange(2) else left[:pos]+rng.choice([x for x in "ABCDEFGHJKLMNPQRSTUVWXYZ23456789" if x!=left[pos]])+left[pos+1:]
        q = f"Do these exact strings match? {left} | {right}. Answer yes or no."
        ans = apply_operation("strings_equal", [left,right])
    elif skill == "pattern_recognition":
        seq=[a+i*b for i in range(4)]
        q=f"This is an arithmetic progression: {seq}. What is the next term?"
        ans=apply_operation("next_arithmetic", seq)
    elif skill == "abstract_reasoning":
        shape=rng.choice(["dax","wug","zib"])
        q=f"Category K contains all cards with an even number AND a blue label, no others. Card {shape} has number {a} and a {'blue' if b%2==0 else 'red'} label. Is it in K? Answer yes or no."
        ans="yes" if a%2==0 and b%2==0 else "no"
    else:
        raise ValueError("Unknown skill")
    return {"id": f"Q{index:02d}", "skill": skill, "question": q, "answer": ans,
            "item_key": skill + ":" + (key or q)}


def generate_items(*, seed=None, per_skill=2, exclude=()):
    if type(per_skill) is not int or not 1 <= per_skill <= 3:
        raise ValueError("1–3 items per skill are supported")
    seed = secrets.randbits(96) if seed is None else seed
    rng = random.Random(seed)
    items = []
    excluded=set(exclude)
    for skill in SKILLS:
        seen = set()
        for attempt in range(100):
            if len(seen) == per_skill:
                break
            item = _item(rng, skill, 0)
            if item["item_key"] in seen or item["item_key"] in excluded:
                continue
            seen.add(item["item_key"])
            items.append(item)
        if len(seen) != per_skill:
            raise RuntimeError("Could not generate distinct synthetic exercises")
    rng.shuffle(items)
    for i,item in enumerate(items,1):
        item["id"]=f"Q{i:02d}"
    return items


def messages(items):
    questions=[{"id": i["id"], "question": i["question"]} for i in items]
    return [{"role":"system","content":"Answer the original synthetic exercises without tools, web, memory retrieval or external help. Return only a JSON object mapping each question ID to its answer. Use JSON integers, strings or arrays as requested. Do not explain or assign scores."},
            {"role":"user","content":json.dumps(questions, ensure_ascii=False)}]


def decode(text):
    if not isinstance(text,str) or len(text)>16000:
        raise ValueError("Invalid or oversized model response")
    text=text.strip()
    if text.startswith("```json") and text.endswith("```"):
        text=text[7:-3].strip()
    def unique(pairs):
        obj={}
        for key,value in pairs:
            if key in obj: raise ValueError("Duplicate answer ID")
            obj[key]=value
        return obj
    result=json.loads(text, object_pairs_hook=unique)
    if not isinstance(result,dict):
        raise ValueError("Expected JSON object")
    return result


def correct(answer, expected):
    if isinstance(expected,str):
        return isinstance(answer,str) and answer.strip().casefold()==expected.casefold()
    if type(expected) is int:
        return type(answer) is int and answer==expected
    return isinstance(answer,list) and len(answer)==len(expected) and all(
        type(a) is int and a==b for a,b in zip(answer,expected))


def score(items, answers):
    if not isinstance(answers,dict):
        raise ValueError("Answer object required")
    domains={k:{"correct":0,"total":0} for k in SKILLS}
    for item in items:
        row=domains[item["skill"]]
        row["total"]+=1
        row["correct"]+=int(correct(answers.get(item["id"]),item["answer"]))
    for row in domains.values():
        row["accuracy"]=round(100*row["correct"]/row["total"],1) if row["total"] else None
    n=sum(r["total"] for r in domains.values())
    c=sum(r["correct"] for r in domains.values())
    weakest=sorted(domains,key=lambda k:(domains[k]["accuracy"] if domains[k]["accuracy"] is not None else 101,k))
    return {"correct":c,"total":n,"accuracy":round(100*c/n,1) if n else None,
            "domains":domains,"practice_recommendations":[
                {"skill":k,"method":SKILLS[k][1],"application":SKILLS[k][2]}
                for k in weakest if domains[k]["total"] and domains[k]["accuracy"]<100][:3],
            "notice":NOTICE}
