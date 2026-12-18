//! Low-level physical input takeover detector and double-Escape kill switch.
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::time::Instant;
use windows::Win32::{
    Foundation::{LPARAM, LRESULT, WPARAM},
    UI::{Input::KeyboardAndMouse::VK_ESCAPE, WindowsAndMessaging::*},
};

pub const SKYFALL_MARKER: usize = 0x534B_5946;

static DISPATCHING: AtomicBool = AtomicBool::new(false);
static TAKEOVER: AtomicBool = AtomicBool::new(false);
static LAST_ESC_MS: AtomicU64 = AtomicU64::new(0);
static START: std::sync::OnceLock<Instant> = std::sync::OnceLock::new();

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
            } else if DISPATCHING.load(Ordering::SeqCst) {
                TAKEOVER.store(true, Ordering::SeqCst);
            }
        }
    }
    unsafe { CallNextHookEx(None, code, wp, lp) }
}

unsafe extern "system" fn mouse_proc(code: i32, wp: WPARAM, lp: LPARAM) -> LRESULT {
    if code >= 0 {
        let info = unsafe { &*(lp.0 as *const MSLLHOOKSTRUCT) };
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
