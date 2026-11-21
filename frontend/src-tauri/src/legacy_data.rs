//! Takes over the data of builds made before the identifier became
//! `com.klipp.desktop`, so updating keeps the downloaded models and the logs.

use std::{
    ffi::OsStr,
    fs, io,
    path::{Path, PathBuf},
};

pub const LEGACY_IDENTIFIER: &str = "com.klipp.app";

/// The same folder as the old identifier named it, or nothing when the path
/// does not contain the current identifier.
pub fn legacy_folder(folder: &Path, identifier: &str) -> Option<PathBuf> {
    let mut found = false;
    let path = folder
        .components()
        .map(|component| {
            if component.as_os_str() == identifier {
                found = true;
                OsStr::new(LEGACY_IDENTIFIER)
            } else {
                component.as_os_str()
            }
        })
        .collect();
    found.then_some(path)
}

/// Fills `new` with the content of `old` while `new` does not exist yet, and
/// never changes or removes anything in `old`. Returns whether it did.
pub fn adopt(old: &Path, new: &Path) -> io::Result<bool> {
    if new.exists() || !old.is_dir() {
        return Ok(false);
    }
    let name = new.file_name().ok_or(io::ErrorKind::InvalidInput)?;
    // Assembled beside its destination and renamed, so an interrupted
    // migration never looks finished; a leftover one is started over.
    let staging = new.with_file_name(format!("{}.migrating", name.to_string_lossy()));
    if staging.exists() {
        fs::remove_dir_all(&staging)?;
    }
    copy_tree(old, &staging)?;
    fs::rename(&staging, new)?;
    Ok(true)
}

fn copy_tree(from: &Path, to: &Path) -> io::Result<()> {
    fs::create_dir_all(to)?;
    for entry in fs::read_dir(from)? {
        let entry = entry?;
        let kind = entry.file_type()?;
        let target = to.join(entry.file_name());
        if kind.is_dir() {
            copy_tree(&entry.path(), &target)?;
        } else if kind.is_file() {
            // Installed models are never written again, so both folders can
            // share them; a download in progress is appended to, so it is copied.
            let partial = entry.path().extension() == Some(OsStr::new("part"));
            if partial || fs::hard_link(entry.path(), &target).is_err() {
                fs::copy(entry.path(), &target)?;
            }
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn scratch() -> PathBuf {
        let path = std::env::temp_dir().join(format!("klipp-legacy-{}", uuid::Uuid::new_v4()));
        fs::create_dir_all(&path).unwrap();
        path
    }

    #[test]
    fn maps_each_data_folder_to_the_old_identifier() {
        let mac_logs = Path::new("/Users/u/Library/Logs/com.klipp.desktop");
        assert_eq!(
            legacy_folder(mac_logs, "com.klipp.desktop").unwrap(),
            Path::new("/Users/u/Library/Logs/com.klipp.app")
        );
        let windows_models = Path::new("C:/Users/u/AppData/Local/com.klipp.desktop/models");
        assert_eq!(
            legacy_folder(windows_models, "com.klipp.desktop").unwrap(),
            Path::new("C:/Users/u/AppData/Local/com.klipp.app/models")
        );
        assert_eq!(
            legacy_folder(Path::new("/tmp/klipp/models"), "com.klipp.desktop"),
            None
        );
    }

    #[test]
    fn adopts_the_old_folder_once_and_leaves_it_untouched() {
        let root = scratch();
        let old = root.join("com.klipp.app/models");
        let new = root.join("com.klipp.desktop/models");
        fs::create_dir_all(old.join("base-ebe41f70d5b6")).unwrap();
        fs::write(old.join("base-ebe41f70d5b6/model.bin"), b"weights").unwrap();
        fs::write(old.join("small-536b0662742c.part"), b"half").unwrap();
        fs::create_dir_all(new.parent().unwrap()).unwrap();
        // A migration interrupted earlier.
        fs::create_dir_all(root.join("com.klipp.desktop/models.migrating/stale")).unwrap();

        assert!(adopt(&old, &new).unwrap());
        assert_eq!(
            fs::read(new.join("base-ebe41f70d5b6/model.bin")).unwrap(),
            b"weights"
        );
        assert_eq!(
            fs::read(new.join("small-536b0662742c.part")).unwrap(),
            b"half"
        );
        assert!(!root.join("com.klipp.desktop/models.migrating").exists());

        // Resuming the download in the new folder leaves the old one as it was.
        fs::write(new.join("small-536b0662742c.part"), b"half and more").unwrap();
        assert_eq!(
            fs::read(old.join("small-536b0662742c.part")).unwrap(),
            b"half"
        );
        assert_eq!(
            fs::read(old.join("base-ebe41f70d5b6/model.bin")).unwrap(),
            b"weights"
        );

        // Once the new folder exists, the old one is never read again.
        fs::write(old.join("later.txt"), b"x").unwrap();
        assert!(!adopt(&old, &new).unwrap());
        assert!(!new.join("later.txt").exists());

        fs::remove_dir_all(&root).unwrap();
    }

    #[test]
    fn does_nothing_without_an_old_folder() {
        let root = scratch();
        let new = root.join("com.klipp.desktop/models");
        assert!(!adopt(&root.join("com.klipp.app/models"), &new).unwrap());
        assert!(!new.exists());
        fs::remove_dir_all(&root).unwrap();
    }
}
