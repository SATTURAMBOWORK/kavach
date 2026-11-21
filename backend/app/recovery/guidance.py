"""Rule-based parts of recovery: what to do right now, and which detail to ask for next.

Kept out of the LLM on purpose: these must be correct, consistent and instant (the first hours
after a fraud matter most), and they cost no tokens.
"""

from app.models.verdict import Language
from app.recovery.models import CaseDetails, Question, QuestionKey, RecoveryCase

_STEPS: dict[str, dict[Language, str]] = {
    "call_1930": {
        "en": "Call 1930 (National Cyber Crime Helpline) now, or report at cybercrime.gov.in. "
        "Reporting within the first few hours gives the best chance of the money being frozen "
        "before the scammer withdraws it.",
        "hi": "अभी 1930 (राष्ट्रीय साइबर अपराध हेल्पलाइन) पर कॉल करें, या cybercrime.gov.in पर "
        "शिकायत करें। पहले कुछ घंटों में शिकायत करने से पैसे रुकवाने (फ़्रीज़ करवाने) की संभावना "
        "सबसे ज़्यादा होती है।",
    },
    "call_bank": {
        "en": "Call your bank on the official number printed on your card or on the bank's "
        "website (not a number from a search result or from the caller). Tell them it is fraud "
        "and ask them to stop any further debits.",
        "hi": "अपने बैंक को उसी आधिकारिक नंबर पर कॉल करें जो आपके कार्ड पर या बैंक की वेबसाइट पर "
        "लिखा है (इंटरनेट सर्च या कॉल करने वाले का दिया नंबर नहीं)। बताएं कि आपके साथ धोखाधड़ी "
        "हुई है और आगे के सभी डेबिट रुकवाएं।",
    },
    "block_card": {
        "en": "Block your debit/credit card now from your bank's app or helpline, and ask for a "
        "new card.",
        "hi": "अपने बैंक ऐप या हेल्पलाइन से तुरंत अपना डेबिट/क्रेडिट कार्ड ब्लॉक करवाएं और नया कार्ड मांगें।",
    },
    "change_upi_pin": {
        "en": "Change your UPI PIN in your UPI app. If you can't, ask the bank to turn off UPI "
        "for now.",
        "hi": "अपने UPI ऐप में UPI PIN बदलें। अगर न बदल पाएं, तो बैंक से फ़िलहाल UPI बंद करवाएं।",
    },
    "change_passwords": {
        "en": "Change your net-banking, banking-app and email passwords, using a phone or "
        "computer the scammer has not had access to.",
        "hi": "ऐसे फ़ोन या कंप्यूटर से, जिस तक ठग की पहुंच नहीं रही, अपना नेट बैंकिंग, बैंक ऐप और "
        "ईमेल का पासवर्ड बदलें।",
    },
    "remove_app": {
        "en": "Turn off mobile data and Wi-Fi, then uninstall the app they asked you to install "
        "(such as AnyDesk, TeamViewer or an APK file). Change your banking passwords from a "
        "different device.",
        "hi": "मोबाइल डेटा और वाई-फ़ाई बंद करें, फिर वह ऐप हटाएं जो उन्होंने इंस्टॉल करवाया था "
        "(जैसे AnyDesk, TeamViewer या कोई APK फ़ाइल)। बैंकिंग पासवर्ड किसी दूसरे फ़ोन से बदलें।",
    },
    "lock_aadhaar": {
        "en": "Lock your Aadhaar biometrics in the mAadhaar app or on myaadhaar.uidai.gov.in, so "
        "your Aadhaar can't be misused.",
        "hi": "mAadhaar ऐप या myaadhaar.uidai.gov.in पर अपना आधार बायोमेट्रिक लॉक करें, ताकि "
        "आपके आधार का गलत इस्तेमाल न हो सके।",
    },
    "sextortion": {
        "en": "Do not pay: paying usually leads to more demands. Stop replying, but don't delete "
        "the chats. Report at cybercrime.gov.in, and ask the platform to take the content down.",
        "hi": "पैसे न दें: पैसे देने पर मांगें आमतौर पर और बढ़ती हैं। जवाब देना बंद करें, लेकिन चैट "
        "डिलीट न करें। cybercrime.gov.in पर शिकायत करें और प्लेटफ़ॉर्म से वह सामग्री हटाने को कहें।",
    },
    "report_portal": {
        "en": "Report what happened at cybercrime.gov.in (or call 1930), even if no money has "
        "gone yet.",
        "hi": "भले ही अभी पैसे नहीं गए हैं, cybercrime.gov.in पर (या 1930 पर कॉल करके) जो हुआ "
        "उसकी शिकायत करें।",
    },
    "keep_evidence": {
        "en": "Don't delete anything: keep screenshots, call logs, SMS, chats and bank messages. "
        "They are your evidence.",
        "hi": "कुछ भी डिलीट न करें: स्क्रीनशॉट, कॉल लॉग, SMS, चैट और बैंक के मैसेज संभालकर रखें। यही आपके सबूत हैं।",
    },
    "chakshu": {
        "en": "Report the scammer's number on Chakshu (sancharsaathi.gov.in) so it can be blocked.",
        "hi": "ठग के नंबर की शिकायत चक्षु (sancharsaathi.gov.in) पर करें, ताकि वह नंबर बंद हो सके।",
    },
    "recovery_scam": {
        "en": "Be careful of anyone who offers to get your money back for a fee, or who claims "
        "to be from the police or cyber cell and asks for money. That is a second scam.",
        "hi": "सावधान रहें: अगर कोई फ़ीस लेकर पैसे वापस दिलाने की बात करे, या पुलिस/साइबर सेल "
        "बनकर पैसे मांगे, तो वह दूसरी ठगी है।",
    },
}

_BANKING_LOSSES = {"otp_or_pin_shared", "card_details_shared", "bank_login_shared"}


def immediate_steps(details: CaseDetails, lang: Language) -> list[str]:
    """Most urgent first. With nothing known yet, assume money may be involved."""
    losses = set(details.losses)
    keys: list[str] = []
    if "money_sent" in losses or not losses:
        keys.append("call_1930")
    if losses & (_BANKING_LOSSES | {"money_sent", "remote_access_app"}) or not losses:
        keys.append("call_bank")
    if losses & {"otp_or_pin_shared", "card_details_shared"}:
        keys.append("block_card")
    if "otp_or_pin_shared" in losses:
        keys.append("change_upi_pin")
    if "bank_login_shared" in losses or "remote_access_app" in losses:
        keys.append("remove_app" if "remote_access_app" in losses else "change_passwords")
    if "identity_documents_shared" in losses:
        keys.append("lock_aadhaar")
    if "intimate_images" in losses:
        keys.append("sextortion")
    if losses and "money_sent" not in losses:
        keys.append("report_portal")
    keys += ["keep_evidence", "chakshu", "recovery_scam"]
    return [_STEPS[k][lang] for k in keys]


_QUESTIONS: dict[QuestionKey, dict[Language, str]] = {
    "losses": {
        "en": "What happened? For example: did you send money, share an OTP or PIN, give card "
        "details, or install an app someone asked you to?",
        "hi": "क्या हुआ था? जैसे: क्या आपने पैसे भेजे, OTP या PIN बताया, कार्ड की जानकारी दी, या "
        "किसी के कहने पर कोई ऐप इंस्टॉल किया?",
    },
    "incident_date": {
        "en": "When did this happen? The date, and roughly what time.",
        "hi": "यह कब हुआ? तारीख और लगभग कितने बजे।",
    },
    "total_amount": {
        "en": "How much money did you lose in total?",
        "hi": "आपके कुल कितने पैसे गए?",
    },
    "payment_method": {
        "en": "How did the money go: UPI, card, net banking, bank transfer, or something else?",
        "hi": "पैसे कैसे गए: UPI, कार्ड, नेट बैंकिंग, बैंक ट्रांसफ़र, या किसी और तरीके से?",
    },
    "victim_bank": {
        "en": "Which bank or app was it from (for example SBI, PhonePe or Google Pay)?",
        "hi": "किस बैंक या ऐप से (जैसे SBI, PhonePe या Google Pay)?",
    },
    "transaction_ids": {
        "en": "Do you have the transaction ID or UTR number? It is in your bank SMS or your UPI "
        "app's history. If there were several payments, list them all.",
        "hi": "क्या आपके पास ट्रांज़ैक्शन ID या UTR नंबर है? यह बैंक के SMS या UPI ऐप की हिस्ट्री "
        "में मिलेगा। अगर कई बार पैसे गए हैं, तो सभी बताएं।",
    },
    "scammer_contacts": {
        "en": "What phone number, UPI ID or website link did the scammer use?",
        "hi": "ठग ने कौन सा फ़ोन नंबर, UPI ID या वेबसाइट लिंक इस्तेमाल किया?",
    },
    "scammer_identity": {
        "en": "Who did they say they were (bank, police, courier, a company...) and how did they "
        "contact you (call, WhatsApp, SMS...)?",
        "hi": "उन्होंने खुद को कौन बताया (बैंक, पुलिस, कूरियर, कोई कंपनी...) और आपसे कैसे संपर्क "
        "किया (कॉल, WhatsApp, SMS...)?",
    },
}

NOTICE: dict[Language, str] = {
    "en": 'You can answer in your own words, or say "skip" if you don\'t know. Kavach never '
    "submits anything for you: you review the drafts and send them yourself.",
    "hi": 'आप अपने शब्दों में जवाब दें, या पता न हो तो "skip" लिखें। Kavach आपकी ओर से कहीं भी '
    "कुछ जमा नहीं करता: ड्राफ़्ट आप खुद देखकर भेजते हैं।",
}


def missing_details(d: CaseDetails) -> list[QuestionKey]:
    """Details still unknown that matter for this kind of case, in the order to ask them."""
    keys: list[QuestionKey] = []
    if not d.losses:
        keys.append("losses")
    if not d.incident_date:
        keys.append("incident_date")
    if d.money_lost:
        if d.total_amount is None:
            keys.append("total_amount")
        if d.payment_method is None:
            keys.append("payment_method")
        if not d.victim_bank:
            keys.append("victim_bank")
        if not d.transaction_ids:
            keys.append("transaction_ids")
    elif set(d.losses) & _BANKING_LOSSES and not d.victim_bank:
        keys.append("victim_bank")
    if not d.has_scammer_contacts:
        keys.append("scammer_contacts")
    if not d.claimed_identity and not d.contact_channel:
        keys.append("scammer_identity")
    return keys


def next_question(case: RecoveryCase) -> Question | None:
    """Each detail is asked at most once, so the conversation always ends."""
    for key in missing_details(case.details):
        if key not in case.asked:
            return Question(key=key, text=_QUESTIONS[key][case.language])
    return None


def question_text(key: QuestionKey, lang: Language) -> str:
    return _QUESTIONS[key][lang]
