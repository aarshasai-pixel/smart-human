"""Reference implementation of area discovery's mapping step (W2-02), v1 on today's smart-human labels.
Guide for the devs, not the build: the build reads every table from area_rules_v1.json."""
# Draft area rules v1 on today's smart-human labels. Generic: no sender, lender or user named.
# 23 Dec 2026 (area-rules sheet): food_delivery renamed everyday_spending; ordinary bank notices have no area (Decisions 1).
NOISE_TYPES = {"otp", "wallet_topup", "order_update"}
OFFER_TYPES = {"promo", "loan_offer", "card_offer"}
# 1. message type decides the area (whatever the sender)
TYPE_AREA = {
 "loan_offer": ["costly_loan"], "card_offer": ["credit_cards"],
 "credit_report_pulled": ["loan_applications", "report_error"],
 "loan_application": ["loan_applications"], "loan_rejected": ["loan_applications"], "loan_approved_pending": ["loan_applications"],
 "loan_disbursed": ["loan_applications", "costly_loan"],
 "emi_due": ["due_soon"], "emi_overdue": ["credit_overdue", "due_soon"], "emi_paid": ["due_soon"],
 "bounce_or_penalty": ["bank_bounces"], "fee_warning": ["bank_fees"], "mandate_upcoming": ["mandates_subscriptions"],
 "insurance": ["insurance"], "recharge_due": ["telecom"], "recharge_done": ["telecom"], "data_usage": ["telecom"],
 "card_statement": ["credit_cards"], "card_payment": ["credit_cards"], "bnpl_statement": ["paylater_shopping"], "bnpl_spend": ["paylater_shopping"],
}
# 2a. sender type + message type pairs that are more specific than either alone
PAIR_AREA = {
 ("bank", "balance_alert"): ["bank_fees"], ("bank", "service_notice"): ["noise"],
 ("lender", "credit"): ["costly_loan"], ("lender", "debit"): ["due_soon"],
 ("wallet", "credit"): ["people_flows", "income", "business_income"], ("wallet", "other"): ["business_income", "people_flows"],
 ("lender", "other"): ["costly_loan"], ("lender", "promo"): ["costly_loan"], ("lender", "service_notice"): ["due_soon"], ("unknown", "service_notice"): ["due_soon"],
 ("bank", "promo"): ["noise"], ("bank", "credit"): ["income"], ("unknown", "credit"): ["income"],
}
# 2b. sender type decides the area
SENDER_AREA = {
 "telecom": ["telecom"], "utility": ["utilities"], "govt_tax": ["govt_tax"], "govt_fine": ["vehicle_legal"],
 "govt_id": ["bank_limits"], "govt_alert": ["scams_fraud"], "insurer": ["insurance"], "investment": ["trading_platforms"],
 "bnpl": ["paylater_shopping"], "card": ["credit_cards"], "bureau": ["report_error", "loan_applications"],
 "merchant_food": ["everyday_spending"], "merchant_quick_commerce": ["everyday_spending"], "merchant_travel": ["travel_rent_lifestyle"],
 "merchant_subscription": ["mandates_subscriptions"], "merchant_rewards": ["rewards"], "person": ["people_flows"],
 "merchant_ecommerce": ["noise"], "merchant_fashion": ["noise"], "merchant_electronics": ["noise"], "merchant_auto": ["noise"],
 "logistics": ["noise"], "account_aggregator": ["noise"], "noise": ["noise"],
}
GENERIC_BILL = {"bill_generated", "bill_due_reminder", "bill_paid"}
# 3. payee type of a money message decides the area
PAYEE_AREA = {
 ("debit", "person"): ["people_flows"], ("debit", "person_or_unknown_upi"): ["people_flows"],
 ("credit", "person"): ["people_flows", "income", "business_income"], ("credit", "person_or_unknown_upi"): ["people_flows", "income", "business_income"],
 ("debit", "self_transfer"): ["noise"], ("credit", "self_transfer"): ["noise"],
 ("debit", "medical"): ["health"], ("debit", "fuel_transport"): ["travel_rent_lifestyle"], ("credit", "fuel_transport"): ["travel_rent_lifestyle"],
 ("debit", "telecom_utility"): ["utilities", "telecom"], ("debit", "restaurant_cafe"): ["everyday_spending"],
 ("debit", "food_delivery"): ["everyday_spending"], ("debit", "quick_commerce"): ["everyday_spending"],
 ("debit", "lender"): ["due_soon"], ("credit", "lender"): ["costly_loan"], ("debit", "goodscore"): ["mandates_subscriptions"],
 ("debit", "savings_investment"): ["savings"], ("debit", "wallet_topup"): ["noise"], ("credit", "cash"): ["income"],
 ("bnpl_spend", "quick_commerce"): ["paylater_shopping"], ("bnpl_spend", "telecom_utility"): ["paylater_shopping"],
 ("bnpl_spend", "food_delivery"): ["paylater_shopping"], ("bnpl_spend", "person"): ["paylater_shopping"],
}
SPECIFIC_SENDERS_OVERRIDE_TYPE = {"telecom", "utility", "govt_tax", "govt_fine", "insurer", "card", "bnpl"}

def label_area(et, ty, direction, cc):
    """Returns (areas, how). how in noise|type|pair|sender|payee|none"""
    if ty in NOISE_TYPES:
        return ["noise"], "noise_type"
    if ty in TYPE_AREA:
        return TYPE_AREA[ty], "type"
    if (et, ty) in PAIR_AREA:
        return PAIR_AREA[(et, ty)], "pair"
    if ty in GENERIC_BILL and et not in SENDER_AREA:
        return ["due_soon"], "type"
    if direction and cc and (direction, cc) in PAYEE_AREA:
        return PAYEE_AREA[(direction, cc)], "payee"
    if et in SENDER_AREA:
        a = SENDER_AREA[et]
        if a == ["noise"] and ty in ("debit", "credit"):
            return None, "none"
        return a, "sender"
    return None, "none"
import json,re,os
TA=json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)),'area_rules_v1.json')))['lookup_4_words_classify']
PAT=[(a,t,re.compile(r'(?<![a-z0-9])'+re.escape(t)+r'(?![a-z0-9])')) for a,ts in TA.items() for t in ts]
MONEY=re.compile(r'(?<![a-z])(debited|credited|spent|withdrawn|transaction of|txn of)(?![a-z])')
FACT=re.compile(r'(?<![a-z])(debited|credited|overdue|bounced|unpaid|outstanding|penalty|rejected|failed|suspended|barred|disconnect\w*|expired|lapsed|due on|due date|amount due|paid|received|generated)(?![a-z])')
WORD_ONLY={'gold_loan','employer_contributions','savings','govt_tax','utilities','vehicle_legal','education','health','rentals','trading_platforms','rewards','scams_fraud','account_freeze','bank_limits','income','business_income'}
def word_areas(txt):
    hits={}
    for a,t,p in PAT:
        if p.search(txt): hits[a]=max(hits.get(a,0),len(t))
    return [a for a,_ in sorted(hits.items(),key=lambda x:-x[1])[:2]]
def area_of(m, txt):
    """returns (areas, how, klass)"""
    a,how=label_area(m['et'],m['ty'],m['dir'],m['cc'])
    unknown_promo = (m['et'] in ('unknown',None) and m['ty'] in OFFER_TYPES)
    if a is None or unknown_promo:
        w=word_areas(txt)
        if w: a,how=w,'words'
        elif unknown_promo and not FACT.search(txt): a,how=['noise'],'noise_unverified'
        else: a=None
    if a is None:
        money = m['ty'] in ('debit','credit') or m['amount'] or bool(MONEY.search(txt))
        a,how=['unmapped'],('money_no_payee' if money else 'none')
    if how not in ('words','none','money_no_payee','noise_unverified','noise_type') and a!=['noise']:
        extra=[x for x in word_areas(txt) if x in WORD_ONLY and x not in a]
        if extra: a=a+extra[:1]
    klass='offer' if (m['ty'] in OFFER_TYPES and not FACT.search(txt)) else 'fact'
    if a==['noise']: klass='noise'
    return a,how,klass
