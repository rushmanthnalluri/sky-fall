//! Private child. Each observation grants at most one dispatch, against a fresh UIA snapshot.
use serde_json::{Value, json};
use skyfall_privacy::firewall::Policy;
use skyfall_windows::{
    frame,
    graph::{Node, UiaReader, overlap},
    hook,
    ocr::OcrCache,
    win::{capture::Capturer, jpeg, probe},
};
use std::{
    collections::{HashMap, hash_map::RandomState},
    hash::{BuildHasher, Hash, Hasher},
    io::{self, Read, Write},
};
use windows::{
    Media::Ocr::OcrEngine,
    Win32::{
        Foundation::RECT,
        Graphics::Dwm::*,
        System::WinRT::*,
        UI::{Accessibility::*, HiDpi::*, WindowsAndMessaging::*},
    },
};
type Result<T> = std::result::Result<T, Box<dyn std::error::Error>>;
#[derive(serde::Deserialize)]
#[serde(deny_unknown_fields)]
struct Request {
    v: u8,
    seq: u64,
    session: String,
    hwnd: isize,
    pid: u32,
    started: u64,
    op: String,
    #[serde(default)]
    id: usize,
    #[serde(default)]
    text: String,
    #[serde(default)]
    point: [i32; 6],
    #[serde(default)]
    hold: u32,
}
fn bind(q: &Request, policy: &Policy) -> Result<[f64; 4]> {
    let h = probe::hwnd(q.hwnd);
    let path = probe::image_path(q.pid).ok_or("identity")?;
    if policy.deny(path.rsplit('\\').next().ok_or("path")?)
        || probe::pid_of(h) != q.pid
        || probe::start_time(q.pid) != Some(q.started)
        || unsafe { !IsWindowVisible(h).as_bool() || IsIconic(h).as_bool() || GetAncestor(h, GA_ROOT) != h }
    {
        return Err("scope".into());
    }
    let mut r = RECT::default();
    unsafe {
        DwmGetWindowAttribute(
            h,
            DWMWA_EXTENDED_FRAME_BOUNDS,
            &mut r as *mut _ as _,
            std::mem::size_of::<RECT>() as u32,
        )?
    }
    Ok([
        r.left as f64,
        r.top as f64,
        (r.right - r.left) as f64,
        (r.bottom - r.top) as f64,
    ])
}
// Chromium appends this statistic asynchronously. Only normalize a numeric
// suffix for the draft context. The one-use dispatch digest remains exact.
fn tab_title(name: &str) -> &str {
    if let Some((title, metric)) = name.rsplit_once(" - Memory usage - ")
        && let Some((number, unit)) = metric.split_once(' ')
        && matches!(unit, "MB" | "GB" | "KB")
        && number.parse::<f64>().is_ok_and(|n| n.is_finite() && n >= 0.0)
    {
        return title;
    }
    name
}
#[test]
fn titles() {
    assert_eq!(tab_title("A - Memory usage - 19.7 MB"), "A");
    assert_ne!(tab_title("B - Memory usage - 20 MB"), "A");
    assert_eq!(tab_title("A - Memory usage - text"), "A - Memory usage - text");
}
struct Grant {
    hwnd: isize,
    context: u64,
    region: [f64; 4],
    masks: Vec<[i64; 4]>,
    targets: HashMap<usize, u64>,
    last_img: Option<frame::Bgra>,
}
fn roi_stable(prev: &frame::Bgra, curr: &frame::Bgra, x: i32, y: i32) -> bool {
    if prev.width != curr.width || prev.height != curr.height || prev.width == 0 || prev.height == 0 {
        return false;
    }
    let x0 = (x - 32).max(0) as u32;
    let y0 = (y - 20).max(0) as u32;
    let x1 = (x + 32).clamp(0, prev.width as i32) as u32;
    let y1 = (y + 20).clamp(0, prev.height as i32) as u32;
    if x1 <= x0 || y1 <= y0 {
        return true;
    }
    let mut changed = 0usize;
    let mut total = 0usize;
    let w = prev.width as usize;
    for row in y0 as usize..y1 as usize {
        for col in x0 as usize..x1 as usize {
            let idx = (row * w + col) * 4;
            let diff = prev.data[idx].abs_diff(curr.data[idx])
                .max(prev.data[idx + 1].abs_diff(curr.data[idx + 1]))
                .max(prev.data[idx + 2].abs_diff(curr.data[idx + 2]));
            if diff > 8 {
                changed += 1;
            }
            total += 1;
        }
    }
    total == 0 || changed * 5 <= total
}
struct Session {
    policy: Policy,
    key: RandomState,
    capturer: Capturer,
    uia: UiaReader,
    jpeg: jpeg::Jpeg,
    grant: Option<Grant>,
    ocr: Option<OcrEngine>,
    ocr_cache: OcrCache,
}
impl Session {
    fn node_sig(&self, n: &Node) -> u64 {
        let mut h = self.key.build_hasher();
        (&n.name, &n.aid, n.role, n.rect, &n.value, n.enabled).hash(&mut h);
        h.finish()
    }
    fn run(&mut self, q: &Request) -> Result<(Value, Vec<u8>)> {
        let prev = self.grant.take();
        let region = bind(q, &self.policy)?;
        let hwnd = probe::hwnd(q.hwnd);
        let observing = q.op == "observe";
        let pointer = matches!(q.op.as_str(), "click" | "hover" | "drag" | "scroll");

        let size = [region[2] as u32, region[3] as u32];
        if size.contains(&0) || size.iter().any(|&x| x > 10000) {
            return Err("size".into());
        }
        // Inspect both sides of capture. If protected regions move, withhold this frame.
        let mut image = None;
        let read_tree = |uia: &UiaReader, scan: bool| match uia.read(hwnd, region, size, scan) {
            Err(_) if observing => {
                std::thread::sleep(std::time::Duration::from_millis(40));
                uia.read(hwnd, region, size, scan)
            }
            res => res,
        };
        let before = if observing || pointer {
            let pre = read_tree(&self.uia, self.policy.scan)?;
            if pre.nodes.is_empty() {
                return Err("empty".into());
            }
            image = Some(self.capturer.grab(q.hwnd, q.started)?);
            Some(pre.masks)
        } else {
            None
        };
        let mut tree = read_tree(&self.uia, self.policy.scan)?;
        if before.is_some_and(|m| m != tree.masks) || bind(q, &self.policy)? != region {
            return Err("drift".into());
        }
        if tree.nodes.is_empty() {
            return Err("empty".into());
        }
        let mut context = self.key.build_hasher();
        (
            q.hwnd,
            q.pid,
            q.started,
            size,
            region[0] as i64,
            region[1] as i64,
            &tree.masks,
        )
            .hash(&mut context);
        for n in &tree.nodes {
            if n.focus || n.selected || matches!(n.role, 50004 | 50019 | 50030 | 50032) {
                let name = if n.role == 50019 { tab_title(&n.name) } else { &n.name };
                (name, &n.aid, n.role, n.selected, n.focus, n.rect, &n.value).hash(&mut context);
            }
        }
        let context_val = context.finish();
        // Compare the same UIA and pinned rectangles when consuming a grant.
        // Additional OCR masks still fail closed if they cannot be revalidated.
        tree.masks.extend(self.policy.mapped(region, size));
        let mut digest = self.key.build_hasher();
        context_val.hash(&mut digest);
        let mut targets = HashMap::new();
        for n in &tree.nodes {
            if n.id > 0 && !tree.masks.iter().any(|m| overlap(n.rect, *m)) {
                targets.insert(n.id, self.node_sig(n));
            }
            if n.focus
                || n.selected
                || matches!(n.role, 50000 | 50004 | 50007 | 50019 | 50030 | 50032)
            {
                (n.id, &n.name, &n.aid, n.role, n.selected, n.focus, n.enabled, n.rect, &n.value)
                    .hash(&mut digest);
            }
        }
        if !observing {
            if hook::interrupted() {
                return Err("stopped".into());
            }
            let prev = prev.ok_or("expired")?;
            if prev.hwnd != q.hwnd
                || context_val != prev.context
                || region != prev.region
                || tree.masks != prev.masks
                || unsafe { GetForegroundWindow() } != hwnd
            {
                return Err("stale".into());
            }
            if pointer {
                let img = image.as_mut().ok_or("image")?;
                if img.width != size[0] || img.height != size[1] {
                    return Err("geometry".into());
                }
                let mut masks = prev.masks;
                for &m in &masks {
                    img.mask(m)?;
                }
                if let Some(prev_img) = &prev.last_img
                    && !roi_stable(prev_img, img, q.point[0], q.point[1])
                {
                    return Err("stale".into());
                }
                self.ocr_cache.read(
                    self.ocr.as_ref().ok_or("ocr")?,
                    img,
                    &mut tree.nodes,
                    &mut masks,
                    self.policy.scan,
                )?;
                if bind(q, &self.policy)? != region {
                    return Err("drift".into());
                }
                skyfall_windows::pointer::dispatch(hwnd, region, &masks, &q.op, q.point)?;
                return Ok((json!({"applied":true}), vec![]));
            }
            let node = tree.nodes.iter().find(|n| n.id == q.id).ok_or("stale")?;
            if prev.targets.get(&q.id) != Some(&self.node_sig(node)) {
                return Err("stale".into());
            }
            let e = node.element.as_ref().ok_or("element")?;
            unsafe {
                if e.CurrentIsPassword()?.as_bool()
                    || !e.CurrentIsEnabled()?.as_bool()
                    || e.CurrentIsOffscreen()?.as_bool()
                    || e.CurrentName()?.to_string() != node.name
                    || bind(q, &self.policy)? != region
                    || GetForegroundWindow() != hwnd
                {
                    return Err("drift".into());
                }
                match q.op.as_str() {
                    "shortcut" if node.focus && e.CurrentHasKeyboardFocus()?.as_bool() => {
                        skyfall_windows::shortcut::send(hwnd, &q.text, q.hold)?
                    }
                    "focus" => e.SetFocus()?,
                    "invoke" => e
                        .GetCurrentPatternAs::<IUIAutomationInvokePattern>(UIA_InvokePatternId)?
                        .Invoke()?,
                    "select" => e
                        .GetCurrentPatternAs::<IUIAutomationSelectionItemPattern>(UIA_SelectionItemPatternId)?
                        .Select()?,
                    "set_text" if node.role == 50004 && q.text.len() <= 8192 => {
                        let dialog = {
                            let mut cls = [0u16; 16];
                            let n = GetClassNameW(hwnd, &mut cls) as usize;
                            String::from_utf16_lossy(&cls[..n]) == "#32770"
                        };
                        if let Ok(p) = e.GetCurrentPatternAs::<IUIAutomationValuePattern>(UIA_ValuePatternId) {
                            if GetForegroundWindow() != hwnd {
                                return Err("stale".into());
                            }
                            if p.CurrentValue()?.to_string() == q.text {
                                return Err("no change".into());
                            }
                            if p.CurrentIsReadOnly()?.as_bool() {
                                return Err("Field is read-only".into());
                            }
                            if GetForegroundWindow() != hwnd {
                                return Err("stale".into());
                            }
                            if dialog {
                                if !e.CurrentHasKeyboardFocus()?.as_bool() {
                                    e.SetFocus()?;
                                }
                                if !e.CurrentHasKeyboardFocus()?.as_bool() {
                                    return Err("drift".into());
                                }
                                skyfall_windows::shortcut::type_text(hwnd, &q.text)?;
                            } else {
                                p.SetValue(&windows::core::BSTR::from(q.text.as_str()))?;
                                for _ in 0..25 {
                                    if GetForegroundWindow() != hwnd {
                                        return Err("drift".into());
                                    }
                                    if p.CurrentValue()?.to_string() == q.text {
                                        break;
                                    }
                                    std::thread::sleep(std::time::Duration::from_millis(80));
                                }
                                if p.CurrentValue()?.to_string() != q.text {
                                    return Err("unverified".into());
                                }
                                return Ok((json!({"applied":true,"value_verified":true}), vec![]));
                            }
                        } else if node.focus && e.CurrentHasKeyboardFocus()?.as_bool() {
                            skyfall_windows::shortcut::type_text(hwnd, &q.text)?;
                        } else {
                            return Err("unsupported".into());
                        }
                    }
                    _ => return Err("unsupported".into()),
                }
            }
            return Ok((json!({"applied":true}), vec![]));
        }
        let img = image.as_mut().unwrap();
        if img.width != size[0] || img.height != size[1] {
            return Err("geometry".into());
        }
        for &m in &tree.masks {
            img.mask(m)?
        }
        let mut vision = false;
        if let Some(engine) = &self.ocr
            && size.iter().all(|v| *v <= OcrEngine::MaxImageDimension().unwrap_or(0))
        {
            self.ocr_cache
                .read(engine, img, &mut tree.nodes, &mut tree.masks, self.policy.scan)?;
            vision = true;
        }
        for &m in &tree.masks {
            img.mask(m)?
        }
        tree.nodes.retain(|n| !tree.masks.iter().any(|m| overlap(n.rect, *m)));
        if tree.nodes.is_empty() {
            return Err("empty".into());
        }
        for n in &tree.nodes {
            if n.source == "ocr" {
                (&n.name, n.rect).hash(&mut digest);
            }
        }
        let token = digest.finish();
        if bind(q, &self.policy)? != region {
            return Err("drift".into());
        }
        let last_img = image.take().unwrap();
        let jpeg = if vision {
            self.jpeg.encode(&frame::fit(last_img.clone(), 1440))?
        } else {
            vec![]
        };
        self.grant = Some(Grant {
            hwnd: q.hwnd,
            context: context_val,
            region,
            masks: tree.masks,
            targets,
            last_img: Some(last_img),
        });
        Ok((
            json!({"region":region,"nodes":tree.nodes,"vision":vision,"stamp":token,"context":context_val}),
            jpeg,
        ))
    }
}
fn public_error<'a>(op: &str, reason: &'a str) -> &'a str {
    match reason {
        "masked or outside" | "scope" | "geometry" | "drift" | "stale" | "empty" | "no change"
        | "unverified" | "Field is read-only" => reason,
        // A missing ValuePattern on an unfocused edit refuses the request before input.
        // Pointer dispatch can also report unsupported, but may already have moved the mouse.
        "unsupported" if op == "set_text" => reason,
        "stopped" => "Stopped",
        _ => "inspection or dispatch failed",
    }
}

#[test]
fn helper_reports_only_safe_refusals() {
    assert_eq!(public_error("set_text", "unsupported"), "unsupported");
    assert_eq!(public_error("drag", "unsupported"), "inspection or dispatch failed");
    assert_eq!(public_error("set_text", "private OS detail"), "inspection or dispatch failed");
}

fn main() -> Result<()> {
    unsafe {
        let _ = SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
        RoInitialize(RO_INIT_MULTITHREADED)?
    }
    if let Some(name) = std::env::args().nth(2) {
        skyfall_windows::hook::report_movement_to(&name)?;
    }
    skyfall_windows::hook::start();
    skyfall_windows::cancel::init(&std::env::args().nth(1).ok_or("missing cancel event")?)?;
    let mut session = Session {
        policy: Policy::load()?,
        key: RandomState::new(),
        capturer: Capturer::new()?,
        uia: UiaReader::new()?,
        jpeg: jpeg::Jpeg::new()?,
        grant: None,
        ocr: OcrEngine::TryCreateFromUserProfileLanguages().ok(),
        ocr_cache: OcrCache::default(),
    };
    let mut input = io::stdin().lock();
    let mut output = io::stdout().lock();
    let mut nonce = String::new();
    for seq in 1u64.. {
        let mut prefix = [0; 4];
        if input.read_exact(&mut prefix).is_err() {
            break;
        }
        let len = u32::from_le_bytes(prefix) as usize;
        if len > 65536 {
            break;
        }
        let mut data = vec![0; len];
        input.read_exact(&mut data)?;
        let q: Request = serde_json::from_slice(&data)?;
        if seq == 1 {
            nonce = q.session.clone()
        }
        if q.v != 2 || q.seq != seq || nonce.len() != 32 || nonce != q.session {
            break;
        }
        let (mut info, img) = session.run(&q).unwrap_or_else(|e| {
            let reason = e.to_string();
            let code = public_error(&q.op, &reason);
            (json!({"error":code}), vec![])
        });
        info["seq"] = json!(seq);
        info["session"] = json!(nonce);
        let bytes = serde_json::to_vec(&info)?;
        for b in [&bytes, &img] {
            output.write_all(&(b.len() as u32).to_le_bytes())?;
            output.write_all(b)?
        }
        output.flush()?;
    }
    Ok(())
}
