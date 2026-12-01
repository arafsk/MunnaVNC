//! Send a chat message and a file to a running MunnaVNC control listener.
//! Usage: cargo run --example control_probe -- 5955

use munnavnc_lib::control::ControlClient;

#[tokio::main]
async fn main() {
    let port: u16 = std::env::args()
        .nth(1)
        .and_then(|p| p.parse().ok())
        .unwrap_or(5955);

    let mut client = match ControlClient::connect("127.0.0.1", port).await {
        Ok(c) => c,
        Err(e) => {
            println!("CONTROL_CONNECT_ERROR {e}");
            return;
        }
    };

    if let Err(e) = client.chat("probe hello from control_probe").await {
        println!("CHAT_ERROR {e}");
        return;
    }
    if let Err(e) = client
        .send_file("probe.txt", b"munna control probe payload\n")
        .await
    {
        println!("FILE_ERROR {e}");
        return;
    }
    println!("SENT chat+file to control port {port}");
}
