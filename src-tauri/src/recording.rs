//! Session recording: a compact, replayable stream of compressed framebuffer
//! snapshots. Tauri-free so it can be unit-tested.
//!
//! Layout:
//! ```text
//! header:  MAGIC(4) VERSION(1) WIDTH(u32 BE) HEIGHT(u32 BE)
//! frames:  repeat [ delta_ms(u32 BE) compressed_len(u32 BE) zstd(rgba) ]
//! ```
//! Each frame is a full RGBA8 snapshot (width*height*4 bytes) compressed with
//! zstd. `delta_ms` is time since the previous frame (or since recording start
//! for the first frame), so replay just sleeps between snapshots.

use std::io::{Read, Write};

pub const MAGIC: &[u8; 4] = b"MVNC";
pub const VERSION: u8 = 1;

/// Appends compressed framebuffer snapshots to a writer.
pub struct Recorder<W: Write> {
    out: W,
    width: u32,
    height: u32,
    start: std::time::Instant,
    last: std::time::Duration,
}

impl<W: Write> Recorder<W> {
    pub fn new(out: W, width: u32, height: u32) -> Result<Self, String> {
        let mut recorder = Self {
            out,
            width,
            height,
            start: std::time::Instant::now(),
            last: std::time::Duration::ZERO,
        };
        recorder.write_header()?;
        Ok(recorder)
    }

    fn write_header(&mut self) -> Result<(), String> {
        self.out.write_all(MAGIC).map_err(|e| e.to_string())?;
        self.out.write_all(&[VERSION]).map_err(|e| e.to_string())?;
        self.out
            .write_all(&self.width.to_be_bytes())
            .map_err(|e| e.to_string())?;
        self.out
            .write_all(&self.height.to_be_bytes())
            .map_err(|e| e.to_string())?;
        Ok(())
    }

    /// Append one full-frame snapshot. `rgba` must be width*height*4 bytes.
    /// Returns the compressed size in bytes written.
    pub fn add_frame(&mut self, rgba: &[u8]) -> Result<usize, String> {
        let expected = (self.width as usize) * (self.height as usize) * 4;
        if rgba.len() != expected {
            return Err(format!(
                "frame is {} bytes, expected {expected} ({}x{})",
                rgba.len(),
                self.width,
                self.height
            ));
        }

        let elapsed = self.start.elapsed();
        let delta_ms = elapsed
            .saturating_sub(self.last)
            .as_millis()
            .min(u32::MAX as u128) as u32;
        self.last = elapsed;

        let compressed = zstd::stream::encode_all(rgba, 3).map_err(|e| e.to_string())?;

        self.out
            .write_all(&delta_ms.to_be_bytes())
            .map_err(|e| e.to_string())?;
        self.out
            .write_all(&(compressed.len() as u32).to_be_bytes())
            .map_err(|e| e.to_string())?;
        self.out.write_all(&compressed).map_err(|e| e.to_string())?;
        Ok(compressed.len())
    }

    /// Flush and close the stream.
    pub fn finish(self) -> Result<(), String> {
        let mut out = self.out;
        out.flush().map_err(|e| e.to_string())
    }
}

/// A single recorded frame.
#[derive(Debug, Clone)]
pub struct Snapshot {
    pub delta_ms: u32,
    pub rgba: Vec<u8>,
}

/// A loaded recording, ready for replay.
#[derive(Debug)]
pub struct Recording {
    pub width: u32,
    pub height: u32,
    pub frames: Vec<Snapshot>,
}

impl Recording {
    pub fn read(mut reader: impl Read) -> Result<Self, String> {
        let mut magic = [0u8; 4];
        reader.read_exact(&mut magic).map_err(|e| e.to_string())?;
        if &magic != MAGIC {
            return Err("not a MunnaVNC recording (bad magic)".into());
        }

        let mut version = [0u8; 1];
        reader.read_exact(&mut version).map_err(|e| e.to_string())?;
        if version[0] != VERSION {
            return Err(format!("unsupported recording version {}", version[0]));
        }

        let mut dims = [0u8; 8];
        reader.read_exact(&mut dims).map_err(|e| e.to_string())?;
        let width = u32::from_be_bytes(dims[0..4].try_into().unwrap());
        let height = u32::from_be_bytes(dims[4..8].try_into().unwrap());
        let frame_size = (width as usize) * (height as usize) * 4;

        let mut frames = Vec::new();
        loop {
            let mut head = [0u8; 8];
            match reader.read_exact(&mut head) {
                Ok(_) => {}
                Err(e) if e.kind() == std::io::ErrorKind::UnexpectedEof => break,
                Err(e) => return Err(e.to_string()),
            }
            let delta_ms = u32::from_be_bytes(head[0..4].try_into().unwrap());
            let len = u32::from_be_bytes(head[4..8].try_into().unwrap()) as usize;
            let mut compressed = vec![0u8; len];
            reader.read_exact(&mut compressed).map_err(|e| e.to_string())?;
            let rgba = zstd::stream::decode_all(&compressed[..]).map_err(|e| e.to_string())?;
            if rgba.len() != frame_size {
                return Err(format!(
                    "frame decoded to {} bytes, expected {frame_size}",
                    rgba.len()
                ));
            }
            frames.push(Snapshot { delta_ms, rgba });
        }

        Ok(Self {
            width,
            height,
            frames,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn pixel(x: u8) -> [u8; 4] {
        [x, x, x, 255]
    }

    #[test]
    fn round_trip_preserves_frames() {
        let mut buf = Vec::new();
        {
            let mut rec = Recorder::new(&mut buf, 2, 2).unwrap();
            rec.add_frame(&[pixel(1), pixel(2), pixel(3), pixel(4)].concat())
                .unwrap();
            rec.add_frame(&[pixel(9); 4].concat()).unwrap();
            rec.finish().unwrap();
        }

        let rec = Recording::read(&buf[..]).unwrap();
        assert_eq!((rec.width, rec.height), (2, 2));
        assert_eq!(rec.frames.len(), 2);
        assert_eq!(rec.frames[0].rgba, [pixel(1), pixel(2), pixel(3), pixel(4)].concat());
        assert_eq!(rec.frames[1].rgba, [pixel(9); 4].concat());
        // Deltas are non-decreasing across a single recording.
        assert!(rec.frames[1].delta_ms >= rec.frames[0].delta_ms);
    }

    #[test]
    fn rejects_bad_magic() {
        assert!(Recording::read(&b"XXXX\x01\x00\x00\x00\x01"[..]).is_err());
    }

    #[test]
    fn rejects_unknown_version() {
        let mut buf = Vec::new();
        buf.extend_from_slice(MAGIC);
        buf.push(99);
        assert!(Recording::read(&buf[..]).is_err());
    }

    #[test]
    fn rejects_truncated_header() {
        assert!(Recording::read(&MAGIC[..3]).is_err());
    }

    #[test]
    fn rejects_frame_of_wrong_size() {
        let mut buf = Vec::new();
        let mut rec = Recorder::new(&mut buf, 2, 2).unwrap();
        // 2x2 = 16 bytes expected; pass 8.
        assert!(rec.add_frame(&[0u8; 8]).is_err());
    }
}
