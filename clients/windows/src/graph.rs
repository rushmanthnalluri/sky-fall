use serde::Serialize;
use skyfall_privacy::firewall::{self, sensitive_with};
use windows::Win32::{Foundation::HWND, System::Com::*, UI::Accessibility::*};
#[derive(Default, Serialize)]
pub struct Node {
    pub id: usize,
    pub role: i32,
    pub name: String,
    pub aid: String,
    pub rect: [i64; 4],
    pub selected: bool,
    pub focus: bool,
    pub source: &'static str,
    pub parent: usize,
    #[serde(skip)]
    pub element: Option<IUIAutomationElement>,
    #[serde(skip)]
    pub value: String,
    #[serde(skip)]
    pub enabled: bool,
}
pub fn overlap([x, y, w, h]: [i64; 4], [a, b, c, d]: [i64; 4]) -> bool {
    x < a + c + 5 && a < x + w + 5 && y < b + d + 5 && b < y + h + 5
}
pub struct UiaReader {
    uia: IUIAutomation,
    req: IUIAutomationCacheRequest,
}
impl UiaReader {
    pub fn new() -> windows::core::Result<Self> {
        unsafe {
            let uia: IUIAutomation = CoCreateInstance(&CUIAutomation, None, CLSCTX_INPROC_SERVER)?;
            let req = uia.CreateCacheRequest()?;
            for id in [30001, 30003, 30005, 30008, 30010, 30011, 30019, 30022, 30045, 30079] {
                req.AddProperty(UIA_PROPERTY_ID(id))?;
            }
            req.SetTreeScope(TreeScope_Subtree)?;
            req.SetTreeFilter(&uia.ControlViewCondition()?)?;
            Ok(Self { uia, req })
        }
    }
    pub fn read(
        &self,
        h: HWND,
        region: [f64; 4],
        size: [u32; 2],
        scan_numbers: bool,
    ) -> windows::core::Result<Tree> {
        unsafe {
            let root = self.uia.ElementFromHandleBuildCache(h, &self.req)?;
            let mut tree = Tree {
                nodes: vec![],
                masks: vec![],
                region,
                size,
                scan_numbers,
                count: 0,
            };
            tree.walk(root, 0, 0)?;
            Ok(tree)
        }
    }
}
pub struct Tree {
    pub nodes: Vec<Node>,
    pub masks: Vec<[i64; 4]>,
    pub region: [f64; 4],
    pub size: [u32; 2],
    scan_numbers: bool,
    count: usize,
}
impl Tree {
    pub fn read(h: HWND, region: [f64; 4], size: [u32; 2]) -> windows::core::Result<Self> {
        UiaReader::new()?.read(h, region, size, false)
    }
    fn walk(&mut self, e: IUIAutomationElement, parent: usize, depth: usize) -> windows::core::Result<()> {
        self.count += 1;
        if depth > 64 || self.count > 6000 {
            return Err(windows::core::Error::empty());
        }
        unsafe {
            let id = self.count;
            let r = e.CachedBoundingRectangle()?;
            let rect = firewall::map(
                [
                    r.left as f64,
                    r.top as f64,
                    r.right as f64 - r.left as f64,
                    r.bottom as f64 - r.top as f64,
                ],
                self.region,
                self.size,
            );
            if e.CachedIsPassword()?.as_bool() {
                self.masks.push(rect);
                return Ok(());
            }
            let name = e.CachedName()?.to_string();
            let aid = e.CachedAutomationId()?.to_string();
            let role = e.CachedControlType()?.0;
            let value = e.GetCachedPropertyValue(UIA_ValueValuePropertyId)?;
            let value = if value.Anonymous.Anonymous.vt == windows::Win32::System::Variant::VT_BSTR {
                value.Anonymous.Anonymous.Anonymous.bstrVal.to_string()
            } else {
                String::new()
            };
            if [&name, &aid, &value]
                .iter()
                .any(|s| {
                    sensitive_with(s, self.scan_numbers)
                        || sensitive_with(&s.split_whitespace().collect::<String>(), self.scan_numbers)
                })
            {
                self.masks.push(rect);
                return Ok(());
            }
            if !e.CachedIsOffscreen()?.as_bool()
                && rect[2] > 0
                && rect[3] > 0
                && overlap(rect, [0, 0, self.size[0] as i64, self.size[1] as i64])
            {
                let sel = e.GetCachedPropertyValue(UIA_SelectionItemIsSelectedPropertyId)?;
                let selected = sel.Anonymous.Anonymous.vt == windows::Win32::System::Variant::VT_BOOL
                    && sel.Anonymous.Anonymous.Anonymous.boolVal.as_bool();
                let enabled = e.CachedIsEnabled()?.as_bool();
                self.nodes.push(Node {
                    selected,
                    id,
                    role,
                    name,
                    aid,
                    value,
                    enabled,
                    rect,
                    parent,
                    focus: e.CachedHasKeyboardFocus()?.as_bool(),
                    source: "uia",
                    element: Some(e.clone()),
                })
            }
            match e.GetCachedChildren() {
                Ok(children) => {
                    for i in 0..children.Length()? {
                        self.walk(children.GetElement(i)?, id, depth + 1)?
                    }
                }
                // COM represents a null child array on a leaf as S_OK.
                Err(error) if error.code() == windows::Win32::Foundation::S_OK => {}
                Err(error) => return Err(error),
            }
        }
        Ok(())
    }
}
