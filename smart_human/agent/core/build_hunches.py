"""Build assets/hunches_v1.json from the insight_v2 hunch library (instinct-ai build/smart-human/insight_v2/pack/hunches_v3.json).

    python -m smart_human.agent.core.build_hunches <path to hunches_v3.json>

The library holds 231 generic expert questions ("hunches"), each with the facts that confirm it and the facts that kill it.
No user data is in it. Each hunch is mapped onto one of our 40 areas (assets/areas_v1.json):
  direct          its own `area` is one of ours;
  keyword:<word>  its question names a topic of one area that fits its library group (first match in GROUPS[group]);
  group:<group>   the default area for its library group.
The mapping is a proposal (status proposed): the asset is marked a placeholder until Anvesh reviews it.
insight_area_brief serves each area's hunches as `expert_questions`.
"""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ASSETS = os.path.join(os.path.dirname(HERE), "assets")

# Per library group: (pattern, area) tried in order on the question (word boundaries, lower case), then the group default.
# A hunch only moves to an area that fits its own group, so a lifestyle question can never land in credit_overdue.
B = r"\b"
GROUPS = {
    "debt": ([(r"gold", "gold_loan"), (r"savings life policy|policy loan|insurance", "insurance"),
              (r"credit card|card balances?|card utilisation|minimum due|card's due|annual or joining fee|limit increase",
               "credit_cards"),
              (r"pay-?later|no-cost", "paylater_shopping"), (r"jlg|mudra|small business", "business_income"),
              (r"epf", "employer_contributions")], "costly_loan"),
    "bureau": ([(r"overdue|dpd|npa|sma-?2|days-past-due|collection|notices", "credit_overdue"),
                (r"enquir\w*|applications?|seeking", "loan_applications"), (r"card", "credit_cards"),
                (r"bounced?|missed", "bank_bounces")], "report_error"),
    "income": ([(r"person|p###", "people_flows"), (r"freelanc\w*|gig|business|professional", "business_income"),
                (r"employer|final settlement|tds|standard deduction", "employer_contributions"),
                (r"due dates?|bounces?", "bank_bounces")], "income"),
    "fees": ([(r"mandates?|autopay|subscriptions?|trial|recurring", "mandates_subscriptions"),
              (r"credit card|card late fee|cash advance|cash is being withdrawn on a credit card", "credit_cards"),
              (r"pay-?later|no-cost", "paylater_shopping"), (r"fastag|toll", "vehicle_legal"),
              (r"recharges?|utility|bills?", "utilities"), (r"aggregator|consents?", "account_freeze")], "bank_fees"),
    "insurance": ([(r"two-wheeler|used-car|vehicle insurance|motor", "vehicle_legal"), (r"edli", "employer_contributions"),
                   (r"health|hospitali[sz]ation", "health")], "insurance"),
    "synthesis": ([(r"bounces?|auto-debit", "bank_bounces"), (r"owner|household", "people_flows"),
                   (r"foir|applying", "loan_applications"), (r"prepay|freed emi", "costly_loan")], "synthesis"),
    "savings": ([(r"epf|esic|pf|uan", "employer_contributions"), (r"tax|tds|15g|deductions?", "govt_tax"),
                 (r"rewards?|points", "rewards"), (r"apy|pension", "savings")], "savings"),
    "legal": ([(r"pan|tds|tax", "govt_tax"), (r"pf claim", "employer_contributions"), (r"sip|mutual fund", "savings"),
               (r"fraud|scam|unregulated|unauthorised|spam|otp", "scams_fraud"),
               (r"property|documents|hypothecation", "costly_loan"),
               (r"kyc|frozen|freeze|inoperative|dormant|blocked", "account_freeze"),
               (r"challan|fastag|vehicle|motor", "vehicle_legal"),
               (r"mandate|autopay|pre-debit", "mandates_subscriptions"),
               (r"recovery|cheque|sarfaesi|demand notice", "credit_overdue"),
               (r"gold", "gold_loan")],
              "govt_tax"),
    "bills": ([(r"phone|mobile|broadband|dth|ott|sims?|voice|telecom|recharged", "telecom"),
               (r"fastag|toll", "vehicle_legal"), (r"pay-?later|credit line", "paylater_shopping")], "utilities"),
    "lifestyle": ([(r"food|swiggy|zomato|quick-commerce|delivery|restaurant|dining", "everyday_spending"),
                   (r"pay-?later|no-cost", "paylater_shopping"), (r"streaming|ott|subscriptions?", "mandates_subscriptions"),
                   (r"pharmacy|medicines|diagnostics", "health"), (r"school|college|coaching|education", "education"),
                   (r"rewards?|surcharge", "rewards"), (r"betting|gaming|alcohol|dating", "scams_fraud")],
                  "travel_rent_lifestyle"),
}

KEEP = ("id", "source", "question", "why", "confirms", "kills", "ask")


def area_for(h, ours):
    if h.get("area") in ours:
        return h["area"], "direct"
    text = f"{h.get('question') or ''} {h.get('id') or ''}".lower().replace("_", " ")
    group = h.get("group") or ""
    pairs, default = GROUPS.get(group, ([], "synthesis"))
    for pat, area in pairs:
        if area in ours and re.search(B + "(?:" + pat + ")" + B, text):
            return area, f"keyword:{pat.split('|')[0]}"
    return default, f"group:{group}"


def build(src):
    lib = json.load(open(src, encoding="utf-8"))
    ours = {a["id"] for a in json.load(open(os.path.join(ASSETS, "areas_v1.json"), encoding="utf-8"))["areas"]}
    rows = []
    for h in lib["hunches"]:
        area, rule = area_for(h, ours)
        rows.append(dict({k: h.get(k) for k in KEEP}, area=area, area_rule=rule, library_group=h.get("group")))
    return dict(
        status="proposed by Claude 22 Dec 2026; area mapping to review (Anvesh)",
        why="expert questions from the insight_v2 hunch library (231), mapped onto areas_v1 so insight_area_brief can serve them",
        source="instinct-ai build/smart-human/insight_v2/pack/hunches_v3.json",
        hunches=rows)


if __name__ == "__main__":
    out = build(sys.argv[1])
    path = os.path.join(ASSETS, "hunches_v1.json")
    json.dump(out, open(path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    from collections import Counter
    print(path, len(out["hunches"]), dict(Counter(r["area_rule"].split(":")[0] for r in out["hunches"])))
