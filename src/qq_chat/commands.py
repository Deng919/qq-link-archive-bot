"""Prepare AI input without deciding the message's purpose locally."""
import json
import re


def chat_control(event):
    if (event.get('platform') not in ('wechat','qq_personal') or event.get('scene')!='c2c'
            or event.get('attachments')): return None
    content=event.get('content')
    if not isinstance(content,str): return None
    raw=event.get('raw')
    if not isinstance(raw,dict): return None
    if event['platform']=='wechat':
        if type(raw.get('type')) is not int or raw['type']!=1: return None
    else:
        segments=raw.get('message')
        if not isinstance(segments,list) or not segments: return None
        if any(not isinstance(s,dict) or s.get('type')!='text'
               or not isinstance(s.get('data'),dict) or not isinstance(s['data'].get('text'),str) for s in segments): return None
        if ''.join(s['data']['text'] for s in segments)!=content: return None
    return {'开启聊天':'open','关闭聊天':'close'}.get(content.strip())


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


IMAGE_PREFIX=re.compile(r'^(?:(?P<command>/image)\s+|(?:请\s*)?(?:你\s*)?(?:(?:帮我|给我)\s*)?(?P<verb>生成|画|制作|做)\s*(?P<quantity>一张|一幅|一个|一只|一名|一位|一条|一座|一间|一栋|一套|一组|个|张|幅)\s*)',re.IGNORECASE)
IMAGE_SUBJECT=re.compile(r'(?:图片|图像|插画|头像|壁纸|海报|封面|图标|表情包|照片|logo)$',re.IGNORECASE)


def image_prompt(event):
    if event.get('scene')!='c2c' or event.get('attachments'): return None
    content=event.get('content')
    if not isinstance(content,str): return None
    match=IMAGE_PREFIX.match(content.strip())
    if not match: return None
    prompt=content.strip()[match.end():].strip(' \t\r\n，,。:：')
    if not prompt or len(prompt)>8000: return None
    if not match.group('command'):
        if prompt.startswith('重点'): return None
        subject=re.split(r'[：:，,。.!！?？]',prompt,maxsplit=1)[0].rstrip()
        if (match.group('verb')!='画' and match.group('quantity') not in ('一张','一幅','张','幅')
                and not IMAGE_SUBJECT.search(subject)): return None
    return prompt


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
