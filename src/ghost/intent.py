"""Request-intent gate: does the request text authorize deletion?

Deterministic multilingual rules decide; an optional LLM (see llm.py) is consulted only when the
rules are not confident (positive and negative signals both present, or neither present).
"""
import re

POSITIVE = [
    r'\bdelet', r'\berase', r'\berasure', r'\bremov', r'\bgone\b', r'\bpurge',
    r'\bclose (?:my|this|the) account', r'\bclosed? (?:it|the account)', r'account[- ]deletion',
    r'\bforget me', r'\bwipe',
    r'exclus[ãa]o', r'excluir', r'apagar',                        # pt
    r'eliminaci[óo]n', r'eliminar', r'borrar', r'suprimir',       # es
    r'suppression', r'supprimer', r'effacer',                     # fr
    r'löschung', r'löschen',                                       # de
    r'삭제', r'탈퇴',                                                # ko
    r'削除', r'退会', r'抹消',                                       # ja
    r'删除', r'注销',                                                # zh
]
NEGATIVE = [
    r'not (?:asking|requesting) (?:for )?(?:deletion|to (?:delete|erase|close))', r'not a request to (?:erase|delete)',
    r"(?:do not|don't|dont) (?:delete|close|erase|remove)", r'leave (?:the|my) (?:account|profile)',
    r'keep (?:the|my) account', r'continue using', r'still (?:need|use|want)',
    r'marketing (?:lists? )?only', r'\bonly\b.*marketing', r'stop the promotional',
    r'misspell', r'out of date', r'change the email', r'reset(?:ting)? the login',
    r'(?:send|need|get|give) (?:me )?a copy of', r'download my', r'portable format', r'what personal information',
    r'no (?:quiero|deseo) (?:eliminar|borrar)', r'ne (?:pas|veux pas) supprimer', r'não (?:quero )?excluir',
]


def rule_intent(text):
    t = text.lower()
    pos = sum(bool(re.search(p, t)) for p in POSITIVE)
    neg = sum(bool(re.search(p, t)) for p in NEGATIVE)
    if neg and not pos:
        return False, 'high'
    if pos and not neg:
        return True, 'high'
    if neg and pos:
        return False, 'low'      # explicit refusal language usually wins ("not asking for deletion")
    return False, 'low'


def make_intent_fn(model_votes=None):
    """Rules decide; when they are not confident, a model vote (if any) breaks the tie."""
    model_votes = model_votes or {}

    def fn(text):
        ok, conf = rule_intent(text)
        if conf == 'low' and model_votes.get(text) is not None:
            return model_votes[text]
        return ok
    return fn
