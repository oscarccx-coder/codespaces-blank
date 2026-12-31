"""Guided cognitive practice and independent, disjoint evaluations.

This trains reasoning procedures in-context; it does not modify model weights.
Only verified synthetic labels from practice are eligible for dataset export.
"""
from __future__ import annotations
import json
from apollo_cognitive_skills import SKILLS, VERSION, guide, generate_items, messages, correct

TRAINING_NOTICE = (
    "Guided practice is in-context learning, not model-weight training. "
    "The guided final score measures transfer with lesson support; the fresh unaided "
    "check contains no lessons or previous answers. A change on small synthetic samples "
    "does not prove retained learning or general intelligence."
)
LESSONS = {
    "logical_reasoning": ("Follow universal implications; disjoint classes rule out membership; a 'some' premise does not determine every individual.",
                          "All P are Q; all Q are R; S is P. S must be R (yes)."),
    "verbal_comprehension": ("Identify the requested semantic relationship (opposite, not similar). Compare each candidate with the target.",
                             "Opposite of noisy: quiet, not loud."),
    "numerical_reasoning": ("Compute groups of items by multiplication, subtract removed items once, and check the remainder is between zero and the starting count.",
                            "40 boxes of 6 minus 5 parts: 40 × 6 − 5 = 235."),
    "spatial_reasoning": ("For a 90-degree counterclockwise rotation about the origin, transform (x,y) to (-y,x). Preserve signs.",
                          "(0, 4) rotates to (-4, 0)."),
    "fluid_reasoning": ("Translate the stated new rule into ordered operations; apply them exactly without substituting familiar rules.",
                        "Rule: double then subtract 3. Input 31 → 62 → 59."),
    "working_memory": ("Copy the ordered information, apply the requested removal/update first, then apply the requested reordering; count the remaining entries.",
                        "Remove the second item from [3,8,5,2], then reverse → [2,5,3]."),
    "processing_speed": ("Compare the full strings character by character. Length or any differing character means no; otherwise yes. Accuracy comes first.",
                         "AXY9 vs AXY8: no."),
    "pattern_recognition": ("For a stated arithmetic progression, compute adjacent differences, check they agree, and add that difference to the last term.",
                            "[1,6,11,16]: difference 5, next 21."),
    "abstract_reasoning": ("Apply the explicit classification criteria independently and combine them using the stated AND/OR rule; ignore names and other attributes.",
                           "Even AND green: card numbered 6 with green label qualifies; 6 with red does not."),
}


def curriculum(skill=None):
    return [dict(row, technique=LESSONS[row["id"]][0], worked_example=LESSONS[row["id"]][1])
            for row in guide(skill)]


def make_session(rounds=2):
    if type(rounds) is not int or not 1 <= rounds <= 3:
        raise ValueError("Choose 1–3 guided practice rounds.")
    # Each item key is excluded from every subsequent stage, including verbal
    # target words even if the option order differs. No held-out key is reused.
    phases=[("baseline","unaided")]
    phases.extend((f"practice_{i+1}","practice") for i in range(rounds))
    phases.extend([("guided_evaluation","guided"),("unaided_retest","unaided")])
    seen=set()
    out=[]
    for key,mode in phases:
        items=generate_items(exclude=seen)
        seen.update(i["item_key"] for i in items)
        out.append({"id":key,"mode":mode,"items":items})
    return out


def feedback(items,answers):
    """One verified worked correction per missed skill; never model prose."""
    rows={}
    for item in items:
        skill=item["skill"]
        if skill not in rows and not correct(answers.get(item["id"]),item["answer"]):
            rows[skill]={"skill":skill,"question":item["question"],
                         "expected":item["answer"],"technique":LESSONS[skill][0]}
    return rows


def guided_messages(items, corrections):
    """Only previously completed exercises are eligible for corrective feedback."""
    prompt=messages(items)
    relevant={item["skill"] for item in items}
    notes=[]
    for key in SKILLS:
        if key not in relevant:
            continue
        technique, example=LESSONS[key]
        note=f"{SKILLS[key][0]}: {technique} Example: {example}"
        if key in corrections:
            row=corrections[key]
            note+=" Prior graded exercise: "+row["question"]+" Correct answer: "+json.dumps(row["expected"],ensure_ascii=False)+"."
        notes.append(note)
    prompt[0]["content"]+="\nUse these checked teaching notes and prior corrections; they do not contain the current answer key.\n"+"\n".join(notes)
    return prompt


def training_examples(items):
    """Supervised reference labels for practice only, not model predictions."""
    return [{"skill":item["skill"],"protocol":VERSION,
             "messages":[{"role":"system","content":"Use the reasoning rule in the question. Answer only with the requested JSON value."},
                         {"role":"user","content":item["question"]},
                         {"role":"assistant","content":json.dumps(item["answer"],ensure_ascii=False)}]}
            for item in items]


def compare(baseline, guided, unaided):
    def change(a,b):
        return round(b-a,1)
    return {
        "baseline_accuracy":baseline["accuracy"],
        "guided_accuracy":guided["accuracy"],
        "unaided_accuracy":unaided["accuracy"],
        "guided_change_pp":change(baseline["accuracy"],guided["accuracy"]),
        "unaided_change_pp":change(baseline["accuracy"],unaided["accuracy"]),
        "domains":{key:{
            "baseline_correct":baseline["domains"][key]["correct"],
            "guided_correct":guided["domains"][key]["correct"],
            "unaided_correct":unaided["domains"][key]["correct"],
            "total":baseline["domains"][key]["total"],
            "guided_change_pp":change(baseline["domains"][key]["accuracy"],guided["domains"][key]["accuracy"]),
            "unaided_change_pp":change(baseline["domains"][key]["accuracy"],unaided["domains"][key]["accuracy"])}
            for key in SKILLS},
        "notice":TRAINING_NOTICE,
    }
