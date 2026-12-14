//! Drive the native update loop without running its D-Bus tasks or creating a window.
use super::*;

fn status(state: &str, note: &str) -> Message {
    Message::Status((
        state.into(),
        String::new(),
        0.0,
        String::new(),
        false,
        note.into(),
    ))
}

fn disks() -> Message {
    Message::Loaded(
        vec![(
            "fixture".into(),
            "id".into(),
            "test".into(),
            "virtio".into(),
            40 << 30,
            false,
            String::new(),
        )],
        false,
        (false, false, false),
    )
}

#[test]
fn retry_retains_passphrase_but_not_disk_consent() {
    let (mut app, _) = Installer::init(Core::default(), ());
    for event in [
        disks(),
        Message::Choose(0),
        Message::Next,
        Message::Security(Unlock::Password),
        Message::Reveal(0),
        Message::Password("test only".into()),
        Message::Repeat("test only".into()),
    ] {
        drop(app.update(event));
    }
    let id = app.revision;
    drop(app.update(Message::Quality(id - 1, 5, String::new())));
    assert!(!app.valid());
    drop(app.update(Message::Quality(id, 4, String::new())));
    assert!(app.valid());
    assert!(app.visible[0]);
    drop(app.update(Message::Review));
    assert_eq!(app.visible, [false; 2]);
    drop(app.update(Message::Erase));
    assert!(app.page == Page::Confirm && !app.busy);
    app.erase_after = Some(std::time::Instant::now());
    drop(app.update(Message::Erase));
    assert!(app.page == Page::Working && app.busy);
    for event in [status("preparing", ""), status("idle", "busy"), disks()] {
        drop(app.update(event));
    }
    assert!(app.page == Page::Disks && app.selection.is_none() && app.valid());
    assert_eq!(app.error, "busy");
    for event in [
        Message::Choose(0),
        Message::Next,
        Message::Review,
        status("installing", ""),
    ] {
        drop(app.update(event));
    }
    assert!(app.password.is_empty() && app.repeat.is_empty());
    drop(app.update(status("handoff", "")));
    assert!(app.page == Page::Cover && !app.core.window.show_headerbar);
    drop(app.update(status("installing", "could not start setup")));
    assert!(app.page == Page::Working && !app.core.window.show_headerbar);
    assert!(!app.warning.is_empty());
}

#[test]
fn selection_is_explicit_and_refresh_revokes_it() {
    let (mut app, _) = Installer::init(Core::default(), ());
    drop(app.update(disks()));
    app.disks[0].6 = "Read-only".into();
    for event in [
        Message::Choose(0),
        Message::Choose(2),
        Message::Next,
        Message::Review,
        Message::Erase,
    ] {
        drop(app.update(event));
    }
    assert!(app.page == Page::Disks && app.target().is_none());
    drop(app.update(disks()));
    drop(app.update(Message::Choose(0)));
    assert!(app.page == Page::Disks && app.target().is_some());
    drop(app.update(Message::Refresh));
    drop(app.update(disks()));
    drop(app.update(Message::Next));
    assert!(app.page == Page::Disks && app.target().is_none());
}

#[test]
fn require_key_confirmation_before_restart_or_exit() {
    for restart in [true, false] {
        let (mut app, _) = Installer::init(Core::default(), ());
        drop(app.update(Message::Status((
            "finished".into(),
            String::new(),
            1.,
            "test-key".into(),
            false,
            String::new(),
        ))));
        drop(app.update(Message::Close));
        drop(app.update(Message::Acknowledge(restart)));
        assert!(!app.busy && app.page == Page::Done);
        drop(app.update(Message::Saved(true)));
        drop(app.update(Message::Acknowledge(restart)));
        assert!(app.busy);
    }
}

#[path = "snapshots.rs"]
mod snapshots;
