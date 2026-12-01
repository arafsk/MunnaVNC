//! Pure RFB session engine — no Tauri types, so it can be exercised by tests.
//!
//! `vnc-rs` gives us decoded framebuffer rectangles in a negotiated pixel format.
//! This module owns the framebuffer and applies those rectangles, which is the
//! part worth testing: blitting, CopyRect, and resolution changes.

use vnc::{Rect, Screen, VncEvent};

/// RGBA8 framebuffer, row-major, ready for `ImageData` in the webview.
#[derive(Debug, Clone)]
pub struct Frame {
    pub width: u32,
    pub height: u32,
    pub rgba: Vec<u8>,
    pub version: u64,
}

impl Frame {
    pub fn new(width: u32, height: u32) -> Self {
        Self {
            width,
            height,
            rgba: vec![0; (width as usize) * (height as usize) * 4],
            version: 0,
        }
    }

    pub fn resize(&mut self, width: u32, height: u32) {
        if width == self.width && height == self.height {
            return;
        }
        self.width = width;
        self.height = height;
        self.rgba = vec![0; (width as usize) * (height as usize) * 4];
        self.version += 1;
    }

    fn index(&self, x: u32, y: u32) -> usize {
        ((y * self.width) + x) as usize * 4
    }

    /// Copy one decoded RFB rectangle into the framebuffer, clipping to bounds.
    /// Returns the number of pixels written.
    pub fn blit(&mut self, rect: Rect, data: &[u8]) -> usize {
        let Rect { x, y, width, height } = rect;
        let (x, y) = (x as u32, y as u32);
        let (rw, rh) = (width as u32, height as u32);
        if rw == 0 || rh == 0 {
            return 0;
        }
        let max_x = (x + rw).min(self.width);
        let max_y = (y + rh).min(self.height);
        let mut written = 0usize;

        for row in 0..rh {
            let dst_y = y + row;
            if dst_y >= max_y {
                break;
            }
            let cols = (max_x.saturating_sub(x)) as usize;
            if cols == 0 {
                break;
            }
            let src_start = (row as usize) * (rw as usize) * 4;
            let src_end = src_start + cols * 4;
            if src_end > data.len() {
                break;
            }
            let dst_start = self.index(x, dst_y);
            self.rgba[dst_start..dst_start + cols * 4]
                .copy_from_slice(&data[src_start..src_end]);
            written += cols;
        }
        if written > 0 {
            self.version += 1;
        }
        written
    }

    /// CopyRect: move a region already on screen to a new position.
    pub fn copy_rect(&mut self, dst: Rect, src: Rect) {
        let w = src.width.min(dst.width) as u32;
        let h = src.height.min(dst.height) as u32;
        if w == 0 || h == 0 {
            return;
        }
        let (sx, sy) = (src.x as u32, src.y as u32);
        let (dx, dy) = (dst.x as u32, dst.y as u32);
        if sx + w > self.width || sy + h > self.height || dx + w > self.width || dy + h > self.height {
            return;
        }
        let mut scratch = Vec::with_capacity((w * h * 4) as usize);
        for row in 0..h {
            let start = self.index(sx, sy + row);
            scratch.extend_from_slice(&self.rgba[start..start + (w as usize) * 4]);
        }
        for row in 0..h {
            let start = self.index(dx, dy + row);
            let src_off = (row as usize) * (w as usize) * 4;
            self.rgba[start..start + (w as usize) * 4]
                .copy_from_slice(&scratch[src_off..src_off + (w as usize) * 4]);
        }
        self.version += 1;
    }

    /// Apply one RFB event. Returns true when the framebuffer changed.
    pub fn apply(&mut self, event: &VncEvent) -> bool {
        match event {
            VncEvent::SetResolution(Screen { width, height }) => {
                let before = (self.width, self.height);
                self.resize(*width as u32, *height as u32);
                before != (self.width, self.height)
            }
            VncEvent::RawImage(rect, data) => {
                // The first update can arrive before any size announcement, so grow
                // the framebuffer to cover the rect rather than dropping pixels.
                let need_w = rect.x as u32 + rect.width as u32;
                let need_h = rect.y as u32 + rect.height as u32;
                if need_w > self.width || need_h > self.height {
                    self.resize(self.width.max(need_w), self.height.max(need_h));
                }
                self.blit(*rect, data) > 0
            }
            VncEvent::Copy(dst, src) => {
                self.copy_rect(*dst, *src);
                true
            }
            _ => false,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn rect(x: u16, y: u16, width: u16, height: u16) -> Rect {
        Rect { x, y, width, height }
    }

    #[test]
    fn blit_writes_exact_pixels() {
        let mut f = Frame::new(4, 4);
        let data = vec![255u8; 2 * 2 * 4];
        assert_eq!(f.blit(rect(1, 1, 2, 2), &data), 4);
        assert_eq!(f.rgba[f.index(1, 1)], 255);
        assert_eq!(f.rgba[f.index(2, 2)], 255);
        assert_eq!(f.rgba[f.index(0, 0)], 0, "outside the rect must be untouched");
    }

    #[test]
    fn blit_clips_at_edges() {
        let mut f = Frame::new(4, 4);
        let data = vec![7u8; 4 * 4 * 4];
        // Rect overhangs right and bottom by 2 px each.
        let written = f.blit(rect(3, 3, 3, 3), &data);
        assert_eq!(written, 1);
        assert_eq!(f.rgba[f.index(3, 3)], 7);
    }

    #[test]
    fn copy_rect_moves_region() {
        let mut f = Frame::new(4, 2);
        f.blit(rect(0, 0, 2, 2), &[9u8; 2 * 2 * 4]);
        f.copy_rect(rect(2, 0, 2, 2), rect(0, 0, 2, 2));
        assert_eq!(f.rgba[f.index(2, 0)], 9);
        assert_eq!(f.rgba[f.index(3, 1)], 9);
    }

    #[test]
    fn resolution_change_resizes() {
        let mut f = Frame::new(10, 10);
        f.apply(&VncEvent::SetResolution(Screen { width: 20, height: 30 }));
        assert_eq!((f.width, f.height), (20, 30));
        assert_eq!(f.rgba.len(), 20 * 30 * 4);
    }
}
