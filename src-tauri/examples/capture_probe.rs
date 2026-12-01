//! Probe: does real screen capture work in this environment?
//! Run with: cargo run --example capture_probe --manifest-path src-tauri/Cargo.toml

use munnavnc_lib::rfb_server::{Capture, ScreenCapture};

fn main() {
    let mut cap = ScreenCapture;
    match cap.size() {
        Ok((w, h)) => println!("monitor: {w}x{h}"),
        Err(e) => {
            println!("SIZE ERROR: {e}");
            return;
        }
    }
    match cap.grab() {
        Ok((w, h, px)) => {
            let non_zero = px.iter().step_by(4093).filter(|b| **b != 0).count();
            println!("capture OK: {w}x{h}, {non_zero} sampled non-zero bytes");
        }
        Err(e) => println!("GRAB ERROR: {e}"),
    }
}
