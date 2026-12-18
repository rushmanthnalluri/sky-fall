use crate::{frame::{self, Bgra}, graph::Node};
use skyfall_privacy::firewall::sensitive_with;
use windows::{
    Graphics::Imaging::{BitmapPixelFormat, SoftwareBitmap},
    Media::Ocr::OcrEngine,
    Storage::Streams::DataWriter,
};

#[derive(Default)]
pub struct OcrCache {
    entries: Vec<(u64, u32, u32, Vec<(String, [i64; 4])>)>,
}

impl OcrCache {
    pub fn read(
        &mut self,
        engine: &OcrEngine,
        img: &Bgra,
        nodes: &mut Vec<Node>,
        masks: &mut Vec<[i64; 4]>,
        scan_numbers: bool,
    ) -> windows::core::Result<()> {
        let key = frame::digest(img);
        let lines = if let Some(hit) = self
            .entries
            .iter()
            .find(|(h, w, ht, _)| *h == key && *w == img.width && *ht == img.height)
        {
            hit.3.clone()
        } else {
            let fresh = recognize(engine, img)?;
            if self.entries.len() >= 4 {
                self.entries.remove(0);
            }
            self.entries.push((key, img.width, img.height, fresh.clone()));
            fresh
        };
        fuse(lines, nodes, masks, scan_numbers);
        Ok(())
    }
}

fn recognize(engine: &OcrEngine, img: &Bgra) -> windows::core::Result<Vec<(String, [i64; 4])>> {
    let writer = DataWriter::new()?;
    writer.WriteBytes(&img.data)?;
    let bitmap = SoftwareBitmap::CreateCopyFromBuffer(
        &writer.DetachBuffer()?,
        BitmapPixelFormat::Bgra8,
        img.width as i32,
        img.height as i32,
    )?;
    let result = engine.RecognizeAsync(&bitmap)?.join()?;
    let mut lines = Vec::new();
    for line in result.Lines()? {
        let name = line.Text()?.to_string();
        let mut x = i64::MAX;
        let mut y = i64::MAX;
        let mut right = 0;
        let mut bottom = 0;
        for word in line.Words()? {
            let r = word.BoundingRect()?;
            x = x.min(r.X.floor() as i64);
            y = y.min(r.Y.floor() as i64);
            right = right.max((r.X + r.Width).ceil() as i64);
            bottom = bottom.max((r.Y + r.Height).ceil() as i64);
        }
        if x == i64::MAX {
            return Err(windows::core::Error::empty());
        }
        lines.push((name, [x, y, right - x, bottom - y]));
    }
    Ok(lines)
}

fn fuse(
    lines: Vec<(String, [i64; 4])>,
    nodes: &mut Vec<Node>,
    masks: &mut Vec<[i64; 4]>,
    scan_numbers: bool,
) {
    for (name, rect) in lines {
        if sensitive_with(&name, scan_numbers)
            || sensitive_with(&name.split_whitespace().collect::<String>(), scan_numbers)
        {
            masks.push(rect);
            continue;
        }
        if let Some(node) = nodes
            .iter_mut()
            .find(|n| n.name == name && crate::graph::overlap(n.rect, rect))
        {
            node.source = "both";
        } else {
            nodes.push(Node {
                name,
                rect,
                source: "ocr",
                ..Default::default()
            })
        }
    }
}

pub fn read(
    engine: &OcrEngine,
    img: &Bgra,
    nodes: &mut Vec<Node>,
    masks: &mut Vec<[i64; 4]>,
) -> windows::core::Result<()> {
    let lines = recognize(engine, img)?;
    fuse(lines, nodes, masks, skyfall_privacy::firewall::sensitive("0000000000000"));
    Ok(())
}
