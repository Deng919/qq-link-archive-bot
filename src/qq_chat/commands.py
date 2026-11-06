"""Explicit chat selection; the relay's original message is never rewritten."""
import re


LINK=re.compile(r'https?://|www\.',re.IGNORECASE)


def chat_text(content):
    if not isinstance(content,str) or not content.startswith('/chat'):
        return None
    tail=content[5:]
    if tail and not tail[0].isspace():
        return None
    return tail.lstrip()


def select_chat(event,enabled=False):
    content=event.get('content')
    if event.get('scene')!='c2c' or event.get('attachments') or not isinstance(content,str):
        return None,None
    control=content.strip()
    if control=='聊聊天': return None,True
    if control=='回到中转': return None,False
    if LINK.search(content): return None,None
    explicit=chat_text(content)
    if explicit is not None: return explicit,None
    if content.lstrip().startswith('/'): return None,None
    return (content if enabled else None),None
