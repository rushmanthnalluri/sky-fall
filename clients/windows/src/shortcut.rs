use crate::hook::{DispatchGuard, SKYFALL_MARKER, interrupted};
use windows::Win32::{
    Foundation::HWND,
    UI::{Input::KeyboardAndMouse::*, WindowsAndMessaging::GetForegroundWindow},
};

fn parse(chord: &str) -> Result<Vec<VIRTUAL_KEY>, String> {
    let mut parts = chord.split('+').collect::<Vec<_>>();
    let key = parts.pop().ok_or("empty")?.to_ascii_uppercase();
    let mut keys = Vec::new();
    for part in parts {
        let k = match part.to_ascii_lowercase().as_str() {
            "ctrl" => VK_CONTROL,
            "alt" => VK_MENU,
            "shift" => VK_SHIFT,
            _ => return Err("modifier".into()),
        };
        if keys.contains(&k) {
            return Err("duplicate".into());
        }
        keys.push(k)
    }
    let vk = match key.as_str() {
        "SPACE" => VK_SPACE,
        "ENTER" => VK_RETURN,
        "TAB" => VK_TAB,
        "ESC" | "ESCAPE" => VK_ESCAPE,
        "BACKSPACE" => VK_BACK,
        "DELETE" => VK_DELETE,
        "LEFT" | "ARROWLEFT" => VK_LEFT,
        "RIGHT" | "ARROWRIGHT" => VK_RIGHT,
        "UP" | "ARROWUP" => VK_UP,
        "DOWN" | "ARROWDOWN" => VK_DOWN,
        "HOME" => VK_HOME,
        "END" => VK_END,
        "PAGEUP" => VK_PRIOR,
        "PAGEDOWN" => VK_NEXT,
        s if s.len() == 1 && s.as_bytes()[0].is_ascii_alphanumeric() => VIRTUAL_KEY(s.as_bytes()[0] as u16),
        s if s.starts_with('F') => {
            let n = s[1..].parse::<u16>().map_err(|_| "function key")?;
            if !(1..=12).contains(&n) {
                return Err("range".into());
            }
            VIRTUAL_KEY(VK_F1.0 + n - 1)
        }
        _ => return Err("key".into()),
    };
    if keys.contains(&VK_MENU) && matches!(vk, VK_TAB | VK_ESCAPE | VK_F4 | VK_DELETE) {
        return Err("system".into());
    }
    keys.push(vk);
    Ok(keys)
}
#[test]
fn chords() {
    for v in ["Ctrl+Shift+K", "J", "F12", "Alt+Left", "Ctrl+M", "Space"] {
        assert!(parse(v).is_ok())
    }
    for v in ["Win+R", "F13", "Ctrl+Ctrl+A", "Alt+Tab"] {
        assert!(parse(v).is_err())
    }
    assert!(valid_text("=SUM(A1:A3)"));
    assert!(!valid_text(""));
    assert!(!valid_text("a\nb"));
}
fn valid_text(text: &str) -> bool {
    !text.is_empty() && text.len() <= 8192 && !text.chars().any(|c| c.is_control())
}
pub fn release_all() {
    let batch: Vec<INPUT> = [VK_CONTROL, VK_MENU, VK_SHIFT, VK_LWIN, VK_RWIN]
        .into_iter()
        .filter(|k| unsafe { GetAsyncKeyState(k.0 as i32) < 0 })
        .map(|k| INPUT {
            r#type: INPUT_KEYBOARD,
            Anonymous: INPUT_0 {
                ki: KEYBDINPUT {
                    wVk: k,
                    dwFlags: KEYEVENTF_KEYUP,
                    dwExtraInfo: SKYFALL_MARKER,
                    ..Default::default()
                },
            },
        })
        .collect();
    if !batch.is_empty() {
        unsafe {
            let _ = SendInput(&batch, std::mem::size_of::<INPUT>() as i32);
        }
    }
}
pub fn type_text(h: HWND, text: &str) -> Result<(), String> {
    if !valid_text(text) {
        return Err("invalid text".into());
    }
    send(h, "Ctrl+A", 0)?;
    std::thread::sleep(std::time::Duration::from_millis(20));
    let units: Vec<u16> = text.encode_utf16().collect();
    let len = std::mem::size_of::<INPUT>() as i32;
    let _guard = DispatchGuard::enter();
    for unit in units {
        unsafe {
            if interrupted()
                || GetForegroundWindow() != h
                || [VK_CONTROL, VK_MENU, VK_SHIFT, VK_LWIN, VK_RWIN, VK_ESCAPE]
                    .iter()
                    .any(|k| GetAsyncKeyState(k.0 as i32) < 0)
            {
                return Err("drift".into());
            }
        }
        let pair = [
            INPUT {
                r#type: INPUT_KEYBOARD,
                Anonymous: INPUT_0 {
                    ki: KEYBDINPUT {
                        wScan: unit,
                        dwFlags: KEYEVENTF_UNICODE,
                        dwExtraInfo: SKYFALL_MARKER,
                        ..Default::default()
                    },
                },
            },
            INPUT {
                r#type: INPUT_KEYBOARD,
                Anonymous: INPUT_0 {
                    ki: KEYBDINPUT {
                        wScan: unit,
                        dwFlags: KEYEVENTF_UNICODE | KEYEVENTF_KEYUP,
                        dwExtraInfo: SKYFALL_MARKER,
                        ..Default::default()
                    },
                },
            },
        ];
        if unsafe { SendInput(&pair, len) } != 2 {
            return Err("input failed".into());
        }
        std::thread::sleep(std::time::Duration::from_millis(8));
    }
    Ok(())
}
pub fn send(h: HWND, chord: &str, hold: u32) -> Result<(), String> {
    let keys = parse(chord)?;
    if hold > 1500 {
        return Err("duration".into());
    }
    let mut batch = vec![];
    for up in [false, true] {
        for i in 0..keys.len() {
            let key = keys[if up { keys.len() - 1 - i } else { i }];
            batch.push(INPUT {
                r#type: INPUT_KEYBOARD,
                Anonymous: INPUT_0 {
                    ki: KEYBDINPUT {
                        wVk: key,
                        dwFlags: if up { KEYEVENTF_KEYUP } else { Default::default() },
                        dwExtraInfo: SKYFALL_MARKER,
                        ..Default::default()
                    },
                },
            })
        }
    }
    unsafe {
        if interrupted()
            || GetForegroundWindow() != h
            || [VK_CONTROL, VK_MENU, VK_SHIFT, VK_LWIN, VK_RWIN, VK_ESCAPE]
                .iter()
                .any(|k| GetAsyncKeyState(k.0 as i32) < 0)
        {
            return Err("drift".into());
        }
        let _guard = DispatchGuard::enter();
        if hold > 0 {
            let n = keys.len();
            let len = std::mem::size_of::<INPUT>() as i32;
            let pressed = SendInput(&batch[..n], len);
            let start = std::time::Instant::now();
            while !interrupted()
                && start.elapsed().as_millis() < hold as u128
                && GetForegroundWindow() == h
                && GetAsyncKeyState(27) >= 0
            {
                std::thread::sleep(std::time::Duration::from_millis(8))
            }
            let released = SendInput(&batch[n..], len);
            release_all();
            if pressed != n as u32 || released != n as u32 || GetForegroundWindow() != h {
                return Err("interrupted".into());
            }
            return Ok(());
        }
        if SendInput(&batch, std::mem::size_of::<INPUT>() as i32) != batch.len() as u32 {
            release_all();
            return Err("input failed".into());
        }
    }
    Ok(())
}
