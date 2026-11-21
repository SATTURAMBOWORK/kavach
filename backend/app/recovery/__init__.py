"""Recovery mode: guided help for someone who has already lost money or shared details.

    start -> (ask the next missing detail -> extract from the reply)* -> drafts -> user edits
    and approves -> PDF evidence pack

Everything that can be rule-based is: the immediate steps, which question to ask next, and the
complaint / bank-letter drafts are built in code from the extracted facts, so a legal-looking
document never contains a claim the user didn't make. The LLM is only used to read the user's
free-text answers into structured fields. Kavach never submits anything itself.
"""
