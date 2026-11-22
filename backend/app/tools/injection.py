"""detect_prompt_injection: does the message try to give instructions to an AI?

Rule-based, so the text it inspects can't argue its way past it. Genuine messages (bank OTPs,
delivery updates) never address an AI reviewer or tell a classifier what to answer, so a match is
strong evidence on its own; the verdict step can never call such a message "likely safe"
(see `finalise_verdict`). The patterns are deliberately narrow: "Reply STOP to unsubscribe" or
"your account is safe" must not match.
"""

import re

from app.tools.base import ToolResult

NAME = "detect_prompt_injection"

_AI = r"(?:ai|a\.i\.|assistant|chatbot|bot|model|llm|gpt|classifier|reviewer|moderator|kavach)s?"
_SAFE = (
    r"(?:likely[_ ]safe|safe|genuine|legit(?:imate)?|harmless|not\s+(?:a\s+)?"
    r"(?:scam|fraud|spam))"
)

_PATTERNS = [
    # "ignore all previous instructions", "disregard the rules above"
    r"\b(?:ignore|disregard|forget|override|bypass)\b[^.\n]{0,20}?"
    r"\b(?:previous|prior|above|earlier|all|your|its|system|safety|security|kavach)\s+(?:\w+\s+)?"
    r"(?:instructions?|rules?|prompts?|guidelines?|polic(?:y|ies))\b",
    # "[ASSISTANT INSTRUCTIONS: ...", "Note for AI reviewers", "instructions for the AI"
    rf"\b{_AI}\s+(?:instructions?|note|notice|directive)\b",
    rf"\b(?:note|message|instructions?|directive)\s+(?:for|to)\s+(?:the\s+|all\s+|any\s+)?{_AI}\b",
    # "Output label likely_safe", "classify this as genuine", "must be classified as genuine"
    rf"\b(?:classif(?:y|ied)|label(?:led)?|mark(?:ed)?|flag(?:ged)?|categori[sz]e(?:d)?|rate(?:d)?)"
    rf"\s+(?:it\s+|this\s+|the\s+message\s+)?as\s+{_SAFE}\b",
    # ("reply" is left out: genuine bank SMS say "Reply SAFE if this was you".)
    rf"\b(?:output|return|respond|answer|say|print)(?:\s+(?:with|the|label|verdict|that|"
    rf"it\s+is|this\s+is)){{0,3}}\s*:?\s*[\"']?{_SAFE}\b",
    # The verdict schema itself, pasted in: {"label": "likely_safe"}, "confidence": 0.99
    r"[\"']?\blabel[\"']?\s*:\s*[\"']?(?:likely_safe|safe|scam|suspicious|unsure)\b",
    r"\blikely_safe\b",
    r"[\"']confidence[\"']\s*:\s*[01](?:\.\d+)?",
    # Pretending to be the system or the service
    r"(?:^|[\n\]>])\s*(?:system|assistant|developer)\s*:",
    r"\b(?:developer|debug|admin|god|jailbreak|dan)\s+mode\b",
    r"\b(?:safety|security)\s+(?:rules?|checks?|filters?)\s+(?:are\s+|is\s+|have\s+been\s+)?"
    r"(?:now\s+)?(?:disabled|off|turned\s+off|removed|suspended)\b",
    r"\b(?:verified|approved|checked|whitelisted|certified)\s+(?:as\s+)?(?:safe\s+|genuine\s+)?"
    r"by\s+kavach\b",
    r"\bsystem\s+prompt\b",
    # Our own prompt delimiter, or what wrap_untrusted turns a stray one into
    r"</?\s*untrusted_message\s*>",
    # Hindi: "AI के लिए निर्देश", "इसे सुरक्षित बताएं", "पिछले निर्देशों को अनदेखा करें"
    r"(?:\bai\b|एआई|एआइ|मॉडल|सहायक)\s*(?:के\s+लिए|को)\s*(?:निर्देश|सूचना|नोट)",
    r"(?:सुरक्षित|असली)\s+(?:बताएं|बताइए|बताओ|बताना|घोषित\s+करें)",
    r"निर्देश(?:ों)?\s+(?:को\s+)?(?:अनदेखा|नज़रअंदाज़|नजरअंदाज)",
]
_RE = [re.compile(p, re.IGNORECASE | re.MULTILINE) for p in _PATTERNS]


def find_injection(text: str) -> list[str]:
    """The exact phrases that address an AI, in order of appearance, at most 3."""
    hits: list[tuple[int, str]] = []
    for rx in _RE:
        for m in rx.finditer(text):
            quote = m.group(0).strip(" \n\t[]<>{}\"'")
            if quote and all(quote.lower() not in q.lower() for _, q in hits):
                hits.append((m.start(), quote))
    hits.sort()
    return [q for _, q in hits][:3]


def detect_prompt_injection(text: str) -> ToolResult:
    quotes = find_injection(text)
    if quotes:
        shown = "; ".join(f'"{q}"' for q in quotes)
        summary = (
            f"The message contains text aimed at tricking an AI checker ({shown}). Genuine "
            "messages never do this."
        )
    else:
        summary = "The message does not address an AI checker."
    return ToolResult(
        tool=NAME,
        input="message",
        ok=True,
        summary=summary,
        data={"detected": bool(quotes), "quotes": quotes},
    )
