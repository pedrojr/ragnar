//! Language family by extension, a copy of ragnar.languages.FAMILY_BY_EXTENSION. A cross-repository edge
//! resolves only inside one family. tests/test_kg_contract.py in ragnar checks that the copy is current.

use std::collections::HashMap;
use std::sync::LazyLock;

static FAMILIES: LazyLock<HashMap<String, String>> =
    LazyLock::new(|| serde_json::from_str(include_str!("families.json")).expect("families.json is valid JSON"));

pub fn of(path: &str) -> Option<&'static str> {
    let name = path.rsplit('/').next().unwrap_or(path);
    let dot = name.rfind('.')?;
    FAMILIES.get(&name[dot..].to_lowercase()).map(String::as_str)
}

#[cfg(test)]
mod tests {
    #[test]
    fn families_follow_ragnar() {
        assert_eq!(super::of("src/a.ts"), Some("javascript"));
        assert_eq!(super::of("src/a.js"), Some("javascript"));
        assert_eq!(super::of("A.KT"), Some("java"));
        assert_eq!(super::of("README"), None);
        assert_eq!(super::of("dir.v2/file"), None);
    }
}
