//! A page shell modelled on cosmic-initial-setup. Keep the title and actions
//! outside the scrollable area, even at fractional scale or in a long locale.
use super::*;
use cosmic::iced::{Alignment, Color, Length::Fill};
use cosmic::theme;
use cosmic::widget::{button, column, container, icon, list, row, settings, space, text};

pub const WINDOW: Size = Size::new(800., 620.);
const CONTENT: f32 = 536.;
type View<'a> = Element<'a, Message>;

fn horizon(height: f32, active: &cosmic::Theme, installed: bool) -> View<'static> {
    let ink = |color: Color| {
        let [r, g, b, _] = color.into_rgba8();
        format!("#{r:02x}{g:02x}{b:02x}")
    };
    let svg = include_str!("horizon.svg")
        .replace("#SKY", if installed { "#773f65" } else { "#132138" })
        .replace("#DAWN", if installed { "#de7363" } else { "#314966" })
        .replace("#TRAIL", if installed { "1" } else { "0" })
        .replace("#ACCENT", &ink(active.cosmic().accent_color().into()))
        .replace("#INK", &ink(active.cosmic().on_bg_color().into()));
    widget::svg(widget::svg::Handle::from_memory(svg.into_bytes()))
        .width(Fill)
        .height(height)
        .into()
}

fn lead(message: &str) -> View<'_> {
    text::body(tr(message)).center().width(Fill).into()
}

fn note<'a>(icon_name: &'static str, message: &'a str) -> View<'a> {
    row::with_capacity(2)
        .spacing(theme::spacing().space_xxs)
        .push(icon::from_name(icon_name).size(16))
        .push(text::body(tr(message)).width(Fill))
        .into()
}

fn device(disk: &Disk) -> (String, String, &'static str) {
    let transport = match disk.3.as_str() {
        "nvme" => "NVMe",
        "sata" => "SATA",
        "usb" => "USB",
        "virtio" => "VirtIO",
        _ => &disk.3,
    };
    let icon = match disk.3.as_str() {
        "usb" => "drive-harddisk-usb-symbolic",
        "nvme" => "drive-harddisk-solidstate-symbolic",
        _ => "drive-harddisk-system-symbolic",
    };
    let name = match disk.2.trim() {
        "" if transport == "VirtIO" => tr("Virtual disk"),
        "" => tr("Disk"),
        model => model,
    };
    let capacity = if disk.4 >= 1_000_000_000_000 {
        format!("{:.2} TB", disk.4 as f64 / 1e12)
    } else {
        format!("{:.1} GB", disk.4 as f64 / 1e9)
    };
    let mut details = vec![capacity];
    if !transport.is_empty() {
        details.push(transport.to_owned());
    }
    details.push(format!("/dev/{}", disk.0));
    if disk.5 {
        details.push(tr("Contains data").into());
    }
    (name.to_owned(), details.join("  ·  "), icon)
}

impl Installer {
    pub fn wizard(&self, active: &cosmic::Theme) -> View<'_> {
        let s = active.cosmic().spacing;
        let compact = self.viewport.height < 520.;
        let narrow = self.viewport.width < 450.;
        let padding = if compact || narrow {
            s.space_xs
        } else {
            s.space_l
        };
        let centered = matches!(
            self.page,
            Page::Welcome
                | Page::Cover
                | Page::Loading
                | Page::Working
                | Page::Failed
                | Page::Offline
        ) || (self.page == Page::Done && self.key.is_empty());
        let mut body = column::with_capacity(10)
            .width(Fill)
            .spacing(
                if compact || (self.page == Page::Done && !self.key.is_empty()) {
                    s.space_xxs
                } else {
                    s.space_s
                },
            )
            .align_x(Alignment::Center);
        let mut actions = row::with_capacity(4)
            .width(Fill)
            .align_y(Alignment::Center)
            .spacing(s.space_xxs);
        let back = button::standard(tr("Back")).on_press(Message::Back);
        if self.page == Page::Disks {
            actions = actions.push(button::link(tr("Refresh")).on_press(Message::Refresh));
        }
        if !narrow {
            actions = actions.push(space::horizontal());
        }
        let mut has_actions = true;
        let mut title = "";
        let art = || {
            horizon(
                (self.viewport.height * 0.30).clamp(76., 176.),
                active,
                self.page == Page::Done,
            )
        };
        match self.page {
            Page::Background => return space::horizontal().into(),
            Page::Loading => {
                has_actions = false;
                body = body
                    .push(widget::indeterminate_circular())
                    .push(lead("Checking the live session…"));
            }
            Page::Welcome => {
                body = body.push(art())
                    .push(text::title1(tr("Welcome to COSMIC")).center())
                    .push(lead("Try the desktop from this drive or install COSMIC on your computer. You won’t need an internet connection or a restart."))
                    .push(text::caption(tr("To install later, open Install COSMIC in Applications.")).center());
                actions = actions
                    .push(button::standard(tr("Try COSMIC")).on_press(Message::Close))
                    .push(button::suggested(tr("Install COSMIC")).on_press(Message::Refresh));
            }
            Page::Disks => {
                title = "Choose a disk";
                body = body.push(lead(
                    "Installation uses the whole disk. You’ll confirm before anything is erased.",
                ));
                if !self.error.is_empty() {
                    body = body.push(note("dialog-warning-symbolic", &self.error));
                }
                if self.disks.is_empty() {
                    body = body.push(note(
                        "drive-harddisk-system-symbolic",
                        "No target disks found. Connect a disk and refresh.",
                    ));
                } else {
                    let mut disks = widget::list_column().list_item_padding([s.space_s, s.space_m]);
                    for (i, disk) in self.disks.iter().enumerate() {
                        let (name, details, glyph) = device(disk);
                        let item =
                            settings::item::builder(name).icon(icon::from_name(glyph).size(24));
                        if disk.6.is_empty() {
                            let selected = self.selection == Some(i);
                            let radio = widget::radio(
                                space::horizontal().width(0),
                                i,
                                self.selection,
                                Message::Choose,
                            )
                            .spacing(0);
                            let item = item.description(details).control(radio);
                            disks = disks.add(
                                list::button(item)
                                    .selected(selected)
                                    .on_press(Message::Choose(i)),
                            );
                        } else {
                            let item = item.description(format!("{details}\n{}", tr(&disk.6)));
                            disks = disks.add(
                                item.control(icon::from_name("dialog-warning-symbolic").size(16)),
                            );
                        }
                    }
                    body = body.push(disks);
                }
                actions = actions.push(back).push(
                    button::suggested(tr("Next"))
                        .on_press_maybe(self.target().map(|_| Message::Next)),
                );
            }
            Page::Security => {
                title = "Disk encryption";
                body = body.push(self.security());
                actions = actions.push(back).push(
                    button::suggested(tr("Review"))
                        .on_press_maybe(self.valid().then_some(Message::Review)),
                );
            }
            Page::Confirm => {
                title = "Erase this entire disk?";
                if let Some(d) = self.target() {
                    let (name, details, glyph) = device(d);
                    let method = tr(match self.unlock {
                        Unlock::Plain => "Not encrypted",
                        Unlock::Password => "LUKS with passphrase",
                        Unlock::Tpm => "LUKS with TPM 2.0",
                    });
                    let summary = widget::list_column()
                        .list_item_padding([s.space_s, s.space_m])
                        .add(
                            settings::item::builder(name)
                                .icon(icon::from_name(glyph).size(24))
                                .description(details)
                                .control(space::horizontal().width(0)),
                        )
                        .add(settings::item(tr("File system"), text::body("Btrfs")))
                        .add(settings::item(tr("Disk encryption"), text::body(method)));
                    body = body.push(note("dialog-warning-symbolic", "All partitions, files and operating systems on this disk will be permanently deleted. Close files on the disk before proceeding. This cannot be undone."))
                        .push(summary);
                    if self.enroll {
                        body = body.push(lead("Enroll the COSMIC Secure Boot key on restart"));
                    } else if !self.secure_boot.2 {
                        body = body.push(text::caption(tr("This image is unsigned. Keep Secure Boot off to boot the installed system.")).center());
                    }
                }
                actions = actions.push(back).push(
                    button::destructive(tr("Erase disk and install"))
                        .on_press_maybe(self.can_erase().then_some(Message::Erase)),
                );
            }
            Page::Working => {
                has_actions = false;
                let progress = self.progress.clamp(0., 1.);
                body = body.push(art()).push(text::title2(tr("Installing COSMIC")))
                    .push(settings::item(tr(&self.step), text::heading(format!("{:.0}%", progress * 100.))))
                    .push(widget::determinate_linear(progress).width(Fill))
                    .push(lead("Keep the installation drive connected. You can set up your account while COSMIC installs."));
            }
            Page::Cover => {
                has_actions = false;
                body = body
                    .push(art())
                    .push(text::title2(tr("Starting account setup")).center())
                    .push(lead(
                        "COSMIC will keep installing while you create your account.",
                    ));
            }
            Page::Done => {
                if self.key.is_empty() {
                    body = body
                        .push(art())
                        .push(text::title1(tr("COSMIC is installed")).center());
                } else {
                    title = "COSMIC is installed";
                    body = body.push(self.recovery());
                }
                body = body.push(lead(
                    "Remove the installation drive. You can keep working without restarting.",
                ));
                if self.apps != Apps::None {
                    if self.apps == Apps::Installing {
                        body = body.push(widget::indeterminate_linear().width(Fill));
                    }
                    body = body.push(text::caption(self.apps.description()).center());
                }
                let ready = !self.busy && (self.key.is_empty() || self.saved);
                actions = actions
                    .push(
                        button::standard(tr("Restart now"))
                            .on_press_maybe(ready.then_some(Message::Acknowledge(true))),
                    )
                    .push(
                        button::suggested(tr("Keep using COSMIC"))
                            .on_press_maybe(ready.then_some(Message::Acknowledge(false))),
                    );
            }
            Page::Failed | Page::Offline => {
                let offline = self.page == Page::Offline;
                body = body
                    .push(icon::from_name("dialog-warning-symbolic").size(48))
                    .push(
                        text::title2(tr(if offline {
                            "Check installation status"
                        } else {
                            "Installation stopped"
                        }))
                        .center(),
                    );
                if offline {
                    body = body.push(lead("The installer lost contact with the system service. Reconnect to check its progress."));
                }
                actions = actions.push(button::standard(tr("Close")).on_press(Message::Close));
                if offline {
                    actions = actions.push(
                        button::suggested(tr("Reconnect"))
                            .on_press_maybe((!self.busy).then_some(Message::Poll)),
                    );
                }
            }
        }
        if !self.error.is_empty() && self.page != Page::Disks {
            body = body.push(lead(&self.error));
        }
        if !self.warning.is_empty() && matches!(self.page, Page::Working | Page::Done) {
            body = body.push(note("dialog-warning-symbolic", &self.warning));
        }
        let mut page = column::with_capacity(3)
            .spacing(if compact { s.space_xxs } else { s.space_s })
            .width(Fill);
        if !title.is_empty() {
            page = page.push(text::title2(tr(title)).width(Fill).center());
        }
        let content = widget::scrollable(
            container(body)
                .width(Fill)
                .padding([s.space_xxs, s.space_m]),
        )
        .id("wizard-body")
        .width(Fill);
        let body = if centered {
            container(content).center_y(Fill)
        } else {
            container(content).height(Fill)
        };
        page = page.push(body);
        if has_actions {
            let footer: View = if narrow {
                actions.wrap().into()
            } else {
                actions.into()
            };
            page = page.push(container(footer).width(Fill).padding([0, s.space_m]));
        }
        container(page.max_width(CONTENT + f32::from(s.space_m) * 2.))
            .padding(padding)
            .center_x(Fill)
            .height(Fill)
            .into()
    }

    fn security(&self) -> View<'_> {
        let s = theme::spacing();
        let tight = self.viewport.height < 520. && self.unlock == Unlock::Password && self.tpm;
        let mut choices = widget::list_column()
            .list_item_padding([if tight { s.space_xxxs } else { s.space_xxs }, s.space_s]);
        for (mode, label, description) in [
            (
                Unlock::Tpm,
                "Unlock automatically",
                "Use this computer’s TPM 2.0 to unlock the encrypted disk.",
            ),
            (
                Unlock::Password,
                "Unlock with a passphrase",
                "Enter a passphrase each time you start your computer.",
            ),
            (
                Unlock::Plain,
                "Do not encrypt the disk",
                "Anyone with the disk can read your files.",
            ),
        ] {
            if mode == Unlock::Tpm && !self.tpm {
                continue;
            }
            let mut option = settings::item::builder(tr(label));
            if !tight || mode == self.unlock {
                option = option.description(tr(description));
            }
            let choice = option.radio(mode, Some(self.unlock), Message::Security);
            choices = choices.add(choice);
        }
        let mut body = column::with_capacity(9)
            .width(Fill)
            .spacing(s.space_xxs)
            .push(choices);
        if self.unlock == Unlock::Password {
            let hint = if !self.feedback.is_empty() {
                &self.feedback
            } else {
                match self.strength {
                    0 if self.password.is_empty() => {
                        "Use several unrelated words for a stronger passphrase."
                    }
                    0 => "Checking passphrase…",
                    1 => "Choose a stronger passphrase.",
                    2 => "Weak passphrase",
                    3 | 4 => "Strong passphrase",
                    _ => "Excellent passphrase",
                }
            };
            let mut repeat = widget::secure_input(
                tr("Repeat passphrase"),
                &self.repeat,
                Some(Message::Reveal(1)),
                !self.visible[1],
            )
            .on_input(Message::Repeat);
            let mismatch = !self.repeat.is_empty() && self.password != self.repeat;
            if mismatch {
                repeat = repeat.error(tr("Passphrases do not match."));
            }
            body = body
                .push(
                    widget::secure_input(
                        tr("Passphrase"),
                        &self.password,
                        Some(Message::Reveal(0)),
                        !self.visible[0],
                    )
                    .on_input(Message::Password),
                )
                .push(
                    column::with_capacity(2)
                        .spacing(s.space_xxxs)
                        .push(widget::determinate_linear(self.strength as f32 / 5.).width(Fill))
                        .push(text::caption(tr(hint))),
                )
                .push(repeat);
            if mismatch {
                body = body.push(text::caption(tr("Passphrases do not match.")));
            }
        }
        if self.unlock != Unlock::Plain {
            body = body.push(text::caption(tr(
                "After setup, sign in and save your recovery key before shutting down.",
            )));
        }
        let (enabled, enrolled, signed) = self.secure_boot;
        if signed && !enrolled {
            body = body.push(
                widget::checkbox(self.enroll)
                    .label(tr("Enroll the COSMIC Secure Boot key on restart"))
                    .on_toggle(Message::Enroll),
            );
            if self.enroll {
                body = body.push(text::caption(tr(
                    "In the firmware prompt, choose Enroll MOK and enter the password cosmic.",
                )));
            }
        } else if signed && enabled {
            body = body.push(text::caption(tr(
                "Secure Boot is enabled. The COSMIC key is enrolled.",
            )));
        }
        body.into()
    }

    fn recovery(&self) -> View<'_> {
        let s = theme::spacing();
        let mut info = column::with_capacity(4)
            .width(Fill)
            .spacing(s.space_xxs)
            .push(text::heading(tr("Save this recovery key somewhere safe")))
            .push(text::body(tr(
                "You may need it to unlock your disk. It will be forgotten when you continue.",
            )))
            .push(
                text::monotext(self.key.as_str())
                    .wrapping(iced::widget::text::Wrapping::WordOrGlyph),
            )
            .push(
                button::standard(tr(if self.copied {
                    "Copied to clipboard"
                } else {
                    "Copy recovery key"
                }))
                .on_press(Message::Copy),
            );
        let panel: View = if let Some(code) = &self.qr {
            let qr = widget::image(code.clone());
            if self.viewport.width < 580. {
                info = info.push(qr);
                info.into()
            } else {
                row::with_capacity(2)
                    .spacing(s.space_m)
                    .align_y(Alignment::Center)
                    .push(info)
                    .push(qr)
                    .into()
            }
        } else {
            info.into()
        };
        column::with_capacity(3).spacing(s.space_xxs)
            .push(widget::list_column().list_item_padding(s.space_s).add(panel))
            .push(text::caption(tr("Scan with a trusted device or store the key in a password manager. The clipboard is not a backup.")))
            .push(widget::checkbox(self.saved).label(tr("I saved my recovery key")).on_toggle(Message::Saved)).into()
    }
}
