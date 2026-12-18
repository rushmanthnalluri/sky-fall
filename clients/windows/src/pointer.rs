use crate::{graph::overlap, hook::{DispatchGuard, SKYFALL_MARKER, interrupted}};
use windows::Win32::{
    Foundation::{HWND, POINT},
    UI::{Input::KeyboardAndMouse::*, WindowsAndMessaging::*},
};
type Rect = [i64; 4];

fn send_event(flags: MOUSE_EVENT_FLAGS, x: i32, y: i32, data: i32) -> Result<(), String> {
    let event = INPUT {
        r#type: INPUT_MOUSE,
        Anonymous: INPUT_0 {
            mi: MOUSEINPUT {
                dx: x,
                dy: y,
                dwFlags: flags,
                mouseData: data as u32,
                dwExtraInfo: SKYFALL_MARKER,
                ..Default::default()
            },
        },
    };
    if unsafe { SendInput(&[event], std::mem::size_of::<INPUT>() as i32) } == 1 {
        Ok(())
    } else {
        Err("input failed".into())
    }
}
fn send(flags: MOUSE_EVENT_FLAGS, data: i32) -> Result<(), String> {
    send_event(flags, 0, 0, data)
}
pub fn virtual_coords(px: i32, py: i32, vx: i32, vy: i32, vw: i32, vh: i32) -> Result<(i32, i32), String> {
    if vw <= 1 || vh <= 1 {
        return Err("geometry".into());
    }
    let map = |pos: i32, origin: i32, extent: i32| -> i32 {
        let rel = (pos - origin).clamp(0, extent - 1) as i64;
        (((rel * 2 + 1) * 65536) / (2 * extent as i64)).clamp(0, 65535) as i32
    };
    Ok((map(px, vx, vw), map(py, vy, vh)))
}
pub fn allowed(x: i64, y: i64, size: [u32; 2], masks: &[Rect]) -> bool {
    x >= 0
        && y >= 0
        && x < i64::from(size[0])
        && y < i64::from(size[1])
        && !masks.iter().any(|r| overlap([x, y, 1, 1], *r))
}
pub fn dispatch(hwnd: HWND, region: [f64; 4], masks: &[Rect], op: &str, p: [i32; 6]) -> Result<(), String> {
    let [x, y, a, b, button, count] = p;
    let size = [region[2] as u32, region[3] as u32];
    let safe = |x: i32, y: i32| -> Result<POINT, String> {
        if !allowed(x.into(), y.into(), size, masks) {
            return Err("masked or outside".into());
        }
        let pt = POINT {
            x: region[0] as i32 + x,
            y: region[1] as i32 + y,
        };
        unsafe {
            if interrupted()
                || GetForegroundWindow() != hwnd
                || GetAncestor(WindowFromPoint(pt), GA_ROOT) != hwnd
                || GetAsyncKeyState(27) < 0
            {
                return Err("drift".into());
            }
        }
        Ok(pt)
    };
    let place = |x, y| -> Result<(), String> {
        let pt = safe(x, y)?;
        let (vx, vy, vw, vh) = unsafe {
            (
                GetSystemMetrics(SM_XVIRTUALSCREEN),
                GetSystemMetrics(SM_YVIRTUALSCREEN),
                GetSystemMetrics(SM_CXVIRTUALSCREEN),
                GetSystemMetrics(SM_CYVIRTUALSCREEN),
            )
        };
        let (nx, ny) = virtual_coords(pt.x, pt.y, vx, vy, vw, vh)?;
        send_event(
            MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK,
            nx,
            ny,
            0,
        )?;
        safe(x, y)?;
        Ok(())
    };
    safe(x, y)?;
    if op == "drag" {
        safe(a, b)?;
        let n = (x - a).abs().max((y - b).abs()).max(1);
        for i in 0..=n {
            safe(x + (a - x) * i / n, y + (b - y) * i / n)?;
        }
    }
    if [1, 2, 16, 17, 18, 91, 92]
        .iter()
        .any(|v| unsafe { GetAsyncKeyState(*v) < 0 })
    {
        return Err("busy".into());
    }
    let _guard = DispatchGuard::enter();
    place(x, y)?;
    match op {
        "hover" => Ok(()),
        "scroll" if (-12..=12).contains(&a) && (-12..=12).contains(&b) && (a != 0 || b != 0) => {
            if a != 0 {
                send(MOUSEEVENTF_HWHEEL, a * 120)?
            }
            if b != 0 {
                safe(x, y)?;
                send(MOUSEEVENTF_WHEEL, b * 120)?
            }
            Ok(())
        }
        "click" if (1..=2).contains(&count) && (0..=1).contains(&button) => {
            let (down, up) = if button == 0 {
                (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP)
            } else {
                (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP)
            };
            for _ in 0..count {
                place(x, y)?;
                send(down, 0)?;
                let res = send(up, 0);
                if res.is_err() {
                    return res;
                }
            }
            Ok(())
        }
        "drag" => {
            send(MOUSEEVENTF_LEFTDOWN, 0)?;
            let result = (1..=24).try_for_each(|i| {
                std::thread::sleep(std::time::Duration::from_millis(8));
                if interrupted() {
                    return Err("takeover".into());
                }
                place(x + (a - x) * i / 24, y + (b - y) * i / 24)
            });
            let _ = send(MOUSEEVENTF_LEFTUP, 0);
            result
        }
        _ => Err("unsupported".into()),
    }
}
#[test]
fn bounds() {
    assert!(!allowed(-1, 3, [80, 60], &[]));
    assert!(!allowed(20, 20, [80, 60], &[[15, 15, 30, 12]]));
    assert!(allowed(70, 55, [80, 60], &[]));
    let (nx, ny) = virtual_coords(0, 0, -1920, 0, 3840, 1080).unwrap();
    assert!((32700..=32850).contains(&nx) && ny >= 0);
}
