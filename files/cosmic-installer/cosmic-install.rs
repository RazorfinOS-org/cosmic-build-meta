//! Unprivileged client. The system service owns the transaction across logout.
use cosmic::app::{Core, Task};
use cosmic::iced::{Length, Size};
use cosmic::widget::{self, button, column, row, text};
use cosmic::{Application, ApplicationExt, Element};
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
    Done,
    Failed,
    Offline,
}

struct Installer {
    core: Core,
    page: Page,
    disks: Vec<Disk>,
    selection: Option<usize>,
    tpm: bool,
    unlock: Unlock,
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
    Acknowledge,
    Closed,
    Poll,
    Status(Status),
    Loaded(Vec<Disk>, bool),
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
    Erase(String, String, Unlock, String),
    Acknowledge,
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
            ));
        }
        Request::Erase(name, ident, unlock, password) => {
            let mut options = HashMap::new();
            options.insert("encrypt", Value::from(unlock != Unlock::Plain));
            if unlock == Unlock::Password {
                options.insert("unlock", Value::from("passphrase"));
                options.insert("passphrase", Value::from(password.as_str()));
            }
            let _: () = proxy.call("Install", &(name, ident, options)).await?;
        }
        Request::Acknowledge => {
            let _: () = proxy.call("Acknowledge", &()).await?;
            return Ok(Message::Closed);
        }
        Request::Poll => {}
    }
    Ok(Message::Status(proxy.call("GetStatus", &()).await?))
}
fn send(req: Request) -> Task<Message> {
    Task::perform(request(req), |r| {
        cosmic::Action::App(r.unwrap_or_else(|e| Message::Error(e.to_string())))
    })
}
fn disk_name(d: &Disk) -> String {
    format!(
        "{}  ·  {:.1} GB  ·  {}  ·  /dev/{}",
        d.2,
        d.4 as f64 / 1e9,
        d.3,
        d.0
    )
}
impl Installer {
    fn valid(&self) -> bool {
        match self.unlock {
            Unlock::Plain => true,
            Unlock::Tpm => self.tpm,
            Unlock::Password => !self.password.is_empty() && self.password == self.repeat,
        }
    }
    fn forget_password(&mut self) {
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
            unlock: Unlock::Plain,
            password: String::new(),
            repeat: String::new(),
            step: String::new(),
            progress: 0.,
            key: String::new(),
            warning: String::new(),
            error: String::new(),
            busy: true,
        };
        let title = app.set_window_title("Install COSMIC".to_string());
        (app, Task::batch([title, send(Request::Poll)]))
    }
    fn update(&mut self, msg: Message) -> Task<Message> {
        match msg {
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
            Message::Loaded(disks, tpm) => {
                self.busy = false;
                self.disks = disks;
                self.tpm = tpm;
                self.unlock = if tpm { Unlock::Tpm } else { Unlock::Password };
                self.page = Page::Disks;
            }
            Message::Choose(i) if self.page == Page::Disks && self.disks[i].6.is_empty() => {
                self.selection = Some(i);
                self.page = Page::Security;
            }
            Message::Back => {
                self.page = match self.page {
                    Page::Confirm => Page::Security,
                    Page::Security => {
                        self.forget_password();
                        Page::Disks
                    }
                    Page::Disks => Page::Welcome,
                    _ => return Task::none(),
                };
            }
            Message::Security(mode) => {
                self.forget_password();
                self.unlock = mode;
            }
            Message::Password(s) => self.password = s,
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
                self.step = "Preparing the disk…".into();
                self.repeat = String::new();
                self.error.clear();
                return send(Request::Erase(
                    d.0.clone(),
                    d.1.clone(),
                    self.unlock,
                    std::mem::take(&mut self.password),
                ));
            }
            Message::Status((state, step, progress, key, mok, note)) => {
                self.busy = false;
                self.error.clear();
                self.step = step;
                self.progress = progress as f32;
                match state.as_str() {
                    "idle" => {
                        self.page = Page::Welcome;
                        self.error = note;
                    }
                    "preparing" | "installing" => {
                        self.page = Page::Working;
                        return Task::perform(
                            async { tokio::time::sleep(Duration::from_millis(750)).await },
                            |_| cosmic::Action::App(Message::Poll),
                        );
                    }
                    "finished" => {
                        self.key = key;
                        self.warning = note;
                        if mok {
                            self.warning.push_str(" On the next boot, enroll the COSMIC key using the password cosmic.");
                        }
                        self.page = Page::Done;
                    }
                    _ => {
                        self.page = Page::Failed;
                        self.error = note;
                    }
                }
            }
            Message::Acknowledge if self.page == Page::Done && !self.busy => {
                self.busy = true;
                return send(Request::Acknowledge);
            }
            Message::Error(error) => {
                self.busy = false;
                self.page = Page::Offline;
                self.error = error;
            }
            Message::Closed | Message::Close => {
                if let Some(id) = self.core.main_window_id() {
                    return cosmic::iced::window::close(id);
                }
            }
            _ => {}
        }
        Task::none()
    }
    fn view(&self) -> Element<'_, Message> {
        let mut body = column::with_capacity(12).spacing(16).width(Length::Fill);
        let mut actions = row::with_capacity(4).spacing(12);
        let back = button::standard("Back").on_press(Message::Back);
        match self.page {
            Page::Loading => body = body.push(text::title2("Checking the live session…")),
            Page::Welcome => {
                body = body.push(widget::icon::from_name("computer-symbolic").size(56))
                    .push(text::title1("Welcome to COSMIC"))
                    .push(text::body("Explore the desktop from this drive, or move the running system to your computer. No internet connection or restart is needed."))
                    .push(text::body("If you try it first, open Install COSMIC in Applications when you're ready."));
                actions = actions
                    .push(button::standard("Try COSMIC").on_press(Message::Close))
                    .push(button::suggested("Install COSMIC").on_press(Message::Refresh));
            }
            Page::Disks => {
                body = body.push(text::title2("Choose a disk")).push(text::body(
                    "Installation uses the whole disk. You’ll confirm before anything is erased.",
                ));
                if self.disks.is_empty() {
                    body = body.push(text::body(
                        "No target disks found. Connect a disk and refresh.",
                    ));
                }
                for (i, d) in self.disks.iter().enumerate() {
                    body = body.push(
                        button::standard(disk_name(d))
                            .on_press_maybe(d.6.is_empty().then_some(Message::Choose(i))),
                    );
                    if !d.6.is_empty() {
                        body = body.push(text::caption(d.6.as_str()));
                    } else if d.5 {
                        body = body.push(text::caption("Contains data"));
                    }
                }
                actions = actions
                    .push(back)
                    .push(button::standard("Refresh").on_press(Message::Refresh));
            }
            Page::Security => {
                body = body.push(text::title2("Unlock at startup"));
                for (mode, label) in [
                    (Unlock::Tpm, "Encrypt · unlock automatically with TPM 2.0"),
                    (Unlock::Password, "Encrypt · enter a passphrase"),
                    (Unlock::Plain, "Do not encrypt the disk"),
                ] {
                    if mode == Unlock::Tpm && !self.tpm {
                        continue;
                    }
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
                            widget::text_input("Passphrase", &self.password)
                                .password()
                                .on_input(Message::Password),
                        )
                        .push(
                            widget::text_input("Repeat passphrase", &self.repeat)
                                .password()
                                .on_input(Message::Repeat),
                        );
                    if !self.repeat.is_empty() && !self.valid() {
                        body = body.push(text::caption("Passphrases do not match."));
                    }
                }
                if self.unlock != Unlock::Plain {
                    body = body.push(text::body(
                        "After setup, sign in and save your recovery key before shutting down.",
                    ));
                }
                actions = actions.push(back).push(
                    button::suggested("Review")
                        .on_press_maybe(self.valid().then_some(Message::Review)),
                );
            }
            Page::Confirm => {
                let d = &self.disks[self.selection.unwrap()];
                body = body.push(text::title2("Erase this entire disk?"))
                    .push(text::heading(disk_name(d)))
                    .push(text::body("All partitions, files and operating systems on this disk will be permanently deleted. Close files on the disk before proceeding. This cannot be undone."))
                    .push(text::body(match self.unlock { Unlock::Plain => "Btrfs · Not encrypted", Unlock::Password => "Btrfs · LUKS with passphrase", Unlock::Tpm => "Btrfs · LUKS with TPM 2.0" }));
                actions = actions
                    .push(back)
                    .push(button::destructive("Erase disk and install").on_press(Message::Erase));
            }
            Page::Working => {
                body = body.push(text::title2("Installing COSMIC"))
                    .push(text::body(self.step.as_str())).push(widget::determinate_linear(self.progress))
                    .push(text::body("Keep the installation drive connected. Account setup starts while your system moves to disk. Sign in to see the final result."));
            }
            Page::Done => {
                body = body.push(text::title2("COSMIC is installed"))
                    .push(text::body("Remove the installation drive. You can keep working without restarting. Applications may still be downloading."));
                if !self.key.is_empty() {
                    body = body.push(text::heading("Save this recovery key somewhere safe"))
                        .push(text::body("You may need it to unlock your disk. It will be forgotten when you continue."))
                        .push(text::body(self.key.as_str()));
                }
                if !self.warning.is_empty() {
                    body = body.push(text::body(self.warning.as_str()));
                }
                actions = actions.push(
                    button::suggested(if self.key.is_empty() {
                        "Keep using COSMIC"
                    } else {
                        "I saved my key · Keep using COSMIC"
                    })
                    .on_press(Message::Acknowledge),
                );
            }
            Page::Failed => body = body.push(text::title2("Installation stopped")),
            Page::Offline => {
                body = body.push(text::title2("Check installation status"));
                actions = actions.push(button::suggested("Reconnect").on_press(Message::Poll));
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
// Run only against scripts/installer_bus_test.py on a private session bus.
#[cfg(test)]
#[tokio::test]
#[ignore]
async fn installer_protocol() -> zbus::Result<()> {
    let connection = zbus::Connection::session().await?;
    let proxy = zbus::Proxy::new(&connection, "dev.cosmonaut.InstallerTest", PATH, BUS).await?;
    let Message::Loaded(disks, false) = request_on(&proxy, Request::Disks).await? else {
        panic!("unexpected disk list or TPM");
    };
    assert_eq!(disks.len(), 1);
    let (name, ident, _, _, size, _, _) = &disks[0];
    assert_eq!(name, "fixture");
    assert_eq!(*size, 40 << 30);
    let erase =
        |secret: &str| Request::Erase(name.clone(), ident.clone(), Unlock::Password, secret.into());
    assert!(request_on(&proxy, erase("short")).await.is_err());
    request_on(&proxy, erase("Test-only!wombat-7_tessera")).await?;
    let Message::Status((state, _, _, key, _, _)) = request_on(&proxy, Request::Poll).await? else {
        panic!("expected status");
    };
    assert_eq!(state, "finished");
    assert!(!key.is_empty());
    assert!(matches!(
        request_on(&proxy, Request::Acknowledge).await?,
        Message::Closed
    ));
    Ok(())
}

fn main() -> cosmic::iced::Result {
    cosmic::app::run::<Installer>(
        cosmic::app::Settings::default().size(Size::new(720., 540.)),
        (),
    )
}
