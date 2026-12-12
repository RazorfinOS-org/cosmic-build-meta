//! Unprivileged client. The system service owns the transaction across logout.
use cosmic::app::{Core, Task};
use cosmic::iced::{self, window, Length, Size};
#[path = "installer/apps.rs"]
mod apps;
#[path = "installer/locale.rs"]
mod locale;
use apps::Apps;
use cosmic::widget::{self, button, column, row, text};
use cosmic::{Application, ApplicationExt, Element};
use locale::tr;
use std::collections::HashMap;
use std::time::Duration;
use zbus::zvariant::Value;

const BUS: &str = "dev.cosmonaut.Installer1";
const PATH: &str = "/dev/cosmonaut/Installer";
type Disk = (String, String, String, String, u64, bool, String);
type Status = (String, String, f64, String, bool, String);

#[derive(Clone, Copy, Debug, PartialEq)]
enum Unlock {
    Plain,
    Tpm,
    Password,
}
#[derive(PartialEq)]
enum Page {
    Loading,
    Welcome,
    Disks,
    Security,
    Confirm,
    Working,
    Cover,
    Done,
    Background,
    Failed,
    Offline,
}

struct Installer {
    core: Core,
    page: Page,
    disks: Vec<Disk>,
    selection: Option<usize>,
    tpm: bool,
    secure_boot: (bool, bool, bool),
    enroll: bool,
    unlock: Unlock,
    revision: u64,
    strength: u32,
    feedback: String,
    retry: bool,
    qr: Option<widget::image::Handle>,
    copied: bool,
    saved: bool,
    apps: Apps,
    cover_deadline: Option<std::time::Instant>,
    password: String,
    repeat: String,
    step: String,
    progress: f32,
    key: String,
    warning: String,
    error: String,
    busy: bool,
}

// Messages include passwords and recovery keys. Never derive Debug for them.
#[derive(Clone)]
enum Message {
    Refresh,
    Choose(usize),
    Back,
    Security(Unlock),
    Password(String),
    Repeat(String),
    Review,
    Erase,
    Close,
    Acknowledge(bool),
    Closed(bool),
    Copy,
    Saved(bool),
    Enroll(bool),
    Check(u64),
    Quality(u64, u32, String),
    Code(Option<widget::image::Handle>),
    Apps(Apps),
    Notified,
    Poll,
    Tick,
    Status(Status),
    Loaded(Vec<Disk>, bool, (bool, bool, bool)),
    Error(String),
}
impl std::fmt::Debug for Message {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_tuple("InstallerEvent")
            .field(&std::mem::discriminant(self))
            .finish()
    }
}

enum Request {
    Poll,
    Disks,
    Erase(String, String, Unlock, String, bool),
    Acknowledge(bool),
    Check(u64, String),
    Code,
}
async fn request(request: Request) -> zbus::Result<Message> {
    let connection = zbus::Connection::system().await?;
    let proxy = zbus::Proxy::new(&connection, BUS, PATH, BUS).await?;
    request_on(&proxy, request).await
}
async fn request_on(proxy: &zbus::Proxy<'_>, request: Request) -> zbus::Result<Message> {
    match request {
        Request::Disks => {
            let blocker: String = proxy.call("GetEncryptionBlocker", &()).await?;
            return Ok(Message::Loaded(
                proxy.call("GetDisks", &()).await?,
                blocker.is_empty(),
                proxy.call("GetSecureBootState", &()).await?,
            ));
        }
        Request::Check(revision, passphrase) => {
            let (level, reason): (u32, String) =
                proxy.call("CheckPassphrase", &(passphrase,)).await?;
            return Ok(Message::Quality(revision, level, reason));
        }
        Request::Code => {
            let (side, pixels): (u32, Vec<u8>) = proxy.call("RecoveryCode", &()).await?;
            let image = if (1..=1024).contains(&side) && pixels.len() == (side * side * 3) as usize
            {
                let rgba = pixels
                    .chunks_exact(3)
                    .flat_map(|rgb| [rgb[0], rgb[1], rgb[2], 255])
                    .collect::<Vec<_>>();
                Some(widget::image::Handle::from_rgba(side, side, rgba))
            } else {
                None
            };
            return Ok(Message::Code(image));
        }
        Request::Erase(name, ident, unlock, password, enroll) => {
            let mut options = HashMap::new();
            options.insert("secure-boot", Value::from(enroll));
            options.insert("encrypt", Value::from(unlock != Unlock::Plain));
            if unlock == Unlock::Password {
                options.insert("unlock", Value::from("passphrase"));
                options.insert("passphrase", Value::from(password.as_str()));
            }
            let _: () = proxy.call("Install", &(name, ident, options)).await?;
        }
        Request::Acknowledge(restart) => {
            let _: () = proxy.call("Acknowledge", &(restart,)).await?;
            return Ok(Message::Closed(restart));
        }
        Request::Poll => {}
    }
    Ok(Message::Status(proxy.call("GetStatus", &()).await?))
}
fn send(req: Request) -> Task<Message> {
    let check = if let Request::Check(id, _) = &req {
        Some(*id)
    } else {
        None
    };
    let code = matches!(req, Request::Code);
    Task::perform(request(req), move |r| {
        cosmic::Action::App(r.unwrap_or_else(|e| match check {
            Some(id) => Message::Quality(id, 0, "Cannot check the passphrase. Try again.".into()),
            None if code => Message::Code(None),
            None => Message::Error(e.to_string()),
        }))
    })
}
fn later(ms: u64, message: Message) -> Task<Message> {
    Task::perform(
        async move {
            tokio::time::sleep(Duration::from_millis(ms)).await;
            message
        },
        cosmic::Action::App,
    )
}
fn watch_apps(delay: u64) -> Task<Message> {
    Task::perform(
        async move {
            tokio::time::sleep(Duration::from_secs(delay)).await;
            Message::Apps(Apps::read().await)
        },
        cosmic::Action::App,
    )
}
fn notify(apps: Apps) -> Task<Message> {
    Task::perform(
        async move {
            let _ = apps.notify().await;
        },
        |_| cosmic::Action::App(Message::Notified),
    )
}
fn cover_ready() -> Task<Message> {
    Task::perform(
        async {
            // Give the compositor time to present the cover before switching VTs.
            tokio::time::sleep(Duration::from_millis(600)).await;
            if let Ok(bus) = zbus::Connection::system().await {
                let _ = bus
                    .call_method(Some(BUS), PATH, Some(BUS), "CoverReady", &())
                    .await;
            }
        },
        |_| cosmic::Action::App(Message::Tick),
    )
}
fn disk_name(d: &Disk) -> String {
    let capacity = format!("{:.1} GB", d.4 as f64 / 1e9);
    let path = format!("/dev/{}", d.0);
    [d.2.as_str(), &capacity, &d.3, &path]
        .into_iter()
        .filter(|field| !field.is_empty())
        .collect::<Vec<_>>()
        .join("  ·  ")
}
impl Installer {
    fn valid(&self) -> bool {
        match self.unlock {
            Unlock::Plain => true,
            Unlock::Tpm => self.tpm,
            Unlock::Password => {
                self.strength >= 2 && !self.password.is_empty() && self.password == self.repeat
            }
        }
    }
    fn mode(&mut self, mode: window::Mode) -> Task<Message> {
        self.core.window.show_headerbar = matches!(mode, window::Mode::Windowed);
        self.core
            .main_window_id()
            .map_or_else(Task::none, |id| window::set_mode(id, mode))
    }
    fn forget_password(&mut self) {
        self.revision += 1;
        self.strength = 0;
        self.feedback.clear();
        self.password = String::new();
        self.repeat = String::new();
    }
}
impl Application for Installer {
    type Executor = cosmic::executor::Default;
    type Flags = ();
    type Message = Message;
    const APP_ID: &'static str = "dev.cosmonaut.Installer";
    fn core(&self) -> &Core {
        &self.core
    }
    fn core_mut(&mut self) -> &mut Core {
        &mut self.core
    }
    fn init(core: Core, _: ()) -> (Self, Task<Message>) {
        let mut app = Self {
            core,
            page: Page::Loading,
            disks: vec![],
            selection: None,
            tpm: false,
            secure_boot: (false, false, false),
            enroll: false,
            unlock: Unlock::Plain,
            revision: 0,
            strength: 0,
            feedback: String::new(),
            retry: false,
            qr: None,
            copied: false,
            saved: false,
            apps: Apps::None,
            cover_deadline: None,
            password: String::new(),
            repeat: String::new(),
            step: String::new(),
            progress: 0.,
            key: String::new(),
            warning: String::new(),
            error: String::new(),
            busy: true,
        };
        let title = app.set_window_title(tr("Install COSMIC").to_string());
        (app, Task::batch([title, send(Request::Poll)]))
    }
    fn update(&mut self, msg: Message) -> Task<Message> {
        match msg {
            Message::Tick if self.page == Page::Welcome && !self.busy => {
                // An installation can also be initiated by a second client.
                self.busy = true;
                return send(Request::Poll);
            }
            Message::Tick if matches!(self.page, Page::Working | Page::Cover) && !self.busy => {
                self.busy = true;
                return send(Request::Poll);
            }
            Message::Poll if !self.busy => {
                self.busy = true;
                return send(Request::Poll);
            }
            Message::Refresh if !self.busy => {
                self.busy = true;
                self.error.clear();
                self.selection = None;
                self.page = Page::Loading;
                return send(Request::Disks);
            }
            Message::Loaded(disks, tpm, secure_boot) => {
                self.busy = false;
                self.disks = disks;
                self.tpm = tpm;
                self.secure_boot = secure_boot;
                if !self.retry || (self.unlock == Unlock::Tpm && !tpm) {
                    self.unlock = if tpm { Unlock::Tpm } else { Unlock::Plain };
                    self.enroll = secure_boot.2 && !secure_boot.1;
                }
                self.retry = false;
                self.page = Page::Disks;
            }
            Message::Choose(i) if self.page == Page::Disks && self.disks[i].6.is_empty() => {
                self.selection = Some(i);
                self.error.clear();
                self.page = Page::Security;
            }
            Message::Back => {
                self.page = match self.page {
                    Page::Confirm => Page::Security,
                    Page::Security => {
                        self.forget_password();
                        Page::Disks
                    }
                    Page::Disks => {
                        self.forget_password();
                        Page::Welcome
                    }
                    _ => return Task::none(),
                };
            }
            Message::Security(mode) if self.unlock != mode => {
                self.forget_password();
                self.unlock = mode;
            }
            Message::Enroll(enabled) => self.enroll = enabled,
            Message::Password(s) => {
                self.password = s;
                self.strength = 0;
                self.feedback.clear();
                self.revision += 1;
                if !self.password.is_empty() {
                    return later(300, Message::Check(self.revision));
                }
            }
            Message::Check(id) if id == self.revision && self.page == Page::Security => {
                return send(Request::Check(id, self.password.clone()));
            }
            Message::Quality(id, level, reason) if id == self.revision => {
                self.strength = level;
                self.feedback = reason;
            }
            Message::Repeat(s) => self.repeat = s,
            Message::Review if self.page == Page::Security && self.valid() => {
                self.page = Page::Confirm
            }
            Message::Erase if self.page == Page::Confirm && self.valid() && !self.busy => {
                let Some(d) = self.selection.and_then(|i| self.disks.get(i)) else {
                    return Task::none();
                };
                if !d.6.is_empty() {
                    return Task::none();
                }
                self.page = Page::Working;
                self.busy = true;
                self.step = "Preparing the disk".into();
                self.error.clear();
                return send(Request::Erase(
                    d.0.clone(),
                    d.1.clone(),
                    self.unlock,
                    self.password.clone(),
                    self.enroll,
                ));
            }
            Message::Status((state, step, progress, key, mok, note)) => {
                self.busy = false;
                self.error.clear();
                self.step = step;
                self.progress = progress as f32;
                let uncover = if self.page == Page::Cover && state != "handoff" {
                    self.cover_deadline = None;
                    self.mode(window::Mode::Windowed)
                } else {
                    Task::none()
                };
                if !matches!(state.as_str(), "preparing" | "idle") {
                    self.forget_password();
                }
                match state.as_str() {
                    "idle" if !note.is_empty() && self.page == Page::Working => {
                        self.retry = true;
                        self.busy = true;
                        self.selection = None;
                        self.error = note;
                        self.page = Page::Loading;
                        return send(Request::Disks);
                    }
                    "idle" => {
                        self.page = Page::Welcome;
                        self.error = note;
                        return later(1500, Message::Tick);
                    }
                    "handoff" if self.page != Page::Cover => {
                        self.page = Page::Cover;
                        self.cover_deadline =
                            Some(std::time::Instant::now() + Duration::from_secs(60));
                        return Task::batch([self.mode(window::Mode::Fullscreen), cover_ready()]);
                    }
                    "preparing" | "installing" | "handoff" => {
                        self.page = if state == "handoff" {
                            Page::Cover
                        } else {
                            Page::Working
                        };
                        self.warning = note;
                        return Task::batch([uncover, later(450, Message::Tick)]);
                    }
                    "finished" => {
                        self.key = key;
                        self.warning = note;
                        if mok {
                            self.warning.push_str(" On the next boot, enroll the COSMIC key using the password cosmic.");
                        }
                        self.page = Page::Done;
                        let qr = if self.key.is_empty() {
                            Task::none()
                        } else {
                            send(Request::Code)
                        };
                        return Task::batch([uncover, qr, watch_apps(0)]);
                    }
                    _ => {
                        self.page = Page::Failed;
                        self.error = note;
                        return uncover;
                    }
                }
            }
            Message::Code(image) if self.page == Page::Done => self.qr = image,
            Message::Saved(saved) => self.saved = saved,
            Message::Copy if self.page == Page::Done && !self.key.is_empty() => {
                self.copied = true;
                return iced::clipboard::write(self.key.clone());
            }
            Message::Apps(apps) => {
                self.apps = apps;
                if apps == Apps::Installing {
                    return watch_apps(3);
                }
                if self.page == Page::Background {
                    return notify(apps);
                }
            }
            Message::Notified if self.page == Page::Background && self.apps != Apps::Installing => {
                return iced::exit()
            }
            Message::Acknowledge(restart)
                if self.page == Page::Done && !self.busy && (self.key.is_empty() || self.saved) =>
            {
                self.busy = true;
                return send(Request::Acknowledge(restart));
            }
            Message::Error(_)
                if self.page == Page::Cover
                    && self
                        .cover_deadline
                        .is_some_and(|t| std::time::Instant::now() < t) =>
            {
                // Access is intentionally denied while tty2 is active. On a
                // failed handoff logind reactivates tty1 and polling resumes.
                self.busy = false;
                return later(750, Message::Tick);
            }
            Message::Error(error) => {
                self.busy = false;
                self.forget_password();
                self.page = Page::Offline;
                self.error = error;
                return self.mode(window::Mode::Windowed);
            }
            Message::Closed(false) if self.apps == Apps::Installing => {
                self.key = String::new();
                self.qr = None;
                self.page = Page::Background;
                return Task::batch([self.mode(window::Mode::Hidden), notify(self.apps)]);
            }
            Message::Closed(_) | Message::Close => return iced::exit(),
            _ => {}
        }
        Task::none()
    }
    fn view(&self) -> Element<'_, Message> {
        let mut body = column::with_capacity(12).spacing(16).width(Length::Fill);
        let mut actions = row::with_capacity(4).spacing(12);
        let back = button::standard(tr("Back")).on_press(Message::Back);
        match self.page {
            Page::Background => return widget::container(text::body("")).into(),
            Page::Cover => {
                let transition = column::with_capacity(3)
                    .spacing(16)
                    .align_x(iced::Alignment::Center)
                    .push(widget::icon::from_name("avatar-default-symbolic").size(64))
                    .push(text::title1(tr("Starting account setup")))
                    .push(text::body(tr(
                        "COSMIC will keep installing while you create your account.",
                    )));
                return widget::container(transition).center(Length::Fill).into();
            }
            Page::Loading => body = body.push(text::title2(tr("Checking the live session…"))),
            Page::Welcome => {
                body = body.push(widget::icon::from_name("computer-symbolic").size(56))
                    .push(text::title1(tr("Welcome to COSMIC")))
                    .push(text::body(tr("Explore the desktop from this drive, or move the running system to your computer. No internet connection or restart is needed.")))
                    .push(text::body(tr("If you try it first, open Install COSMIC in Applications when you're ready.")));
                actions = actions
                    .push(button::standard(tr("Try COSMIC")).on_press(Message::Close))
                    .push(button::suggested(tr("Install COSMIC")).on_press(Message::Refresh));
            }
            Page::Disks => {
                body = body
                    .push(text::title2(tr("Choose a disk")))
                    .push(text::body(tr(
                    "Installation uses the whole disk. You’ll confirm before anything is erased.",
                )));
                if self.disks.is_empty() {
                    body = body.push(text::body(tr(
                        "No target disks found. Connect a disk and refresh.",
                    )));
                }
                for (i, d) in self.disks.iter().enumerate() {
                    body = body.push(
                        button::standard(disk_name(d))
                            .on_press_maybe(d.6.is_empty().then_some(Message::Choose(i))),
                    );
                    if !d.6.is_empty() {
                        body = body.push(text::caption(d.6.as_str()));
                    } else if d.5 {
                        body = body.push(text::caption(tr("Contains data")));
                    }
                }
                actions = actions
                    .push(back)
                    .push(button::standard(tr("Refresh")).on_press(Message::Refresh));
            }
            Page::Security => {
                body = body.push(text::title2(tr("Unlock at startup")));
                if !self.tpm {
                    body = body.push(text::caption(tr(
                        "No TPM 2.0 detected. Use a passphrase to encrypt the disk.",
                    )));
                }
                for (mode, label) in [
                    (Unlock::Tpm, "Encrypt · unlock automatically with TPM 2.0"),
                    (Unlock::Password, "Encrypt · enter a passphrase"),
                    (Unlock::Plain, "Do not encrypt the disk"),
                ] {
                    if mode == Unlock::Tpm && !self.tpm {
                        continue;
                    }
                    let label = tr(label);
                    let label = if mode == self.unlock {
                        format!("✓  {label}")
                    } else {
                        label.to_owned()
                    };
                    body = body.push(button::standard(label).on_press(Message::Security(mode)));
                }
                if self.unlock == Unlock::Password {
                    body = body
                        .push(
                            widget::text_input(tr("Passphrase"), &self.password)
                                .password()
                                .on_input(Message::Password),
                        )
                        .push(
                            widget::text_input(tr("Repeat passphrase"), &self.repeat)
                                .password()
                                .on_input(Message::Repeat),
                        );
                    let hint = if !self.feedback.is_empty() {
                        self.feedback.as_str()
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
                    body = body
                        .push(widget::determinate_linear(self.strength as f32 / 5.0))
                        .push(text::caption(tr(hint)));
                    if !self.repeat.is_empty() && self.password != self.repeat {
                        body = body.push(text::caption(tr("Passphrases do not match.")));
                    }
                }
                let (enabled, enrolled, signed) = self.secure_boot;
                if signed && !enrolled {
                    body = body.push(
                        widget::checkbox(self.enroll)
                            .label(tr("Enroll the COSMIC Secure Boot key on restart"))
                            .on_toggle(Message::Enroll),
                    );
                    if self.enroll {
                        body = body.push(text::caption(tr("In the firmware prompt, choose Enroll MOK and enter the password cosmic.")));
                    }
                } else if !signed {
                    body = body.push(text::caption(tr("This image is unsigned. Keep Secure Boot off to boot the installed system.")));
                } else if enabled {
                    body = body.push(text::caption(tr(
                        "Secure Boot is enabled. The COSMIC key is enrolled.",
                    )));
                }
                if self.unlock != Unlock::Plain {
                    body = body.push(text::body(tr(
                        "After setup, sign in and save your recovery key before shutting down.",
                    )));
                }
                actions = actions.push(back).push(
                    button::suggested(tr("Review"))
                        .on_press_maybe(self.valid().then_some(Message::Review)),
                );
            }
            Page::Confirm => {
                let d = &self.disks[self.selection.unwrap()];
                body = body.push(text::title2(tr("Erase this entire disk?")))
                    .push(text::heading(disk_name(d)))
                    .push(text::body(tr("All partitions, files and operating systems on this disk will be permanently deleted. Close files on the disk before proceeding. This cannot be undone.")))
                    .push(text::body(tr(match self.unlock { Unlock::Plain => "Btrfs · Not encrypted", Unlock::Password => "Btrfs · LUKS with passphrase", Unlock::Tpm => "Btrfs · LUKS with TPM 2.0" })));
                actions = actions.push(back).push(
                    button::destructive(tr("Erase disk and install")).on_press(Message::Erase),
                );
            }
            Page::Working => {
                body = body.push(text::title2(tr("Installing COSMIC")))
                    .push(text::body(tr(self.step.as_str()))).push(widget::determinate_linear(self.progress))
                    .push(text::body(tr("Keep the installation drive connected. Account setup starts while your system moves to disk. Sign in to see the final result.")));
                if !self.warning.is_empty() {
                    body = body.push(text::body(self.warning.as_str()));
                }
            }
            Page::Done => {
                body = body
                    .push(text::title2(tr("COSMIC is installed")))
                    .push(text::body(tr(
                        "Remove the installation drive. You can keep working without restarting.",
                    )));
                if self.apps != Apps::None {
                    body = body.push(text::body(self.apps.description()));
                }
                if !self.key.is_empty() {
                    body = body.push(text::heading(tr("Save this recovery key somewhere safe")))
                        .push(text::body(tr("You may need it to unlock your disk. It will be forgotten when you continue.")))
                        .push(text::body(self.key.as_str()))
                        .push(button::standard(tr(if self.copied { "Copied to clipboard" } else { "Copy recovery key" })).on_press(Message::Copy));
                    if let Some(code) = &self.qr {
                        body = body.push(widget::image(code.clone()));
                    }
                    body = body.push(text::caption(tr("Scan with a trusted device or store the key in a password manager. The clipboard is not a backup.")))
                        .push(widget::checkbox(self.saved).label(tr("I saved my recovery key")).on_toggle(Message::Saved));
                }
                if !self.warning.is_empty() {
                    body = body.push(text::body(self.warning.as_str()));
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
            Page::Failed => body = body.push(text::title2(tr("Installation stopped"))),
            Page::Offline => {
                body = body.push(text::title2(tr("Check installation status")));
                actions = actions.push(button::suggested(tr("Reconnect")).on_press(Message::Poll));
            }
        }
        if !self.error.is_empty() {
            body = body.push(text::body(self.error.as_str()));
        }
        widget::scrollable(
            widget::container(body.push(actions))
                .padding(32)
                .width(Length::Fill),
        )
        .into()
    }
}
#[cfg(test)]
#[path = "installer/tests.rs"]
mod tests;

// Run only against scripts/installer_bus_test.py on a private session bus.
#[cfg(test)]
#[tokio::test]
#[ignore]
async fn installer_protocol() -> zbus::Result<()> {
    let connection = zbus::Connection::session().await?;
    let proxy = zbus::Proxy::new(&connection, "dev.cosmonaut.InstallerTest", PATH, BUS).await?;
    let Message::Loaded(disks, false, (_, false, false)) =
        request_on(&proxy, Request::Disks).await?
    else {
        panic!("unexpected disk list or TPM");
    };
    assert_eq!(disks.len(), 1);
    let (name, ident, _, _, size, _, _) = &disks[0];
    assert_eq!(name, "fixture");
    assert_eq!(*size, 40 << 30);
    let erase = |secret: &str| {
        Request::Erase(
            name.clone(),
            ident.clone(),
            Unlock::Password,
            secret.into(),
            false,
        )
    };
    assert!(matches!(
        request_on(&proxy, Request::Check(2, "short".into())).await?,
        Message::Quality(2, 1, _)
    ));
    assert!(request_on(&proxy, Request::Code).await.is_err());
    assert!(request_on(&proxy, erase("short")).await.is_err());
    request_on(&proxy, erase("Test-only!wombat-7_tessera")).await?;
    let Message::Status((state, _, _, key, _, _)) = request_on(&proxy, Request::Poll).await? else {
        panic!("expected status");
    };
    assert_eq!(state, "finished");
    assert!(!key.is_empty());
    assert!(matches!(
        request_on(&proxy, Request::Acknowledge(false)).await?,
        Message::Closed(false)
    ));
    Ok(())
}

fn main() -> cosmic::iced::Result {
    cosmic::app::run::<Installer>(
        cosmic::app::Settings::default().size(Size::new(720., 540.)),
        (),
    )
}
