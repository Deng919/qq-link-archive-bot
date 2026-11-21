/* Weixin 4.2.0.53 only. Temporary compatibility experiment, not a generic hook. */
'use strict';
const held = [];
let active = null;
let listener = null;
let callbackHolder = null;
let callbackObject = null;
const moduleInfo = Process.getModuleByName('Weixin.dll');

function makeString(value) {
    if (typeof value !== 'string' || value.includes('\0')) throw new Error('invalid_string');
    const bytes = Array.from(unescape(encodeURIComponent(value)), c => c.charCodeAt(0));
    if (!bytes.length || bytes.length > 4095) throw new Error('invalid_length');
    const object = Memory.alloc(32);
    object.writeByteArray(new Uint8Array(32));
    const capacity = bytes.length < 16 ? 15 : bytes.length;
    let buffer = object;
    if (bytes.length >= 16) {
        buffer = Memory.alloc(capacity + 1);
        object.writePointer(buffer);
        held.push(buffer);
    }
    buffer.writeByteArray(bytes.concat(0));
    object.add(16).writeU64(bytes.length);
    object.add(24).writeU64(capacity);
    held.push(object);
    return {object, buffer, value:buffer.readUtf8String(bytes.length), length:bytes.length,
        capacity, allocated:bytes.length < 16 ? 32 : capacity+1};
}

function summary(s) {
    return {value:s.value,length:s.length,capacity:s.capacity,allocated:s.allocated};
}

function checkCode(expected) {
    if (Process.arch !== 'x64') throw new Error('unsupported_architecture');
    if (!moduleInfo.path.toLowerCase().endsWith('\\4.2.0.53\\weixin.dll')) throw new Error('unsupported_path');
    for (const e of expected) {
        const actual=Array.from(new Uint8Array(moduleInfo.base.add(e.rva).readByteArray(24)),b=>b.toString(16).padStart(2,'0')).join('');
        if (actual !== e.hex) throw new Error('function_bytes_changed');
    }
}

rpc.exports = {
    prepare(receiver,text) {
        return {receiver:summary(makeString(receiver)),text:summary(makeString(text))};
    },
    check:checkCode,
    status() {
        return active ? {...active,holderOwned:!callbackHolder.readPointer().isNull(),callbackReferences:callbackObject.readU32()} : {entered:false};
    },
    cancel() {
        if(!active || active.entered)throw new Error('already_entered');
        if(listener){listener.detach();listener=null;}
        active.cancelled=true;active.disposed=true;
        return true;
    },
    sendText(receiver,text,expected) {
        if (active) throw new Error('one_attempt_only');
        checkCode(expected);
        const recipient=makeString(receiver), content=makeString(text), trace=makeString('local-api-test');
        const pair=Memory.alloc(64);
        Memory.copy(pair,recipient.object,32);
        Memory.copy(pair.add(32),content.object,32);
        active={entered:false,callback:false,ok:false,disposed:false,nativeError:false};
        // Ref-counted callback: uint32 ref at +0, invoke at +8, dispose at +16.
        // Native code transfers this holder; custom dispose keeps Memory.alloc ownership in JS.
        const callback=Memory.alloc(24);
        callback.writeByteArray(new Uint8Array(24));
        callback.writeU32(1);
        const invoke=new NativeCallback((self,result)=>{
            active.callback=true;
            active.ok=result.readU8()===1;
        },'void',['pointer','pointer'],'win64');
        const dispose=new NativeCallback(()=>{active.disposed=true;},'void',[],'win64');
        callback.add(8).writePointer(invoke);
        callback.add(16).writePointer(dispose);
        const holder=Memory.alloc(Process.pointerSize);
        holder.writePointer(callback);
        callbackHolder=holder;
        callbackObject=callback;
        held.push(pair,callback,invoke,dispose,holder);
        // The higher-level wrapper constructs the native message, transfers callback ownership,
        // and schedules its own task instead of invoking the lower-level submitter here.
        const sendNative=new NativeFunction(moduleInfo.base.add(0x56f8550),'void',
            ['pointer','pointer','pointer','pointer'],{abi:'win64',scheduling:'cooperative',exceptions:'steal'});
        Script.pin();
        // Runtime evidence: 0x462720 requires Weixin's TLS task context.
        // Dispatch once from a real application call after its task guard is initialized.
        listener=Interceptor.attach(moduleInfo.base.add(0x462720),{
            onLeave(retval) {
                if(active.entered || retval.isNull() || retval.readPointer().isNull())return;
                active.entered=true;
                listener.detach();listener=null;
                try {
                    sendNative(ptr(0),pair,trace.object,holder);
                } catch (error) {
                    active.nativeError=true;
                    active.errorType=error.type||null;
                    active.errorPc=error.context?error.context.pc.sub(moduleInfo.base).toString():null;
                }
            }
        });
        return {armed:true};
    },
    release() {
        const unsubmitted=active && active.nativeError && !callbackHolder.readPointer().isNull() && callbackObject.readU32()===1;
        if (!active || (!active.disposed && !unsubmitted)) throw new Error('native_callback_still_owned');
        if(listener){listener.detach();listener=null;}
        Script.unpin();
        return true;
    }
};
