/// Packed 8-bit BGRA, `width * 4` bytes per row.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Bgra {
    pub width: u32,
    pub height: u32,
    pub data: Vec<u8>,
}

/// Limit the longer edge before encoding. A second resize by the model
/// can put its pixel coordinates in a different space than the sent frame
/// (and the brain refuses frames over 16 MP).
pub const MAX_EDGE: u32 = 1920;

/// Scale down until neither edge is over `max_edge` (box filter, aspect kept).
pub fn fit(src: Bgra, max_edge: u32) -> Bgra {
    let edge = max_edge.max(1);
    if src.height <= src.width.max(edge) || src.width == 0 {
        return downscale(src, edge);
    }
    // Fix the height directly. A narrow crop may already be one pixel wide.
    let width = ((src.width as u64 * edge as u64) / src.height as u64).max(1) as u32;
    resize(src, width, edge)
}

/// Whether a captured frame's content size has pixels to read. Windows
/// Graphics Capture sends 0x0 (or negative) sizes while a window is
/// minimized or being resized; such a frame is skipped.
pub fn has_pixels(width: i32, height: i32) -> bool {
    width > 0 && height > 0
}

impl Bgra {
    pub fn black(width: u32, height: u32) -> Bgra {
        let mut data = vec![0u8; width as usize * height as usize * 4];
        for px in data.as_chunks_mut::<4>().0 {
            px[3] = 255;
        }
        Bgra { width, height, data }
    }

    /// Rows of a mapped staging texture (`row_pitch` bytes apart, padded).
    pub fn from_rows(width: u32, height: u32, row_pitch: usize, src: &[u8]) -> Result<Bgra, String> {
        let row = width as usize * 4;
        if row_pitch < row || src.len() < row_pitch * (height as usize).saturating_sub(1) + row {
            return Err("capture: short texture readback".into());
        }
        let mut data = Vec::with_capacity(row * height as usize);
        for y in 0..height as usize {
            data.extend_from_slice(&src[y * row_pitch..y * row_pitch + row]);
        }
        Ok(Bgra { width, height, data })
    }

    /// Redact in native pixels before downsampling or encoding. Allow for
    /// fractional DPI and filter bleed at the boundary.
    pub fn mask(&mut self, [x, y, w, h]: [i64; 4]) -> Result<(), String> {
        if w <= 0 || h <= 0 {
            return Err("protected field has unknown bounds".into());
        }
        let lo = |a: i64| a.saturating_sub(5).max(0) as usize;
        let hi = |a: i64, b: i64, m: u32| a.saturating_add(b).saturating_add(5).clamp(0, m as i64) as usize;
        let (x0, x1) = (lo(x), hi(x, w, self.width));
        if x0 >= x1 {
            return Ok(());
        }
        for row in lo(y)..hi(y, h, self.height) {
            let start = row * self.width as usize;
            for p in self.data[(start + x0) * 4..(start + x1) * 4].as_chunks_mut::<4>().0 {
                p.copy_from_slice(&[0, 0, 0, 255]);
            }
        }
        Ok(())
    }
}

pub fn downscale(src: Bgra, max_width: u32) -> Bgra {
    if src.width <= max_width {
        return src;
    }
    let w = max_width;
    let h = ((src.height as u64 * w as u64) / src.width as u64).max(1) as u32;
    resize(src, w, h)
}

fn resize(src: Bgra, w: u32, h: u32) -> Bgra {
    let mut data = vec![0u8; w as usize * h as usize * 4];
    let sw = src.width as usize;
    let src_bytes = src.data.as_slice();
    let y_bounds: Vec<(usize, usize)> = (0..h as usize)
        .map(|y| {
            let y0 = y * src.height as usize / h as usize;
            let y1 = ((y + 1) * src.height as usize / h as usize).max(y0 + 1);
            (y0, y1)
        })
        .collect();
    let x_bounds: Vec<(usize, usize)> = (0..w as usize)
        .map(|x| {
            let x0 = x * sw / w as usize;
            let x1 = ((x + 1) * sw / w as usize).max(x0 + 1);
            (x0, x1)
        })
        .collect();
    for (y, &(y0, y1)) in y_bounds.iter().enumerate() {
        let row_out = &mut data[y * w as usize * 4..(y + 1) * w as usize * 4];
        for (x, &(x0, x1)) in x_bounds.iter().enumerate() {
            let mut acc = [0u64; 4];
            for sy in y0..y1 {
                let row = &src_bytes[(sy * sw + x0) * 4..(sy * sw + x1) * 4];
                for px in row.as_chunks::<4>().0 {
                    acc[0] += px[0] as u64;
                    acc[1] += px[1] as u64;
                    acc[2] += px[2] as u64;
                    acc[3] += px[3] as u64;
                }
            }
            let n = ((y1 - y0) * (x1 - x0)) as u64;
            let dst = &mut row_out[x * 4..x * 4 + 4];
            dst[0] = (acc[0] / n) as u8;
            dst[1] = (acc[1] / n) as u8;
            dst[2] = (acc[2] / n) as u8;
            dst[3] = (acc[3] / n) as u8;
        }
    }
    Bgra {
        width: w,
        height: h,
        data,
    }
}

pub fn digest(img: &Bgra) -> u64 {
    let mut h: u64 = 0xcbf29ce484222325 ^ (img.width as u64) ^ ((img.height as u64) << 32);
    for chunk in img.data.chunks_exact(8) {
        let v = u64::from_le_bytes(chunk.try_into().unwrap());
        h = (h ^ v).wrapping_mul(0x100000001b3);
    }
    for &b in img.data.chunks_exact(8).remainder() {
        h = (h ^ b as u64).wrapping_mul(0x100000001b3);
    }
    h
}

#[test]
fn resize_and_digest() {
    let mut a = Bgra::black(8, 8);
    a.mask([1, 1, 2, 2]).unwrap();
    let d1 = digest(&a);
    let b = fit(a.clone(), 4);
    assert_eq!((b.width, b.height), (4, 4));
    assert_eq!(d1, digest(&a));
}

/// 24-bit BGR rows (GUID_WICPixelFormat24bppBGR), each padded to 4 bytes.
/// Returns the stride and the buffer.
pub fn to_bgr24(src: &Bgra) -> (u32, Vec<u8>) {
    let stride = (src.width as usize * 3).div_ceil(4) * 4;
    let mut out = vec![0u8; stride * src.height as usize];
    for y in 0..src.height as usize {
        for x in 0..src.width as usize {
            let s = (y * src.width as usize + x) * 4;
            let d = y * stride + x * 3;
            out[d..d + 3].copy_from_slice(&src.data[s..s + 3]);
        }
    }
    (stride as u32, out)
}
