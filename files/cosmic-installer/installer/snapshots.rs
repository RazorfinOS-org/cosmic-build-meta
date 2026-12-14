//! Render real views with synthetic state. No D-Bus, device access or secrets.
//! Set COSMIC_INSTALL_SNAPSHOTS to an output directory for optional PPMs.
use super::*;
use cosmic::iced::advanced::renderer::{Headless, Style};
use cosmic::iced::runtime::user_interface::{Cache, UserInterface};
use cosmic::{Renderer, Theme};

fn render(app: &Installer, renderer: &mut Renderer, theme: &Theme, scale: f32, name: &str) {
    let mut ui = UserInterface::build(app.wizard(theme), app.viewport, Cache::new(), renderer);
    let fg = theme.cosmic().on_bg_color().into();
    let style = Style {
        icon_color: fg,
        text_color: fg,
        scale_factor: scale.into(),
    };
    ui.draw(renderer, theme, &style, iced::mouse::Cursor::Unavailable);
    let size = Size::new(
        (app.viewport.width * scale) as u32,
        (app.viewport.height * scale) as u32,
    );
    let bg: iced::Color = theme.cosmic().bg_color().into();
    let pixels = renderer.screenshot(size, scale, bg);
    assert_eq!(pixels.len(), (size.width * size.height * 4) as usize);
    assert!(pixels.chunks_exact(4).any(|p| p != bg.into_rgba8()));
    if let Some(root) = std::env::var_os("COSMIC_INSTALL_SNAPSHOTS") {
        let mode = if theme.theme_type.is_dark() {
            "dark"
        } else {
            "light"
        };
        let path = std::path::PathBuf::from(root).join(format!("{mode}-{}", app.viewport.width));
        std::fs::create_dir_all(&path).unwrap();
        let mut ppm = format!("P6\n{} {}\n255\n", size.width, size.height).into_bytes();
        for p in pixels.chunks_exact(4) {
            ppm.extend_from_slice(&p[..3]);
        }
        std::fs::write(path.join(format!("{name}.ppm")), ppm).unwrap();
    }
}

#[tokio::test]
async fn wizard_layouts() {
    let mut renderer = Renderer::new(cosmic::font::default(), 14.into(), Some("tiny-skia"))
        .await
        .unwrap();
    for (theme, viewport, scale) in [
        (Theme::dark(), view::WINDOW, 1.),
        (
            Theme::custom(std::sync::Arc::new(
                Theme::light()
                    .cosmic()
                    .with_accent(iced::Color::from_rgb8(153, 69, 140).into()),
            )),
            Size::new(720., 580.),
            1.5,
        ),
        (Theme::light(), view::WINDOW, 1.),
        (Theme::light(), Size::new(512., 384.), 2.),
        (Theme::dark(), Size::new(640., 480.), 1.25),
        (Theme::dark_hc(), Size::new(360., 320.), 1.),
    ] {
        let (mut app, _) = Installer::init(Core::default(), ());
        app.viewport = viewport;
        let mut capture = |app: &Installer, name| render(app, &mut renderer, &theme, scale, name);
        app.page = Page::Welcome;
        capture(&app, "01-welcome");
        drop(app.update(disks()));
        app.disks = vec![
            (
                "nvme0n1".into(),
                "1".into(),
                "Samsung SSD 990 PRO".into(),
                "nvme".into(),
                2_000_000_000_000,
                true,
                String::new(),
            ),
            (
                "sda".into(),
                "2".into(),
                "Crucial MX500".into(),
                "sata".into(),
                500_000_000_000,
                false,
                String::new(),
            ),
            (
                "sdb".into(),
                "3".into(),
                "USB Flash Drive".into(),
                "usb".into(),
                8_000_000_000,
                false,
                "This disk is too small. COSMIC needs at least 10 GB.".into(),
            ),
        ];
        drop(app.update(Message::Choose(1)));
        capture(&app, "02-disks");
        app.tpm = true;
        app.secure_boot = (true, false, true);
        app.enroll = true;
        drop(app.update(Message::Next));
        drop(app.update(Message::Security(Unlock::Tpm)));
        capture(&app, "03-tpm");
        drop(app.update(Message::Security(Unlock::Password)));
        drop(app.update(Message::Password("test only".into())));
        drop(app.update(Message::Repeat("test".into())));
        drop(app.update(Message::Quality(app.revision, 4, String::new())));
        capture(&app, "04-mismatch");
        drop(app.update(Message::Repeat("test only".into())));
        drop(app.update(Message::Review));
        app.erase_after = Some(std::time::Instant::now());
        capture(&app, "05-confirm");
        drop(app.update(Message::Erase));
        app.progress = 0.15;
        capture(&app, "06-progress");
        drop(app.update(status("handoff", "")));
        capture(&app, "07-handoff");
        drop(app.update(status("finished", "")));
        app.apps = Apps::Ready;
        capture(&app, "08-ready");
        app.apps = Apps::Installing;
        app.key = "example0-example1-example2-example3-example4-example5-example6-example7".into();
        // Exercise the actual 180px QR footprint, never render a real secret.
        app.qr = Some(widget::image::Handle::from_rgba(
            180,
            180,
            vec![255; 180 * 180 * 4],
        ));
        capture(&app, "09-recovery");
        app.page = Page::Offline;
        capture(&app, "10-offline");
        app.disks.clear();
        app.page = Page::Disks;
        capture(&app, "11-empty");
    }
}
