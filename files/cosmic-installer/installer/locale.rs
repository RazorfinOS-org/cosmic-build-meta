//! Embed catalogs in the standalone client. The live /usr is immutable.
use std::{collections::HashMap, env, sync::LazyLock};

type Catalog = HashMap<&'static str, &'static str>;

fn catalog(locale: &str) -> Catalog {
    match locale.split(['_', '-', '.', '@']).next() {
        Some("es") => serde_json::from_str(include_str!("es.json")).expect("Spanish catalog"),
        _ => Catalog::new(),
    }
}

static MESSAGES: LazyLock<Catalog> = LazyLock::new(|| {
    let locale = ["LC_ALL", "LC_MESSAGES", "LANG"]
        .into_iter()
        .filter_map(|key| env::var(key).ok())
        .find(|s| !s.is_empty())
        .unwrap_or_default();
    catalog(&locale)
});

pub fn tr(message: &str) -> &str {
    MESSAGES.get(message).copied().unwrap_or(message)
}

#[test]
fn language_fallback() {
    assert_eq!(catalog("es_MX.UTF-8")["Install COSMIC"], "Instalar COSMIC");
    assert!(catalog("C.UTF-8").is_empty());
}
