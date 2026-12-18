//! One unguessable local, manual-reset event per session. Input loops poll
//! independently of stdout and can release pressed buttons before exit.
use std::sync::OnceLock;
use windows::{
    Win32::{
        Foundation::{HANDLE, WAIT_TIMEOUT},
        System::Threading::{OpenEventW, SYNCHRONIZATION_SYNCHRONIZE, WaitForSingleObject},
    },
    core::HSTRING,
};
static LOCAL_STOP: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(false);
static EVENT: OnceLock<usize> = OnceLock::new();
pub fn init(name: &str) -> windows::core::Result<()> {
    let handle = unsafe { OpenEventW(SYNCHRONIZATION_SYNCHRONIZE, false, &HSTRING::from(name))? };
    // Kept open for the lifetime of this private child.
    let _ = EVENT.set(handle.0 as usize);
    Ok(())
}
pub fn trigger_local() {
    LOCAL_STOP.store(true, std::sync::atomic::Ordering::SeqCst);
}
pub fn stopped() -> bool {
    LOCAL_STOP.load(std::sync::atomic::Ordering::SeqCst)
        || EVENT
            .get()
            .is_none_or(|h| unsafe { WaitForSingleObject(HANDLE(*h as _), 0) != WAIT_TIMEOUT })
}
