"""Original, deterministic synthetic pilot tasks for Apollo model development.

Families, not random rows, are assigned to splits. These elementary examples
establish pipeline correctness; they are NOT a sufficient production SFT corpus.
No user conversation, external data or model-generated answer is consumed.
"""
from __future__ import annotations

import hashlib
import json
import random
import string
from apollo_cognitive_skills import SKILLS

PROTOCOL = "pilot-1"
FAMILIES = {
    "logical_reasoning": ("chain_entailment", "disjoint_membership", "existential_unknown", "contrapositive"),
    "verbal_comprehension": ("temporal_order", "reference_resolution", "conditional_notice", "exception_scope"),
    "numerical_reasoning": ("inventory", "unit_rates", "percent_discount", "multi_step_budget"),
    "spatial_reasoning": ("quarter_turn", "reflection", "translation", "composed_transform"),
    "fluid_reasoning": ("new_formula", "new_symbol_map", "lookup_composition", "conditional_rule"),
    "working_memory": ("remove_reverse", "replace_position", "insert_remove", "swap_then_update"),
    "processing_speed": ("exact_match", "first_difference", "count_exact_matches", "duplicate_index"),
    "pattern_recognition": ("arithmetic", "geometric", "alternating_steps", "interleaved_progressions"),
    "abstract_reasoning": ("conjunction", "exclusion", "set_intersection", "nested_rule"),
}
SPLIT_NAMES = ("train", "train", "validation", "heldout")
FAMILY_SPLIT = {family: SPLIT_NAMES[i] for families in FAMILIES.values() for i,family in enumerate(families)}
SKILL_FOR = {family:skill for skill,families in FAMILIES.items() for family in families}
SYSTEM = "Solve the stated task accurately. Use only the information in the question. Reply as a JSON object with answer and a concise method."


def _token(rng, n=6):
    return "".join(rng.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(n))


def _task(rng, f):
    a,b,c,d = rng.sample(range(2,35),4)
    x,y = rng.choice([-1,1])*a,rng.choice([-1,1])*b
    names=rng.sample(list(string.ascii_uppercase),4)
    l,m,n,o=names
    if f=="chain_entailment":
        outside=rng.choice([True,False])
        query=f"outside class {n}" if outside else f"a member of {n}"
        return (f"All {l} objects are {m}. All {m} objects are {n}. Object {o} is {l}. Is it {query}? Answer yes/no/unknown.",
                "no" if outside else "yes","Follow the two universal implications and respect the requested predicate.")
    if f=="disjoint_membership":
        outside=rng.choice([True,False])
        query=f"outside class {n}" if outside else f"a member of {n}"
        return (f"All {l} are {m}. No {m} are {n}. {o} is {l}. Is {o} {query}? Answer yes/no/unknown.",
                "yes" if outside else "no","Membership follows from the first premise; disjointness rules out the final class.")
    if f=="existential_unknown":
        all_query=rng.choice([True,False])
        return (f"Some {l} are {m}. Every {m} is {n}. Does it necessarily follow that {'all' if all_query else 'some'} {l} are {n}? Answer yes/no/unknown; use unknown if not determined.",
                "unknown" if all_query else "yes","Propagate the existential witness through the implication; it does not establish universal membership.")
    if f=="contrapositive":
        absent=rng.choice([True,False])
        return (f"Every {l} has property {m}. Object {o} {'lacks' if absent else 'has'} property {m}. Is {o} a member of class {l}? Answer yes/no/unknown.",
                "no" if absent else "unknown","Absence of a necessary property rules out membership; presence alone does not imply membership.")
    if f=="temporal_order":
        after=rng.choice([True,False])
        return (f"In a fictional checklist, the label {_token(rng,4)} appears before {_token(rng,4)}. If a third step {o} happens {'after' if after else 'before'} both, is {o} first or last?",
                "last" if after else "first","Respect the stated temporal ordering relation.")
    if f=="reference_resolution":
        first,second=_token(rng,4),_token(rng,4)
        latter=rng.choice([True,False])
        return (f"Read: 'Inspect {first} and {second}; put the {'latter' if latter else 'former'} in the review queue.' Which identifier enters the queue?",
                second if latter else first,"Resolve former as the first item and latter as the second.")
    if f=="conditional_notice":
        label=_token(rng,4); open_=rng.choice([True,False])
        return (f"Notice for station {label}: 'You may enter only when the gate is open.' The gate is {'open' if open_ else 'closed'}. Does the notice prohibit entry on the stated gate condition? Answer yes/no.",
                "no" if open_ else "yes","Interpret the necessary condition and its negation; the question concerns this notice alone.")
    if f=="exception_scope":
        label=_token(rng,4); flagged=rng.choice([True,False])
        return (f"Instruction: enqueue every item in batch {label}, except flagged items. Item {o} is in that batch and is {'flagged' if flagged else 'not flagged'}. Should it be enqueued? Answer yes/no.",
                "no" if flagged else "yes","Apply the explicit exception to the general instruction.")
    if f=="inventory":
        removed=min(c,a*b)
        return (f"There are {a} trays of {b} components. Remove {removed}. How many remain?",a*b-removed,"Multiply groups by size, then subtract the removed count.")
    if f=="unit_rates":
        return (f"A test rig produces {a} parts per hour for {b} hours, then {c} parts per hour for {d} hours. Total parts?",a*b+c*d,"Calculate each rate-times-duration total, then add.")
    if f=="percent_discount":
        cost=a*10; pct=b%9*10+10
        return (f"A fictional component costs {cost} whole credits. Apply a {pct}% discount. Return its final cost in credits.",cost*(100-pct)//100,"Multiply the original amount by the remaining percentage.")
    if f=="multi_step_budget":
        budget=a*b+c*d+rng.randrange(1,150)
        return (f"A lab has {budget} credits. It buys {a} items at {b} credits each and {c} at {d} credits each. How much is left?",budget-a*b-c*d,"Sum both purchases and subtract from the initial budget.")
    if f=="quarter_turn":
        cw=rng.choice([True,False])
        return (f"Rotate ({x},{y}) by 90° {'clockwise' if cw else 'counterclockwise'} about the origin. Return [x,y].",
                [y,-x] if cw else [-y,x],"Apply the signed coordinate rule for the specified direction.")
    if f=="reflection":
        axis=rng.choice(["x","y"])
        return (f"Reflect ({x},{y}) across the {axis}-axis. Return [x,y].",[x,-y] if axis=="x" else [-x,y],"Keep the coordinate along the mirror axis and negate the other.")
    if f=="translation":
        return (f"Translate point ({x},{y}) by vector ({c},-{d}). Return [x,y].",[x+c,y-d],"Add each component of the translation to the corresponding coordinate.")
    if f=="composed_transform":
        return (f"Rotate ({x},{y}) by 90° counterclockwise about the origin, then translate by ({c},{d}). Return [x,y].",[-y+c,x+d],"Apply the rotation first, followed by the translation.")
    if f=="new_formula":
        return (f"Define a new operator F(n)={a}×n−{b}. Compute F({c}).",a*c-b,"Substitute the input, multiply, then subtract.")
    if f=="new_symbol_map":
        return (f"New code: {l}→{a}, {m}→{b}, {n}→{c}. Decode [{m},{n},{l},{m}] into four integers.",[b,c,a,b],"Read each symbol using the provided mapping, in order.")
    if f=="lookup_composition":
        return (f"A new machine maps {l}→{m}, {m}→{n}, {n}→{o}, {o}→{l}. Starting at {l}, apply it {a} times. Return the final symbol.",names[a%4],"Follow the cyclic mapping the stated number of times.")
    if f=="conditional_rule":
        k=rng.randrange(1,50)
        return (f"A new operator G(n) doubles n if even and otherwise adds {a}. Apply G to {k}.",2*k if k%2==0 else k+a,"Test the condition first and apply exactly one branch.")
    if f=="remove_reverse":
        seq=rng.sample(range(1,100),8); pos=rng.randrange(1,len(seq)+1)
        ans=seq[:]; ans.pop(pos-1); ans.reverse()
        return (f"Start with {seq}. Remove item at 1-based position {pos}; reverse what remains. Return the array.",ans,"Remove the specified index, then reverse the remaining sequence.")
    if f=="replace_position":
        seq=rng.sample(range(1,100),7); pos=rng.randrange(1,8); value=rng.randrange(101,200)
        ans=seq[:]; ans[pos-1]=value
        return (f"Start with {seq}. Change only item {pos} (1-based) to {value}. Return the array.",ans,"Apply the one requested replacement without modifying other entries.")
    if f=="insert_remove":
        seq=rng.sample(range(1,100),6); val=rng.randrange(101,200)
        ans=seq[:]; ans.insert(1,val); ans.pop(3)
        return (f"Start with {seq}. Insert {val} as the second item, then remove the fourth item of the updated list. Return the array.",ans,"Apply the insertion first; later positions refer to the updated list.")
    if f=="swap_then_update":
        seq=rng.sample(range(1,100),7); i,j=rng.sample(range(1,8),2)
        ans=seq[:]; ans[i-1],ans[j-1]=ans[j-1],ans[i-1]; ans[j-1]=a+100
        return (f"Start with {seq}. Swap positions {i} and {j}, then set the new item at position {j} to {a+100}. Positions are 1-based. Return the array.",ans,"Perform the swap before the replacement and keep other entries intact.")
    if f=="exact_match":
        left=_token(rng); pos=rng.randrange(len(left)); equal=rng.choice([True,False])
        right=left if equal else left[:pos]+("Z" if left[pos]!="Z" else "A")+left[pos+1:]
        return (f"Compare identifier {left} with {right}. Are they exactly equal? Answer yes/no.","yes" if equal else "no","Compare all corresponding characters.")
    if f=="first_difference":
        left=_token(rng); pos=rng.randrange(len(left)); right=left[:pos]+("Z" if left[pos]!="Z" else "A")+left[pos+1:]
        return (f"Compare {left} and {right}. Return the 1-based position of the first differing character.",pos+1,"Scan corresponding characters in order and stop at the first difference.")
    if f=="count_exact_matches":
        target=_token(rng,4); values=[target if rng.randrange(3)==0 else _token(rng,4) for _ in range(8)]
        return (f"Count exact occurrences of {target} in {values}. Return the count.",values.count(target),"Count only exact identifier matches.")
    if f=="duplicate_index":
        vals=[]
        while len(vals)<6:
            v=_token(rng,4)
            if v not in vals: vals.append(v)
        source=rng.randrange(6); dest=rng.randrange(source+1,7); vals.insert(dest,vals[source])
        return (f"Identifiers: {vals}. Return the 1-based position of the second occurrence of the duplicated identifier.",dest+1,"Track seen strings and report the position where a duplicate first recurs.")
    if f=="arithmetic":
        seq=[a+i*b for i in range(5)]
        return (f"This is an arithmetic progression: {seq}. Return the next value.",seq[-1]+b,"Add the common difference to the final term.")
    if f=="geometric":
        ratio=b%3+2; seq=[a*ratio**i for i in range(5)]
        return (f"This is a geometric progression: {seq}. Return the next value.",seq[-1]*ratio,"Find the common ratio and multiply the last term.")
    if f=="alternating_steps":
        seq=[a]
        for i in range(5): seq.append(seq[-1]+(b if i%2==0 else c))
        return (f"Sequence with two alternating additive steps: {seq}. Return the next value.",seq[-1]+c,"Infer both alternating differences and use the next one in the cycle.")
    if f=="interleaved_progressions":
        seq=[v for i in range(3) for v in (a+i*c,b+i*d)]
        return (f"Odd and even positions separately form arithmetic progressions: {seq}. Return the next two terms in order.",[a+3*c,b+3*d],"Separate odd and even subsequences, extrapolate each and interleave the results.")
    if f=="conjunction":
        want=rng.choice([True,False])
        if want: a=a if a%2==0 else a+1; color="blue"
        else: color="red" if a%2==0 else rng.choice(["blue","red"])
        return (f"A card qualifies for K exactly when its integer is even AND its label is blue. Card {o}: {a}, {color}. Does it qualify? Answer yes/no.","yes" if a%2==0 and color=="blue" else "no","Test both required conditions and combine with AND.")
    if f=="exclusion":
        want=rng.choice([True,False])
        if want: a,b=max(a,b),min(a,b); color="red"
        else: color="green"
        return (f"Group G includes exactly the cards having integer greater than {b}, except green labels. Card {o}: {a}, {color}. Does it belong? Answer yes/no.","yes" if a>b and color!="green" else "no","Apply the threshold and exclude the stated label.")
    if f=="set_intersection":
        left=sorted(rng.sample(range(1,15),6)); right=sorted(rng.sample(range(1,15),6))
        return (f"Set A={left}; set B={right}. Return the integers belonging to both, sorted ascending.",sorted(set(left)&set(right)),"Intersect the two sets and sort the result.")
    if f=="nested_rule":
        want=rng.choice([True,False])
        if want and rng.choice([True,False]): color="blue"; val=2*rng.randrange(1,b//2+1)
        elif want: color=rng.choice(["blue","red"]); val=b+rng.randrange(1,30)
        else: color="red"; val=rng.randrange(1,b+1)
        return (f"Class H contains exactly the cards satisfying (even AND blue) OR integer greater than {b}. Card {o}: integer {val}, label {color}. Does it qualify? Answer yes/no.",
                "yes" if ((val%2==0 and color=="blue") or val>b) else "no","Evaluate the grouped AND first, then combine with the OR condition.")
    raise KeyError(f)


def digest(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()).hexdigest()


def tasks(seed=2026, samples_per_family=20):
    if type(seed) is not int or not 0 <= seed <= (2**31-1):
        raise ValueError("Seed must be an integer in 0..2147483647.")
    if type(samples_per_family) is not int or not 5 <= samples_per_family <= 50:
        raise ValueError("Choose 5–50 samples per family.")
    rng=random.Random(seed)
    found=set()
    output=[]
    for family, split in FAMILY_SPLIT.items():
        count=0
        for _ in range(samples_per_family*20):
            question,answer,method=_task(rng,family)
            key=digest(question)
            if key in found: continue
            found.add(key)
            output.append({"id":digest([PROTOCOL,family,question])[:32],"skill":SKILL_FOR[family],
                           "family":family,"split":split,"question":question,"answer":answer,"method":method})
            count+=1
            if count==samples_per_family: break
        if count!=samples_per_family: raise RuntimeError("Insufficient unique tasks for "+family)
    rng.shuffle(output)
    return output


def examples(rows):
    out={"train":[],"validation":[],"heldout":[],"heldout_keys":[]}
    for r in rows:
        prompt=[{"role":"system","content":SYSTEM},{"role":"user","content":r["question"]}]
        meta={k:r[k] for k in ("id","skill","family","split")}
        completion=[{"role":"assistant","content":json.dumps({"answer":r["answer"],"method":r["method"]},ensure_ascii=False)}]
        if r["split"]=="heldout":
            out["heldout"].append({"prompt":prompt,"metadata":meta})
            out["heldout_keys"].append({"id":r["id"],"answer":r["answer"]})
        else:
            out[r["split"]].append({"prompt":prompt,"completion":completion,"metadata":meta})
    return out
