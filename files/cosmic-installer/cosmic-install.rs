//! Unprivileged client. The system service owns the transaction across logout.
use cosmic::app::{Core, Task};
use cosmic::iced::{self, window, Size};
#[path = "installer/apps.rs"]
mod apps;
#[path = "installer/locale.rs"]
mod locale;
#[path = "installer/view.rs"]
mod view;
use apps::Apps;
use cosmic::widget;
use cosmic::{Application, ApplicationExt, Element};
use locale::tr;
use std::collections::HashMap;
use std::time::Duration;
use zbus::zvariant::Value;

const BUS: &str = "dev.cosmonaut.Installer1";
const PATH: &str = "/dev/cosmonaut/Installer";
type Disk = (String, String, String, String, u64, bool, String);
type Status = (String, String, f64, String, bool, String);

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Unlock {
    Plain,
    Tpm,
    Password,
}
#[derive(Clone, Copy, PartialEq, Eq)]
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
    viewport: Size,
    page: Page,
    visible: [bool; 2],
    erase_after: Option<std::time::Instant>,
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
    Next,
    Reveal(usize),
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
    Notified(Apps),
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
        move |_| cosmic::Action::App(Message::Notified(apps)),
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
impl Installer {
    fn target(&self) -> Option<&Disk> {
        self.selection
            .and_then(|i| self.disks.get(i))
            .filter(|d| d.6.is_empty())
    }
    fn can_erase(&self) -> bool {
        self.page == Page::Confirm
            && self.valid()
            && !self.busy
            && self
                .erase_after
                .is_some_and(|t| t <= std::time::Instant::now())
    }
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
        self.core
            .main_window_id()
            .map_or_else(Task::none, |id| window::set_mode(id, mode))
    }
    fn forget_password(&mut self) {
        self.visible = [false; 2];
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
    fn init(mut core: Core, _: ()) -> (Self, Task<Message>) {
        core.window.show_headerbar = false;
        core.window.show_close = false;
        core.window.show_maximize = false;
        core.window.show_minimize = false;
        let mut app = Self {
            core,
            viewport: view::WINDOW,
            visible: [false; 2],
            erase_after: None,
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
        let title = app.set_window_title(tr("Install COSMIC").to_string(), window::Id::RESERVED);
        (app, Task::batch([title, send(Request::Poll)]))
    }
    fn on_window_resize(&mut self, _: window::Id, width: f32, height: f32) {
        self.viewport = Size::new(width, height);
    }
    fn on_escape(&mut self) -> Task<Message> {
        self.update(Message::Back)
    }
    fn subscription(&self) -> iced::Subscription<Message> {
        window::close_requests().map(|_| Message::Close)
    }
    fn update(&mut self, msg: Message) -> Task<Message> {
        let previous = self.page;
        let task = self.handle(msg);
        if self.page != previous {
            self.visible = [false; 2];
            // Don't carry a scrolled list or focused Next button into review.
            return Task::batch([
                task,
                iced::widget::operation::snap_to(
                    "wizard-body",
                    iced::widget::scrollable::RelativeOffset::START,
                ),
                iced::widget::operation::focus("clear-wizard-focus"),
            ]);
        }
        task
    }
    fn view(&self) -> Element<'_, Message> {
        self.wizard(&cosmic::theme::active())
    }
}
impl Installer {
    fn handle(&mut self, msg: Message) -> Task<Message> {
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
            Message::Refresh if !self.busy && matches!(self.page, Page::Welcome | Page::Disks) => {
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
            Message::Choose(i)
                if self.page == Page::Disks
                    && self.disks.get(i).is_some_and(|d| d.6.is_empty()) =>
            {
                self.selection = Some(i);
                self.error.clear();
            }
            Message::Next if self.page == Page::Disks && self.target().is_some() => {
                self.page = Page::Security;
            }
            Message::Reveal(i) if self.page == Page::Security && i < 2 => {
                self.visible[i] = !self.visible[i];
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
            Message::Security(mode) if self.page == Page::Security && self.unlock != mode => {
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
            Message::Review
                if self.page == Page::Security && self.valid() && self.target().is_some() =>
            {
                self.page = Page::Confirm;
                // Review and Erase share a fixed footer. Absorb double clicks.
                self.erase_after = Some(std::time::Instant::now() + Duration::from_millis(600));
                return later(600, Message::Tick);
            }
            Message::Erase if self.can_erase() => {
                let Some(d) = self.target().cloned() else {
                    return Task::none();
                };
                self.page = Page::Working;
                self.busy = true;
                self.step = "Preparing the disk".into();
                self.error.clear();
                return send(Request::Erase(
                    d.0,
                    d.1,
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
            Message::Notified(result)
                if self.page == Page::Background && result != Apps::Installing =>
            {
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
                // Wayland cannot hide a mapped toplevel via set_visible. Drop
                // the surface but keep the event loop for the final notification.
                let close = self
                    .core
                    .main_window_id()
                    .map_or_else(Task::none, window::close);
                return Task::batch([close, notify(self.apps)]);
            }
            Message::Close
                if matches!(self.page, Page::Working | Page::Cover | Page::Background) => {}
            Message::Close if self.page == Page::Done => {
                return self.handle(Message::Acknowledge(false))
            }
            Message::Closed(_) | Message::Close => return iced::exit(),
            _ => {}
        }
        Task::none()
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
        cosmic::app::Settings::default()
            .size(view::WINDOW)
            .exit_on_close(false)
            .size_limits(iced::Limits::NONE.min_width(320.).min_height(280.)),
        (),
    )
}
