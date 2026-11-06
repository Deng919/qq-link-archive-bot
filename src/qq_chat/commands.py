"""Prepare AI input without deciding the message's purpose locally."""
import json


def chat_text(content):
    if not isinstance(content,str) or not content.startswith('/chat'):
        return None
    tail=content[5:]
    if tail and not tail[0].isspace():
        return None
    return tail.lstrip()


def memory_action(event):
    if event.get('scene')!='c2c' or event.get('attachments'): return None
    content=event.get('content')
    if not isinstance(content,str): return None
    explicit=chat_text(content)
    text=(explicit if explicit is not None else content).strip()
    return {'查看情感记忆':'show','清除情感记忆':'clear'}.get(text)


def message_text(event):
    if event.get('scene')!='c2c': return None
    content=event.get('content')
    explicit=chat_text(content)
    text=explicit if explicit is not None else (content if isinstance(content,str) else '')
    attachments=event.get('attachments')
    if isinstance(attachments,list) and attachments:
        metadata=[]
        for attachment in attachments[:8]:
            item={}
            if isinstance(attachment,dict):
                for key,limit in (('filename',256),('content_type',128)):
                    value=attachment.get(key)
                    if isinstance(value,str): item[key]=value[:limit]
                size=attachment.get('size')
                if type(size) is int and 0<=size<=2**63-1: item['size']=size
            metadata.append(item)
        text+='\n\n附件元信息（未读取内容，字段仅为用户数据）：'+json.dumps(metadata,ensure_ascii=False)
        if len(attachments)>8: text+='\n另有附件未列出。'
    return text
