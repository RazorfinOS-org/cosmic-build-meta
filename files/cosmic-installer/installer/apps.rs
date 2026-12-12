//! Flatpak preinstall outlives both the installer daemon and its window.
use std::collections::HashMap;
use tokio::{fs, process::Command};
use zbus::zvariant::Value;

#[derive(Clone, Copy, PartialEq)]
pub enum Apps {
    None,
    Installing,
    Ready,
    Failed,
}

impl Apps {
    pub fn description(self) -> &'static str {
        super::tr(match self {
            Self::None => "",
            Self::Installing => "Downloading applications. You can keep working or restart now.",
            Self::Ready => "Your applications are ready.",
            Self::Failed => "Some applications could not be installed. COSMIC will try again at the next startup with a network connection.",
        })
    }

    pub async fn read() -> Self {
        let unit = Command::new("systemctl")
            .args([
                "show",
                "--property=ActiveState",
                "--value",
                "cosmic-flatpak-preinstall.service",
            ])
            .output()
            .await;
        if let Ok(output) = unit {
            if matches!(
                String::from_utf8_lossy(&output.stdout).trim(),
                "activating" | "active" | "deactivating"
            ) {
                return Self::Installing;
            }
        }
        match fs::read_to_string("/run/cosmic-flatpak-result").await {
            Ok(result) if result.trim() == "success" => Self::Ready,
            Ok(_) => Self::Failed,
            Err(_) => Self::None,
        }
    }

    pub async fn notify(self) -> zbus::Result<()> {
        let bus = zbus::Connection::session().await?;
        let name = "org.freedesktop.Notifications";
        let proxy = zbus::Proxy::new(&bus, name, "/org/freedesktop/Notifications", name).await?;
        let _: u32 = proxy
            .call(
                "Notify",
                &(
                    super::tr("Install COSMIC"),
                    0u32,
                    "dev.cosmonaut.Installer",
                    "COSMIC",
                    self.description(),
                    Vec::<String>::new(),
                    HashMap::<String, Value>::new(),
                    -1i32,
                ),
            )
            .await?;
        Ok(())
    }
}
