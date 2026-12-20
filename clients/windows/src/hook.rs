//! Low-level physical input takeover detector and double-Escape kill switch.
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::time::Instant;
use windows::core::HSTRING;
use windows::Win32::{
    Foundation::{HANDLE, LPARAM, LRESULT, WPARAM},
    System::Threading::{EVENT_MODIFY_STATE, OpenEventW, SetEvent},
    UI::{Input::KeyboardAndMouse::VK_ESCAPE, WindowsAndMessaging::*},
};

pub const SKYFALL_MARKER: usize = 0x534B_5946;

static DISPATCHING: AtomicBool = AtomicBool::new(false);
static TAKEOVER: AtomicBool = AtomicBool::new(false);
static LAST_ESC_MS: AtomicU64 = AtomicU64::new(0);
static START: std::sync::OnceLock<Instant> = std::sync::OnceLock::new();
static MOVEMENT: std::sync::OnceLock<usize> = std::sync::OnceLock::new();

pub fn report_movement_to(name: &str) -> windows::core::Result<()> {
    // Private child lifetime, like the cancellation event. No pointer coordinates cross the pipe.
    let event = unsafe { OpenEventW(EVENT_MODIFY_STATE, false, &HSTRING::from(name))? };
    let _ = MOVEMENT.set(event.0 as usize);
    Ok(())
}

fn report_motion(message: u32, extra: usize) {
    if message != WM_MOUSEMOVE || extra == SKYFALL_MARKER {
        return;
    }
    report_takeover();
}

fn report_takeover() {
    if let Some(handle) = MOVEMENT.get() {
        let _ = unsafe { SetEvent(HANDLE(*handle as _)) };
    }
}

fn now_ms() -> u64 {
    START
        .get_or_init(Instant::now)
        .elapsed()
        .as_millis()
        .try_into()
        .unwrap_or(u64::MAX)
}

unsafe extern "system" fn kb_proc(code: i32, wp: WPARAM, lp: LPARAM) -> LRESULT {
    if code >= 0 && wp.0 as u32 == WM_KEYDOWN {
        let info = unsafe { &*(lp.0 as *const KBDLLHOOKSTRUCT) };
        if info.dwExtraInfo != SKYFALL_MARKER {
            if info.vkCode == u32::from(VK_ESCAPE.0) {
                let now = now_ms();
                let prev = LAST_ESC_MS.swap(now, Ordering::SeqCst);
                if prev != 0 && now.saturating_sub(prev) <= 600 {
                    TAKEOVER.store(true, Ordering::SeqCst);
                    crate::cancel::trigger_local();
                }
            } else {
                if !info.flags.contains(LLKHF_INJECTED) {
                    // Reuse the single pause event. No key or text leaves the hook.
                    report_takeover();
                }
                if DISPATCHING.load(Ordering::SeqCst) {
                    TAKEOVER.store(true, Ordering::SeqCst);
                }
            }
        }
    }
    unsafe { CallNextHookEx(None, code, wp, lp) }
}

unsafe extern "system" fn mouse_proc(code: i32, wp: WPARAM, lp: LPARAM) -> LRESULT {
    if code >= 0 {
        let info = unsafe { &*(lp.0 as *const MSLLHOOKSTRUCT) };
        report_motion(wp.0 as u32, info.dwExtraInfo);
        if info.dwExtraInfo != SKYFALL_MARKER
            && DISPATCHING.load(Ordering::SeqCst)
            && matches!(
                wp.0 as u32,
                WM_LBUTTONDOWN | WM_RBUTTONDOWN | WM_MBUTTONDOWN | WM_MOUSEWHEEL | WM_MOUSEHWHEEL | WM_MOUSEMOVE
            )
        {
            TAKEOVER.store(true, Ordering::SeqCst);
        }
    }
    unsafe { CallNextHookEx(None, code, wp, lp) }
}

pub fn start() {
    static ONCE: std::sync::Once = std::sync::Once::new();
    ONCE.call_once(|| {
        let _ = START.get_or_init(Instant::now);
        std::thread::spawn(|| unsafe {
            let kb = SetWindowsHookExW(WH_KEYBOARD_LL, Some(kb_proc), None, 0);
            let ms = SetWindowsHookExW(WH_MOUSE_LL, Some(mouse_proc), None, 0);
            if kb.is_err() && ms.is_err() {
                return;
            }
            let mut msg = MSG::default();
            while GetMessageW(&mut msg, None, 0, 0).as_bool() {
                let _ = TranslateMessage(&msg);
                DispatchMessageW(&msg);
            }
            if let Ok(h) = kb {
                let _ = UnhookWindowsHookEx(h);
            }
            if let Ok(h) = ms {
                let _ = UnhookWindowsHookEx(h);
            }
        });
    });
}

pub struct DispatchGuard;

impl DispatchGuard {
    pub fn enter() -> Self {
        TAKEOVER.store(false, Ordering::SeqCst);
        DISPATCHING.store(true, Ordering::SeqCst);
        Self
    }
}

impl Drop for DispatchGuard {
    fn drop(&mut self) {
        DISPATCHING.store(false, Ordering::SeqCst);
    }
}

pub fn interrupted() -> bool {
    TAKEOVER.load(Ordering::SeqCst) || crate::cancel::stopped()
}

#[cfg(test)]
mod tests {
    use super::*;
    use windows::Win32::{
        Foundation::{CloseHandle, WAIT_OBJECT_0, WAIT_TIMEOUT},
        System::Threading::{CreateEventW, WaitForSingleObject},
    };

    #[test]
    fn physical_takeover_excludes_assistant_motion() {
        let name = format!("Local\\SkyfallMouseTest-{}", std::process::id());
        let event = unsafe { CreateEventW(None, false, false, &HSTRING::from(&name)).unwrap() };
        report_movement_to(&name).unwrap();
        report_motion(WM_MOUSEMOVE, SKYFALL_MARKER);
        report_motion(WM_LBUTTONDOWN, 0);
        assert_eq!(unsafe { WaitForSingleObject(event, 0) }, WAIT_TIMEOUT);
        for extra in [0, 12] {
            report_motion(WM_MOUSEMOVE, extra);
            assert_eq!(unsafe { WaitForSingleObject(event, 0) }, WAIT_OBJECT_0);
            assert_eq!(unsafe { WaitForSingleObject(event, 0) }, WAIT_TIMEOUT);
        }
        let mut key = KBDLLHOOKSTRUCT { vkCode: 65, ..Default::default() };
        for (extra, flags, expected) in [
            (SKYFALL_MARKER, Default::default(), WAIT_TIMEOUT),
            (0, LLKHF_INJECTED, WAIT_TIMEOUT),
            (0, Default::default(), WAIT_OBJECT_0),
        ] {
            key.dwExtraInfo = extra;
            key.flags = flags;
            unsafe {
                kb_proc(0, WPARAM(WM_KEYDOWN as usize), LPARAM(&key as *const _ as isize));
                assert_eq!(WaitForSingleObject(event, 0), expected);
            }
        }
        unsafe { CloseHandle(event).unwrap() };
    }
}
