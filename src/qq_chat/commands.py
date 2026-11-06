"""Explicit chat selection; the relay's original message is never rewritten."""


def chat_text(content):
    if not isinstance(content,str) or not content.startswith('/chat'):
        return None
    tail=content[5:]
    if tail and not tail[0].isspace():
        return None
    return tail.lstrip()
