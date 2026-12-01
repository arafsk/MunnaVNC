//! Manual probe for the account client. Run against a live backend:
//!
//!   BASE_URL=http://127.0.0.1:8080 EMAIL=a@b.c PASSWORD=password123 \
//!     cargo run --example cloud_probe

use munnavnc_lib::cloud_client::{Client, LoginResult};

#[tokio::main]
async fn main() -> Result<(), Box<dyn std::error::Error>> {
    let base = std::env::var("BASE_URL")?;
    let email = std::env::var("EMAIL")?;
    let password = std::env::var("PASSWORD")?;

    let client = Client::new(&base)?;
    match client.login(&email, &password).await? {
        LoginResult::Mfa { .. } => println!("MFA_REQUIRED"),
        LoginResult::Session { token, user } => {
            println!("LOGIN_OK {}", user.email);

            let me = client.me(&token).await?;
            println!("ME {}", me.map(|u| u.email).unwrap_or_default());

            let device = client
                .create_device(&token, "Probe Mac", "127.0.0.1", 5901)
                .await?;
            println!("DEVICE_CREATED {} role={}", device.name, device.role);
            println!("DEVICE_LIST {}", client.list_devices(&token).await?.len());

            let updated = client
                .update_device(&token, &device.id, "Probe Mac 2", "127.0.0.1", 5902)
                .await?;
            println!("DEVICE_UPDATED {} port={}", updated.name, updated.port);

            client.delete_device(&token, &device.id).await?;
            println!(
                "DEVICE_DELETED {}",
                if client.list_devices(&token).await?.is_empty() {
                    "empty"
                } else {
                    "still-listed"
                }
            );

            let (fresh, user) = client.refresh(&token).await?;
            println!("REFRESH_OK {}", user.email);
            println!(
                "OLD_TOKEN {}",
                if client.me(&token).await?.is_none() {
                    "revoked"
                } else {
                    "still-valid"
                }
            );
            println!(
                "NEW_TOKEN {}",
                if client.me(&fresh).await?.is_some() {
                    "valid"
                } else {
                    "invalid"
                }
            );

            client.logout(&fresh).await?;
            let after = client.me(&fresh).await?;
            println!(
                "AFTER_LOGOUT {}",
                if after.is_none() { "none" } else { "still-valid" }
            );
        }
    }
    Ok(())
}
