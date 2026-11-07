import pytest
import asyncio
import base64

from test_chat_worker import harness,message,until


@pytest.mark.parametrize('content,want',[
    ('生成一张雨夜里撑伞的猫', '雨夜里撑伞的猫'),
    ('画一个赛博朋克风格的头像', '赛博朋克风格的头像'),
    ('帮我做张桌面壁纸：雪山和湖', '桌面壁纸：雪山和湖'),
    ('/image 一只在月球喝茶的兔子', '一只在月球喝茶的兔子'),
    ('帮我做个头像：蓝色的小猫', '头像：蓝色的小猫'),
    ('你给我画一只猫', '猫'),
    ('给我画一只猫', '猫'),
    ('你帮我画一只猫', '猫'),
    ('请你给我画一只猫', '猫'),
    ('请画一只猫', '猫'),
    ('你画一只猫', '猫'),
])
def test_explicit_image_requests_extract_prompt(content,want):
    from qq_chat.commands import image_prompt
    assert image_prompt(message(content=content))==want


@pytest.mark.parametrize('content',[
    '这张图片是什么意思', '我喜欢图片里的颜色', '帮我找一张图片',
    '/image', '/image   ', '生成图片',
    '生成一个报告', '做一个计划', '制作一套复习计划', '画个重点',
    '生成一个关于图像分类的报告', '做一个包含图片的复习计划',
    '你给我生成一个关于图像分类的报告', '请你帮我做一个包含图片的复习计划',
    '你会画一只猫吗', '你给我画的猫很可爱', '请不要画一只猫',
])
def test_ambiguous_or_empty_image_requests_do_not_call_image_api(content):
    from qq_chat.commands import image_prompt
    assert image_prompt(message(content=content)) is None


def test_image_request_with_attachment_stays_normal_message():
    from qq_chat.commands import image_prompt
    event=message(content='生成一张头像')
    event['attachments']=[{'filename':'reference.png'}]
    assert image_prompt(event) is None


def test_image_result_rejects_malformed_or_private_urls_and_bad_bytes():
    async def run():
        from qq_chat.worker import image_payload,ChatProblem
        for item in ({'url':'https://[bad'}, {'url':'https://127.0.0.1/x'},
                     {'b64_json':base64.b64encode(b'not-an-image').decode()}):
            with pytest.raises(ChatProblem): await image_payload({'data':[item]},9999999999)
    asyncio.run(run())


def test_image_result_accepts_valid_data_url():
    async def run():
        from qq_chat.worker import image_payload
        raw=b'\x89PNG\r\n\x1a\nvalid'
        result=await image_payload({'data':[{'url':'data:image/png;base64,'+base64.b64encode(raw).decode()}]},9999999999)
        assert result==(raw,'image/png')
    asyncio.run(run())


def test_image_prompt_is_bounded():
    from qq_chat.commands import image_prompt
    result=image_prompt(message(content='生成一张'+'x'*9000))
    assert result is None


@pytest.mark.parametrize('content',['生成一张雨夜里的猫','你给我画一只猫'])
def test_image_request_generates_once_uploads_and_sends_file(tmp_path,content):
    async def run():
        async with harness(tmp_path) as (s,w,notices,task):
            s.events.append(message(101,content))
            await until(lambda:w.state.cursor==101)
            assert len(s.image_calls)==1
            assert s.image_calls[0]['model']=='gpt-image-2.5'
            assert len(s.uploads)==1 and s.uploads[0][2].startswith(b'\x89PNG')
            assert len(s.posts)==1 and s.posts[0][1]=={
                'type':'file','mode':'proactive','target':'alice','file_id':'generated-file-1','stream_id':'source-a'}
            assert not list((tmp_path/'generated-images').glob('*'))
            assert not s.ai_calls and w.state.history(message())==[]
    asyncio.run(run())


def test_image_lost_send_receipt_reuses_uploaded_file_without_regeneration(tmp_path):
    async def run():
        async with harness(tmp_path) as (s,w,notices,task):
            s.drop_post=True; s.events.append(message(101,'/image 一只兔子'))
            await until(lambda:w.state.cursor==101,seconds=8)
            assert len(s.image_calls)==1 and len(s.uploads)==1
            assert len(s.posts)==2 and s.posts[0]==s.posts[1]
    asyncio.run(run())


def test_saved_media_candidate_survives_restart_before_body_is_built(tmp_path):
    from qq_chat.state import ChatState
    s=ChatState(tmp_path/'chat.sqlite'); s.initialize('http://127.0.0.1:17860',100,'source-a')
    event=message(101,'生成一张猫')
    s.prepare(event); s.set_media_path(101,'D:/Cache/generated-image.webp','generated.webp','image/webp'); s.set_media_candidate(101,'file-1','generated.webp','image/webp')
    restarted=ChatState(tmp_path/'chat.sqlite')
    assert restarted.pending()['event']['chat_media']=='image-v1'
    assert restarted.pending()['media_path']=='D:/Cache/generated-image.webp'
    assert restarted.pending()['media_filename']=='generated.webp' and restarted.pending()['media_mime']=='image/webp'
    restarted.set_file_answer(101,'file-1','generated.webp','image/webp')
    assert restarted.pending()['body']=={'type':'file','mode':'proactive','target':'alice','file_id':'file-1','stream_id':'source-a'}


def test_interrupted_generation_is_marked_started_to_avoid_duplicate_generation(tmp_path):
    from qq_chat.state import ChatState
    s=ChatState(tmp_path/'chat.sqlite'); s.initialize('http://127.0.0.1:17860',100,'source-a')
    s.prepare(message(101,'生成一张猫')); s.set_media_started(101)
    restarted=ChatState(tmp_path/'chat.sqlite')
    assert restarted.pending()['event']['chat_media']=='image-v1'
    assert restarted.pending()['media_started']=='1'


def test_media_cache_cleanup_keeps_pending_candidate_only(tmp_path):
    from qq_chat.state import ChatState
    s=ChatState(tmp_path/'chat.sqlite'); s.initialize('http://127.0.0.1:17860',100,'source-a')
    directory=tmp_path/'generated-images'; directory.mkdir()
    keep=directory/'pending.png'; keep.write_bytes(b'pending')
    stale=directory/'old.png'; stale.write_bytes(b'old')
    s.prepare(message(101,'生成一张猫')); s.set_media_path(101,keep,'pending.png','image/png')
    s.cleanup_media_cache()
    assert keep.exists() and not stale.exists()


def test_invalid_image_result_fails_and_next_text_message_continues(tmp_path):
    async def run():
        async with harness(tmp_path) as (s,w,notices,task):
            s.image_status=502; s.events.append(message(101,'画一只猫'))
            await until(lambda:w.state.cursor==101)
            assert len(s.image_calls)==1 and not s.posts
            s.answer='文字回复'; s.events.append(message(102,'继续聊'))
            await until(lambda:w.state.cursor==102)
            assert len(s.ai_calls)==1 and s.posts[-1][1]['content']=='文字回复'
    asyncio.run(run())


@pytest.mark.parametrize('fault',['generation-disconnected','invalid-json','oversized-json',
                                  'upload-http','upload-disconnected','invalid-upload'])
def test_image_failure_does_not_pause_text_or_regenerate(tmp_path,fault):
    async def run():
        async with harness(tmp_path) as (s,w,notices,task):
            if fault=='generation-disconnected': s.drop_image=True
            elif fault=='invalid-json': s.image_raw='[malformed'
            elif fault=='oversized-json': s.image_raw='x'*(32*1024*1024+1)
            elif fault=='upload-http': s.upload_status=500
            elif fault=='upload-disconnected': s.drop_upload=True
            else: s.bad_upload=True
            s.events.append(message(101,'画一只猫'))
            await until(lambda:w.state.cursor==101 or task.done(),seconds=10)
            assert not task.done() and w.state.stats()['failed']==1
            assert len(s.image_calls)==1 and len(s.uploads)<=1 and not s.posts
            assert not list((tmp_path/'generated-images').glob('*'))
            s.events.append(message(102,'继续聊天'))
            await until(lambda:w.state.cursor==102)
            assert len(s.ai_calls)==1 and s.posts[-1][1]['type']=='text'
    asyncio.run(run())


def test_interrupted_generation_is_not_called_again_on_restart(tmp_path):
    def seed(s,w):
        w.state.initialize(w.settings.relay_url,100,s.stream_id)
        w.state.prepare(message(101,'画一只猫')); w.state.set_media_started(101)
    async def run():
        async with harness(tmp_path,seed=seed) as (s,w,notices,task):
            await until(lambda:w.state.cursor==101)
            assert not s.image_calls and not s.uploads and not s.posts
            assert w.state.stats()['failed']==1
    asyncio.run(run())


@pytest.mark.parametrize('submitted',[False,True])
def test_saved_image_recovery_reuses_file_id_or_queries_existing_request(tmp_path,submitted):
    def seed(s,w):
        w.state.initialize(w.settings.relay_url,100,s.stream_id)
        w.state.prepare(message(101,'画一只猫'))
        w.state.set_media_candidate(101,'saved-file','generated.png','image/png')
        if submitted:
            w.state.set_file_answer(101,'saved-file')
            w.state.set_request(101,'request-101')
            s.outgoing['accepted']={'request_id':'request-101','state':'sent'}
    async def run():
        async with harness(tmp_path,seed=seed) as (s,w,notices,task):
            await until(lambda:w.state.cursor==101)
            assert not s.image_calls and not s.uploads
            assert len(s.posts)==(0 if submitted else 1)
            if not submitted: assert s.posts[0][1]['file_id']=='saved-file'
            assert w.state.stats()['sent']==1 and w.state.history(message())==[]
    asyncio.run(run())


def test_cached_webp_recovers_bytes_mime_and_filename_without_generation(tmp_path):
    raw=b'RIFF\x10\x00\x00\x00WEBPfake'
    def seed(s,w):
        w.state.initialize(w.settings.relay_url,100,s.stream_id)
        w.state.prepare(message(101,'画一只猫')); w.state.set_media_started(101)
        folder=tmp_path/'generated-images'; folder.mkdir()
        path=folder/'101-webp'; path.write_bytes(raw)
        w.state.set_media_path(101,path,'generated.webp','image/webp')
    async def run():
        async with harness(tmp_path,seed=seed) as (s,w,notices,task):
            await until(lambda:w.state.cursor==101)
            assert not s.image_calls and s.uploads==[('generated.webp','image/webp',raw)]
            assert s.posts[0][1]['type']=='file' and not list((tmp_path/'generated-images').glob('*'))
    asyncio.run(run())


def test_expired_image_is_never_generated_and_next_text_continues(tmp_path):
    async def run():
        async with harness(tmp_path) as (s,w,notices,task):
            s.events.extend([message(101,'画一只猫',age=300),message(102,'继续聊天')])
            await until(lambda:w.state.cursor==102)
            assert not s.image_calls and not s.uploads and len(s.ai_calls)==1
            assert w.state.stats()['skipped']==1
    asyncio.run(run())


def test_base64_jpeg_uses_its_actual_mime():
    async def run():
        from qq_chat.worker import image_payload
        raw=b'\xff\xd8\xfffake'
        result=await image_payload({'data':[{'b64_json':base64.b64encode(raw).decode()}]},9999999999)
        assert result==(raw,'image/jpeg')
    asyncio.run(run())
