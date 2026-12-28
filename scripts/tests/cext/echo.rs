#![no_std]
#![no_main]

#[allow(dead_code)]
#[path = "../../../core/crates/abi/src/cext.rs"]
mod v1;
use core::sync::atomic::{AtomicPtr, Ordering};
use v1::{Extension, Grant, Host, Instance, Request, Status, TransportHost};

static HOST: AtomicPtr<TransportHost> = AtomicPtr::new(core::ptr::null_mut());

unsafe extern "C" fn start(id: Instance, api: *const Host, _: *const Grant, count: u32) -> Status {
    let Some(base) = (unsafe { api.as_ref() }) else {
        return -22;
    };
    if count != 0 || base.abi != v1::ABI || usize::from(base.size) < size_of::<TransportHost>() {
        return -22;
    }
    HOST.store(api.cast_mut().cast(), Ordering::Release);
    (base.publish)(id, v1::DEVICE_TRANSPORTS[0], id)
}

unsafe extern "C" fn submit(id: Instance, request: *const Request) -> Status {
    // SAFETY: start checks the lifetime-stable V1 table before publishing.
    let host = unsafe { &*HOST.load(Ordering::Acquire) };
    let Some(r) = (unsafe { request.as_ref() }) else {
        return -22;
    };
    if r.generation != id || r.offset != 77 || r.length < 8 {
        return -22;
    }
    let pointer = (host.borrow)(id, r.id, r.length);
    if pointer.is_null() {
        return -22;
    }
    // SAFETY: the channel owns this frame exclusively until submit returns.
    (unsafe { core::slice::from_raw_parts_mut(pointer, r.length as usize) })[8..].reverse();
    (host.base.complete)(id, id, r.id, 0, r.length)
}

extern "C" fn cancel(_: Instance, _: u64) -> Status {
    -16
}
extern "C" fn quiesce(_: Instance) -> Status {
    0
}
extern "C" fn stop(id: Instance) -> Status {
    let Some(host) = (unsafe { HOST.load(Ordering::Acquire).as_ref() }) else {
        return 0;
    };
    (host.base.release)(id, id)
}

static EXTENSION: Extension = Extension {
    abi: v1::ABI,
    size: Extension::SIZE,
    reserved: 0,
    start,
    submit,
    cancel,
    quiesce,
    stop,
};

#[unsafe(no_mangle)]
pub extern "C" fn mcx_entry_v1() -> *const Extension {
    &EXTENSION
}

#[panic_handler]
fn panic(_: &core::panic::PanicInfo) -> ! {
    loop {
        core::hint::spin_loop();
    }
}
