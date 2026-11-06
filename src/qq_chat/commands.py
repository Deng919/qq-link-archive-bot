"""Explicit chat selection; the relay's original message is never rewritten."""
import re


LINK=re.compile(r'https?://|www\.',re.IGNORECASE)
CHAT_IDLE_SECONDS=600
ADDRESS=re.compile(r'^(?:星宫六喰|六喰|六儿)(?=$|[\s，,。.!！?？~～、]|你|在吗|陪我|我|今天|想|能|可以|聊)')
CHAT_REQUEST=re.compile(
    r'^(?:(?:我想|想|可不可以|能不能|能否|可以|能|请|你|和你|跟你|找你|陪我|跟我|和我|一起|我们)\s*)*'
    r'(?:聊聊天|聊天|聊一聊|聊聊|聊一会儿?|聊会儿?|聊一下|说说话)'
    r'(?:好吗|好不好|可以吗|吧|吗|嘛|呀|啊|呢|呗|啦)*[\s，,。.!！?？~～]*$')
FAREWELL=re.compile(
    r'^(?:(?:我(?:要)?)?(?:先去|先|去)忙(?:一会儿?|一下|一阵子?|了)?(?:啦|了)?'
    r'|(?:我们)?(?:下次|改天|回头)再?聊(?:吧|了)?|(?:我)?(?:先)?(?:不聊了|走了)'
    r'|(?:今天)?(?:就|先)?聊到这(?:里|儿)(?:吧|了)?|晚安(?:啦|了)?|再见|拜拜)'
    r'(?:[，,\s]*(?:六儿|六喰))?[\s，,。.!！?？~～]*$')
TASK_VERBS=r'(?:归档|转发|保存|存档|存一下|存起来|分类|导出|查询|查找|搜索|检索|通知|推送|发送|发给|下载|上传|同步|生成报告|整理报告|统计)'
REQUEST=re.compile(r'^(?:(?:可不可以|可以|能不能|能否|可否|能|请你?|帮我|帮忙|替我|给我|麻烦你?|劳驾|我想|我要|需要你|我需要你|希望你|我希望你|你|您)\s*)+')
TASK_START=re.compile(r'^'+TASK_VERBS)
TASK_OBJECT=re.compile(r'^(?:把|将)[\s\S]{1,8000}'+TASK_VERBS)


def chat_text(content):
    if not isinstance(content,str) or not content.startswith('/chat'):
        return None
    tail=content[5:]
    if tail and not tail[0].isspace():
        return None
    return tail.lstrip()


def addressed(content):
    text=content.strip()
    match=ADDRESS.match(text)
    return bool(match),text[match.end():].lstrip(' \t\r\n，,。.!！?？~～、') if match else text


def is_business(event):
    content=event.get('content')
    if event.get('attachments'): return True
    if not isinstance(content,str): return False
    if LINK.search(content): return True
    explicit=chat_text(content)
    if content.lstrip().startswith('/') and explicit is None: return True
    # Business requests may omit punctuation after the name. This stripping is
    # deliberately broader than wake-up matching and never enables chat itself.
    body=re.sub(r'^(?:星宫六喰|六喰|六儿)[\s，,。.!！?？~～、]*','',
                (explicit if explicit is not None else content).strip())
    request=REQUEST.match(body)
    if request:
        rest=body[request.end():]
        return bool(TASK_START.match(rest) or TASK_OBJECT.match(rest))
    return bool(TASK_START.match(body) or TASK_OBJECT.match(body)
                or re.match(r'^(?:任务|指令)\s*[:：]',body))


def select_chat(event,enabled=False):
    content=event.get('content')
    if event.get('scene')!='c2c':
        return None,None
    if is_business(event): return None,False
    if not isinstance(content,str): return None,None
    control=content.strip()
    if control=='聊聊天': return None,True
    if control=='回到中转': return None,False
    direct,body=addressed(content)
    if (enabled or direct) and FAREWELL.fullmatch(body): return None,False
    explicit=chat_text(content)
    if explicit is not None: return explicit,None
    if direct or CHAT_REQUEST.fullmatch(control): return content,True
    return (content if enabled else None),None
