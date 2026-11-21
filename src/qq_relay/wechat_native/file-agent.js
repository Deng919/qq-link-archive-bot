/* Native local-file message construction trial, exact Weixin 4.2.0.53 only. */
'use strict';
const m=Process.getModuleByName('Weixin.dll'),b=m.base;
const retained=[];
let listener=null,state={armed:false,entered:false,finished:false},ownedMessage=null;
const native=(r,ret,args)=>new NativeFunction(b.add(r),ret,args,{abi:'win64',scheduling:'cooperative',exceptions:'steal'});
const allocate=native(0x776931c,'pointer',['size_t']);
const releaseShared=native(0x1dd0,'void',['pointer']);
const free=native(0x7769360,'void',['pointer','size_t']);
function releaseResult(result){
    // Caller 0x2c2be20 destroys shared_ptr at +0x28, then string at +8.
    releaseShared(result.add(0x28));
    const cap=result.add(0x20).readU64().toNumber();
    if(cap>15){
        let buffer=result.add(8).readPointer(),size=cap+1;
        if(size>=4096){const allocation=buffer.sub(8).readPointer();if(buffer.sub(allocation).toUInt32()-8>31)throw new Error('invalid_result_allocation');buffer=allocation;size=cap+0x28;}
        free(buffer,size);
    }
    state.resultDisposed=true;
}

function check(expected){
    if(Process.arch!=='x64'||!m.path.toLowerCase().endsWith('\\4.2.0.53\\weixin.dll'))throw new Error('unsupported_module');
    for(const e of expected){
        const actual=Array.from(new Uint8Array(b.add(e.rva).readByteArray(24)),x=>x.toString(16).padStart(2,'0')).join('');
        if(actual!==e.hex)throw new Error('function_bytes_changed');
    }
}
function assignEmpty(destination,value,wide){
    if(value.includes('\0')||!value.length)throw new Error('invalid_string');
    const length=wide?value.length:unescape(encodeURIComponent(value)).length;
    const limit=wide?7:15;
    if(length>1023)throw new Error('string_too_long');
    if(destination.add(16).readU64().toNumber()!==0||destination.add(24).readU64().toNumber()!==limit)throw new Error('unexpected_empty_string_layout');
    let buffer=destination;
    const capacity=length<=limit?limit:length;
    if(length>limit){buffer=allocate((capacity+1)*(wide?2:1));if(buffer.isNull())throw new Error('allocation_failed');destination.writePointer(buffer);}
    if(wide)buffer.writeUtf16String(value);else buffer.writeUtf8String(value);
    destination.add(16).writeU64(length);destination.add(24).writeU64(capacity);
    return {length,capacity,roundtrip:wide?buffer.readUtf16String(length):buffer.readUtf8String(length)};
}
rpc.exports={
    start(receiver,path,expected,submit){
        if(state.armed)throw new Error('one_attempt_only');
        check(expected);
        state.armed=true;Script.pin();
        listener=Interceptor.attach(b.add(0x462720),{onLeave(retval){
            if(state.entered||retval.isNull()||retval.readPointer().isNull())return;
            const appRoot=b.add(0xbb6b788).readPointer();
            const sendQueue=appRoot.add(0x310).readPointer();
            state.entered=true;listener.detach();listener=null;
            state.sendQueueMatched=retval.readPointer().equals(sendQueue);
            state.taskKind=retval.readPointer().add(0x388).readU32();
            let consumed=false,manager=null;
            try{
                const shared=Memory.alloc(16);shared.writeByteArray(new Uint8Array(16));retained.push(shared);
                native(0x2c2e100,'pointer',['pointer'])(shared);ownedMessage=shared;
                const message=shared.readPointer();
                state.receiver=assignEmpty(message.add(0xb0),receiver,false);
                state.path=assignEmpty(message.add(0x120),path,true);
                message.add(0x118).writeU64(uint64('0x600000031'));
                state.typeMatched=message.add(0x118).readU64().toString()==='25769803825';
                if(submit){
                    const root=b.add(0xbb6b788).readPointer();
                    const services=root.add(0x68).readPointer().add(0x28).readPointer();
                    manager=Memory.alloc(16);manager.writeByteArray(new Uint8Array(16));retained.push(manager);
                    native(0x7023d0,'pointer',['pointer','pointer'])(services,manager);
                    if(manager.readPointer().isNull())throw new Error('message_manager_unavailable');
                    const result=Memory.alloc(128);result.writeByteArray(new Uint8Array(128));retained.push(result);
                    // This by-value shared_ptr is consumed by 0x1760AC0.
                    consumed=true;
                    native(0x1760ac0,'pointer',['pointer','pointer','pointer','uint'])(manager.readPointer(),result,shared,0);
                    ownedMessage=null;
                    state.resultCode=result.readU32();state.resultDomain=result.add(4).readU32();
                    state.submitted=state.resultCode===0&&state.resultDomain===0;
                    releaseResult(result);
                }else{
                    releaseShared(shared);ownedMessage=null;
                    state.destroyed=true;
                }
                if(manager)releaseShared(manager);
                state.finished=true;
            }catch(e){
                state.errorType=e.type||'javascript';state.error=e.message;
                state.errorPc=e.context?e.context.pc.sub(b).toString():null;
                state.uncertainOwnership=consumed;
                if(ownedMessage&&!consumed){releaseShared(ownedMessage);ownedMessage=null;}
                state.finished=true;
            }
        }});
        return {armed:true};
    },
    status(){return state;},
    release(){
        if((state.entered&&!state.finished)||state.uncertainOwnership)throw new Error('still_in_use');
        if(listener){listener.detach();listener=null;}
        Script.unpin();return true;
    }
};
