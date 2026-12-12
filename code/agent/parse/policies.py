from __future__ import annotations

import re
from collections import defaultdict
from decimal import Decimal
from typing import Any


def shared_caps(question: str, as_of: str) -> list[dict[str, Any]]:
    """Read dated shared-cap declarations; only effective values are returned."""
    covered = re.search(r"shared cap covers (.*?) together\.", question, re.I)
    ads = tuple(sorted(re.findall(r"ad_\d+", covered.group(1)))) if covered else ()
    if not ads:
        return []
    values = [(m.group(1), Decimal(m.group(2))) for m in re.finditer(r"shared cap (?:published and )?effective on (\d{4}-\d{2}-\d{2}) (?:is|was) \$(\d+(?:\.\d+)?)", question, re.I) if m.group(1) <= as_of]
    if not values:
        return []
    date, amount = max(values, key=lambda x: x[0])
    return [{"ads": list(ads), "effective_on": date, "amount": amount}]


def min_outcomes(question: str) -> int | None:
    patterns = [r"at least (\d+) (?:confirmed )?(?:qualifying )?outcomes?", r"minimum of (\d+) confirmed outcomes?", r"minimum(?: confirmed)?(?: qualifying)? outcomes?\s*(?:of|is|must be at least|>=|=)?\s*(\d+)", r"(\d+) (?:settled|confirmed) outcomes? before funding"]
    for pattern in patterns:
        m = re.search(pattern, question, re.I)
        if m:
            return int(m.group(1))
    return None


def required_wording(question: str) -> tuple[str|None,bool]:
    q=question.casefold()
    cues=("approved wording","required wording","must use the exact line","must include the wording","use this exact line")
    if not any(x in q for x in cues):return None,False
    match=re.search(r"(?:approved wording|required wording|exact line|wording)\s*(?:is|must be|:)?\s*[\"“]([^\"”]+)[\"”]",question,re.I)
    return (match.group(1),False) if match else (None,True)


def contributions(question: str, limits: list[dict[str, Any]], as_of: str) -> dict[str, Decimal]:
    values: dict[str, Decimal] = {}
    dates=re.findall(r"(?:contribution|signed)\s+terms[^.]{0,100}?effective on (\d{4}-\d{2}-\d{2})",question,re.I)
    question_terms_visible=not dates or any(d<=as_of for d in dates)
    q = re.compile(r"\$(\d+(?:\.\d+)?) per qualifying (?:unit|order|outcome)[^$]{0,60}?for (ad_\d+)", re.I)
    # Also support the common `for ad_X ... is $N` ordering.
    q2 = re.compile(r"for (ad_\d+)\s+(?:and|:)?\s*\$?(\d+(?:\.\d+)?)", re.I)
    q3 = re.compile(r"\$(\d+(?:\.\d+)?)\s+for\s+(ad_\d+)", re.I)
    if question_terms_visible:
        for m in q.finditer(question):
            values[m.group(2)] = Decimal(m.group(1))
        for m in q2.finditer(question):
            values.setdefault(m.group(1), Decimal(m.group(2)))
        for m in q3.finditer(question):
            values.setdefault(m.group(2), Decimal(m.group(1)))
    for row in limits:
        text = row["reason"]
        matches = re.findall(r"contribution is \$(\d+(?:\.\d+)?) per qualifying (?:order|unit|outcome)", text, re.I)
        if matches:
            values[row["ad_id"]] = Decimal(matches[-1])
    return values


def incentive(req: dict[str, str], question: str) -> Decimal:
    if req.get("incentive_cost_usd"):
        return Decimal(req["incentive_cost_usd"])
    m = re.search(r"\$(\d+(?:\.\d+)?) per (?:qualifying )?(?:order|unit|outcome) incentive", question, re.I)
    return Decimal(m.group(1)) if m else Decimal("0")


def is_block_case(question: str) -> bool:
    q = question.casefold()
    return any(x in q for x in ("indivisible", "one complete block", "full-budget alternatives", "at most one complete"))


def unresolved_limit(reason: str, media_path: str, ad_copy: str | None) -> str | None:
    """Return constraint text we cannot safely verify from structured fields."""
    r=reason.casefold()
    if "only cleared render" in r or "artwork showing" in r or "later talent clearance" in r:
        return reason
    if "no attached media" in r or "caption-only" in r or "caption only" in r:
        if media_path:
            return reason
    if "required wording" in r or "must include this wording" in r or "exact cta" in r:
        quoted=re.findall(r"[\"“](.*?)[\"”]",reason)
        if not ad_copy or (quoted and any(x.casefold() not in ad_copy.casefold() for x in quoted)):
            return reason
    if "not approved for the current booking" in r or "not cleared for this placement" in r:
        return reason
    understood=("cleared up to", "spend clearance", "approved ceiling", "approved local backup capacity", "available stock supports only", "dealer can support", "no remaining eligible appointments",
        "provisional allocation limit", "allocation window after", "clearance before the placement review",
        "placement clearance", "indivisible booking", "finance terms", "placement approval for this variant and segment",
        "allocation before review", "operations approval", "next release for", "signed northeast rollout clearance",
        "signed placement clearance", "test slot", "no additional spend beyond")
    return None if any(x in r for x in understood) else reason


def review_flags(question: str) -> list[str]:
    q=question.casefold();flags=[]
    test_intent=("propose a test","recommend a test","follow-up creative test","follow up test","test slot","a/b test","ab test","opening-shot test","opening shot test","test next","what should happen to the test","recommend a comparison","propose a comparison","test the second variant")
    if any(x in q for x in test_intent):
        flags.append("test design or feasibility")
    if "benchmark" in q or "reference extract" in q or "peer campaign" in q:
        flags.append("benchmark comparability")
    if any(x in q for x in ("new creative","creative brief","creative recommendation","opening shot","opening-shot","timestamp","video segment","which portion of the video","what should the ad show")):
        flags.append("creative or media inspection")
    if re.search(r"only if.{0,120}(?:settled|current cohort|zero)",q):
        flags.append("conditional funding rule")
    if "which breakdown" in q:
        flags.append("delivery-dimension analysis")
    return list(dict.fromkeys(flags))
