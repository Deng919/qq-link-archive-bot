"""Async HTTP-only chat consumer. No QQ SDK or transport internals."""
import asyncio
from datetime import datetime
import json
import time

import httpx

from .state import ChatState
from .commands import chat_text,is_business


class ChatProblem(RuntimeError):
    def __init__(self,code,*,pause=False,details=None):
        super().__init__(code); self.code=code; self.pause=pause; self.details=details or {}


async def request_json(client,method,path,*,label,deadline=None,**kwargs):
    """Bounded response, retry budget and safe errors; no response body in logs."""
    for attempt in range(3):
        remaining=deadline-time.time() if deadline else 90
        if remaining<=0: raise ChatProblem('reply_expired')
        try:
            async with asyncio.timeout(min(remaining,90)), client.stream(method,path,timeout=min(remaining,90),**kwargs) as response:
                data=bytearray()
                async for block in response.aiter_bytes():
                    data.extend(block)
                    if len(data)>1024*1024: raise ChatProblem(label+'_response_too_large',pause=True)
                try: result=json.loads(data)
                except (ValueError,UnicodeError): result=None
                code=response.status_code
                if code in (408,429) or code>=500:
                    if attempt<2:
                        await asyncio.sleep(min(2**attempt,max(0,remaining)))
                        continue
                    raise ChatProblem(label+'_http_'+str(code),pause=label=='relay')
                if not 200<=code<300:
                    safe_details={}
                    if isinstance(result,dict):
                        safe_details={k:result[k] for k in ('oldest_cursor','latest_cursor') if type(result.get(k)) is int}
                    if label=='relay' and code==403 and isinstance(result,dict) and result.get('error')=='target_not_allowed':
                        raise ChatProblem('relay_target_not_allowed')
                    if label=='relay' and code==409 and isinstance(result,dict) and result.get('error')=='idempotency_conflict':
                        raise ChatProblem('relay_idempotency_conflict',pause=True)
                    if label=='relay' and code==409 and isinstance(result,dict) and result.get('error')=='relay_stream_changed':
                        raise ChatProblem('relay_stream_changed',pause=True)
                    raise ChatProblem(label+'_http_'+str(code),pause=code in (401,403) or code<400 or (label=='ai' and code in (400,404)),details=safe_details)
                if not isinstance(result,dict): raise ChatProblem(label+'_invalid_response',pause=True)
                return result
        except (httpx.RequestError,TimeoutError):
            if attempt==2: raise ChatProblem(label+'_network_unavailable',pause=label=='relay') from None
            await asyncio.sleep(min(2**attempt,max(0,remaining)))


def client(url,key):
    return httpx.AsyncClient(base_url=url.rstrip('/')+'/',headers={'Authorization':'Bearer '+key},
                             trust_env=False,follow_redirects=False,timeout=90)


class ChatWorker:
    def __init__(self,settings,emit):
        settings.validate()
        self.settings,self.emit=settings,emit
        self.state=ChatState(settings.data_dir/'chat.sqlite')
        self.reply_seconds=240

    def notify_stats(self): self.emit('stats',self.state.stats())

    async def run(self):
        try:
            async with client(self.settings.relay_url,self.settings.relay_key) as relay, client(self.settings.ai_url,self.settings.ai_key) as ai:
                status=await request_json(relay,'GET','v1/status',label='relay')
                latest=status.get('latest_cursor')
                if type(latest) is not int or latest<0: raise ChatProblem('relay_invalid_status',pause=True)
                stream_id=status.get('stream_id')
                if not isinstance(stream_id,str) or not stream_id:
                    raise ChatProblem('relay_update_required',pause=True)
                self.state.initialize(self.settings.relay_url,latest,stream_id)
                if self.state.cursor>latest: raise ChatProblem('relay_source_reset_use_new_data_directory',pause=True)
                while True:
                    status=await request_json(relay,'GET','v1/status',label='relay')
                    if status.get('stream_id')!=stream_id: raise ChatProblem('relay_stream_changed',pause=True)
                    self.emit('qq',status.get('qq','unknown'))
                    if status.get('recovery_gap'): self.emit('log','中转报告网关恢复缺口')
                    if status.get('qq')!='online':
                        self.emit('state','waiting_qq'); await asyncio.sleep(2); continue
                    budget=status.get('reply_seconds',240)
                    if type(budget) is not int or not 1<=budget<=3600: raise ChatProblem('relay_invalid_status',pause=True)
                    self.reply_seconds=budget
                    self.emit('state','listening'); self.notify_stats()
                    if self.state.pending():
                        await self.process(relay,ai)
                        continue
                    try:
                        batch=await request_json(relay,'GET','v1/events',label='relay',params={
                            'after':self.state.cursor,'limit':100,'wait':25})
                    except ChatProblem as exc:
                        floor=exc.details.get('oldest_cursor')
                        if exc.code=='relay_http_410' and type(floor) is int and floor>=self.state.cursor:
                            self.emit('log','读取位置已过期，记录缺口并从最早可读位置继续')
                            self.state.advance_gap(floor); continue
                        raise
                    events=batch.get('events')
                    if not isinstance(events,list): raise ChatProblem('relay_invalid_events',pause=True)
                    for event in events:
                        if (not isinstance(event,dict) or type(event.get('event_id')) is not int
                                or event['event_id']<=self.state.cursor):
                            raise ChatProblem('relay_invalid_event_id',pause=True)
                        self.state.prepare(event)
                        await self.process(relay,ai)
        except ChatProblem as exc:
            self.emit('error',exc.code); self.emit('state','paused')
            return False
        except ValueError as exc:
            # Only local validation messages, never include HTTP or provider bodies.
            self.emit('error',str(exc)); self.emit('state','paused')
            return False
        finally: self.notify_stats()

    def expiry(self,event):
        received=event.get('received_at')
        if not isinstance(received,(int,float)): raise ChatProblem('relay_invalid_timestamp',pause=True)
        stamp=event.get('timestamp')
        if isinstance(stamp,str):
            try: received=min(received,datetime.fromisoformat(stamp.replace('Z','+00:00')).timestamp())
            except (ValueError,OverflowError): pass
        return received+self.reply_seconds

    async def process(self,relay,ai):
        row=self.state.pending(); event=row['event']; eid=row['eid']
        text=event.get('chat_input',chat_text(event.get('content')))
        mode=event.get('chat_mode')
        try:
            if event.get('chat_receipt'):
                expiry=self.expiry(event)
                if row['body'] is None:
                    if expiry<=time.time(): self.state.finish(eid,'skipped','receipt_expired'); return
                    content=event.get('content','')
                    notice=('六儿在。可以直接说“陪我聊天”，或者在 /chat 后写上想说的话。'
                            if isinstance(content,str) and content.strip()=='/chat'
                            else '收到，信息已保存在中转，供业务模块读取。')
                    self.state.set_answer(eid,notice); row=self.state.pending()
            elif event.get('chat_silent') or is_business(event):
                if not row['request_id']:
                    self.state.finish(eid,'unknown' if row['body'] else 'skipped','business_message'); return
                # Safety rule also covers old selections. Only query a request
                # already submitted before the upgrade, never generate/re-POST.
                text=None; mode=None
            if event.get('chat_receipt'):
                pass  # Local receipt is already persisted; use normal send/recovery below.
            elif type(mode) is bool and not text:
                expiry=self.expiry(event)
                if row['body'] is None:
                    if expiry<=time.time(): self.state.finish(eid,'skipped','control_expired'); return
                    notice=('六儿在。接下来直接说就好，先忙了或下次再聊时告诉六儿便好。链接和任务仍保持中转。'
                            if mode else '已回到中转模式。后续文字、链接和文件保持原样，供业务模块读取。')
                    self.state.set_answer(eid,notice); row=self.state.pending()
            elif not text or not text.strip() or event.get('scene')!='c2c':
                if not row['request_id']:
                    # Old versions may have saved an automatic answer before a
                    # lost POST receipt. Do not submit it again in command mode.
                    self.state.finish(eid,'unknown' if row['body'] else 'skipped',
                                      'legacy_auto_reply_not_resubmitted' if row['body'] else 'not_chat_command')
                    return
                # Already accepted sends are only queried; no AI or new POST.
                expiry=time.time()
            else:
                expiry=self.expiry(event)
            if row['body'] is None:
                if expiry<=time.time(): self.state.finish(eid,'skipped','reply_expired'); return
                if len(text)>8000: self.state.finish(eid,'failed','input_too_long'); return
                self.emit('state','generating')
                messages=[{'role':'system','content':self.settings.system_prompt}]+self.state.history(event)+[{'role':'user','content':text}]
                result=await request_json(ai,'POST','chat/completions',label='ai',deadline=expiry,
                                          json={'model':self.settings.model,'messages':messages,'max_tokens':2048})
                try: answer=result['choices'][0]['message']['content']
                except (KeyError,IndexError,TypeError): raise ChatProblem('ai_invalid_answer') from None
                if not isinstance(answer,str) or not answer.strip(): raise ChatProblem('ai_empty_answer')
                if len(answer.encode('utf-8'))>16000: raise ChatProblem('ai_answer_too_long')
                self.state.set_answer(eid,answer); row=self.state.pending()
            self.emit('state','sending')
            # A saved answer may already have been accepted before a crash. Retry
            # exactly that body/key even after expiry so the relay can return it.
            deadline=max(expiry,time.time()+5)
            if row['request_id']:
                result=await request_json(relay,'GET','v1/messages/'+row['request_id'],label='relay',deadline=deadline)
            else:
                result=await request_json(relay,'POST','v1/messages',label='relay',deadline=deadline,
                                          headers={'Idempotency-Key':row['key']},json=row['body'])
                if not isinstance(result.get('request_id'),str): raise ChatProblem('relay_invalid_send_receipt',pause=True)
                self.state.set_request(eid,result['request_id'])
            while result.get('state') in ('queued','sending'):
                if time.time()>=deadline:
                    # Keep pending with known request_id, instead of pretending failure.
                    raise ChatProblem('relay_delivery_pending_restart_to_check',pause=True)
                await asyncio.sleep(.2)
                result=await request_json(relay,'GET','v1/messages/'+result['request_id'],label='relay',deadline=deadline)
            state=result.get('state')
            if state not in ('sent','failed','unknown'): raise ChatProblem('relay_invalid_send_state',pause=True)
            self.state.finish(eid,state,'delivery_'+state if state!='sent' else '')
            if state!='sent': self.emit('log','回复未成功：'+state)
        except ChatProblem as exc:
            if exc.pause: raise
            # A timeout while querying an accepted message is still uncertain.
            current=self.state.pending()
            if exc.code=='reply_expired' and current and current['request_id']:
                raise ChatProblem('relay_delivery_pending_restart_to_check',pause=True) from None
            self.state.finish(eid,'failed',exc.code); self.emit('log',exc.code)
        finally: self.notify_stats()


async def check_relay(settings):
    settings.validate()
    async with client(settings.relay_url,settings.relay_key) as relay:
        result=await request_json(relay,'GET','v1/status',label='relay')
        if not isinstance(result.get('stream_id'),str) or not result['stream_id']:
            raise ChatProblem('relay_update_required',pause=True)
        return '中转连接成功，QQ：'+str(result.get('qq','unknown'))


async def check_ai(settings):
    settings.validate()
    async with client(settings.ai_url,settings.ai_key) as ai:
        result=await request_json(ai,'POST','chat/completions',label='ai',deadline=time.time()+60,
                                  json={'model':settings.model,'messages':[{'role':'user','content':'Reply OK.'}],'max_tokens':32})
        try: answer=result['choices'][0]['message']['content']
        except (KeyError,IndexError,TypeError): raise ChatProblem('ai_invalid_answer') from None
        if not isinstance(answer,str) or not answer.strip(): raise ChatProblem('ai_empty_answer')
        return 'Cockpit 连接成功，模型可生成文字'
