//! Local only. Reject malformed rules, and filter matching accessibility data as well as pixels.

type Rect = [i64; 4];

#[derive(Default)]
pub struct Policy {
    pub pins: Vec<Rect>,
    pub apps: Vec<String>,
    pub scan: bool,
}

impl Policy {
    pub fn load() -> Result<Self, String> {
        fn value(key: &str) -> Result<String, String> {
            std::env::var_os(key)
                .unwrap_or_default()
                .into_string()
                .map_err(|_| format!("invalid {key}"))
        }
        let mask_nums = value("SKYFALL_MASK_NUMBERS")?;
        let scan_text = value("SKYFALL_SCAN_TEXT")?;
        let scan = match (mask_nums.as_str(), scan_text.as_str()) {
            ("", "") | ("0", "") | ("", "0") | ("0", "0") => "",
            ("1", "") | ("", "1") | ("1", "1") | ("1", "0") | ("0", "1") => "1",
            _ => return Err("invalid text scan option".into()),
        };
        Self::parse(&value("SKYFALL_REDACT_RECTS")?, &value("SKYFALL_NEVER_SHARE")?, scan)
    }

    pub fn parse(regions: &str, apps: &str, scan: &str) -> Result<Self, String> {
        let mut p = Self {
            scan: match scan {
                "" | "0" => false,
                "1" => true,
                _ => return Err("invalid text scan option".into()),
            },
            ..Self::default()
        };
        if !apps.is_empty() {
            for name in apps.split(',') {
                let clean = name.trim().to_lowercase();
                if clean.is_empty() || clean.contains(['\\', '/']) {
                    return Err("expected executable names".into());
                }
                p.apps.push(clean);
            }
        }
        if !regions.is_empty() {
            for value in regions.split(';') {
                let r: Vec<_> = value
                    .split(',')
                    .map(|s| s.trim().parse::<i32>().map(i64::from))
                    .collect::<Result<_, _>>()
                    .map_err(|_| "invalid redact region")?;
                if r.len() != 4 || r[2] <= 0 || r[3] <= 0 {
                    return Err("invalid redact dimensions".into());
                }
                p.pins.push([r[0], r[1], r[2], r[3]]);
            }
        }
        Ok(p)
    }

    pub fn deny(&self, name: &str) -> bool {
        let n = name.to_lowercase();
        self.apps
            .iter()
            .any(|a| a.trim_end_matches(".exe") == n.trim_end_matches(".exe"))
    }

    pub fn mapped(&self, region: [f64; 4], frame: [u32; 2]) -> Vec<Rect> {
        self.pins
            .iter()
            .map(|r| map(r.map(|n| n as f64), region, frame))
            .collect()
    }

    pub fn scan_text(&self, text: &str) -> bool {
        sensitive_with(text, self.scan)
    }
}

pub fn map(r: [f64; 4], region: [f64; 4], frame: [u32; 2]) -> Rect {
    // Round outward at both edges. Rounding just the width drops the
    // last covered pixel when the mapped origin lies between pixels.
    let span = |pos: f64, length: f64, origin: f64, scale: f64| {
        let start = ((pos - origin) * scale).floor() as i64;
        let end = ((pos - origin + length) * scale).ceil() as i64;
        (start, end.saturating_sub(start))
    };
    let (x, w) = span(r[0], r[2], region[0], frame[0] as f64 / region[2]);
    let (y, h) = span(r[1], r[3], region[1], frame[1] as f64 / region[3]);
    [x, y, w, h]
}

fn scan_env_enabled() -> bool {
    std::env::var("SKYFALL_MASK_NUMBERS").as_deref() == Ok("1")
        || std::env::var("SKYFALL_SCAN_TEXT").as_deref() == Ok("1")
}

pub fn sensitive(text: &str) -> bool {
    sensitive_with(text, scan_env_enabled())
}

pub fn sensitive_with(text: &str, scan_numbers: bool) -> bool {
    let lower = text.to_ascii_lowercase();
    if ["sk-", "ghp_", "aiza", "bearer "]
        .iter()
        .any(|prefix| lower.contains(prefix))
    {
        return true;
    }
    if !scan_numbers {
        return false;
    }
    let mut digits = 0;
    for c in text.chars() {
        if c.is_ascii_digit() {
            digits += 1;
            if digits >= 13 {
                return true;
            }
        } else if c != ' ' && c != '-' {
            digits = 0;
        }
    }
    false
}
