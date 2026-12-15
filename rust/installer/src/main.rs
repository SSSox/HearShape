use std::env;
use std::fs;
use std::io::{self, Write};
use std::path::{Path, PathBuf};
use std::process::{Command, ExitCode};

const VERSION: &str = concat!("v", include_str!("../../../VERSION")).trim_ascii();
const EMBEDDED_ZIP: &[u8] = include_bytes!(concat!(env!("OUT_DIR"), "/payload.zip"));

fn default_install_dir() -> PathBuf {
    if let Ok(local) = env::var("LOCALAPPDATA") {
        return PathBuf::from(local).join("HearShape");
    }
    PathBuf::from(r"C:\HearShape")
}

/// Explorer's "Copy as path" wraps a path in quotes, which are not part of it.
fn clean_path(input: &str) -> PathBuf {
    let text = input.trim();
    let unquoted = ['"', '\'']
        .iter()
        .find_map(|&q| text.strip_prefix(q)?.strip_suffix(q))
        .unwrap_or(text);
    PathBuf::from(unquoted.trim())
}

fn ps_escape(s: &str) -> String {
    // PowerShell also ends a single-quoted string on the typographic quotes.
    let mut out = String::with_capacity(s.len());
    for c in s.chars() {
        if matches!(c, '\'' | '\u{2018}' | '\u{2019}' | '\u{201A}' | '\u{201B}') {
            out.push(c);
        }
        out.push(c);
    }
    out
}

fn run_powershell(script: &str) -> io::Result<bool> {
    let status = Command::new("powershell.exe")
        .args([
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-Command",
            script,
        ])
        .status()?;
    Ok(status.success())
}

fn find_payload_root(staging: &Path) -> PathBuf {
    if staging.join("app.py").is_file() {
        return staging.to_path_buf();
    }
    if let Ok(entries) = fs::read_dir(staging) {
        for entry in entries.flatten() {
            let p = entry.path();
            if p.is_dir() && p.join("app.py").is_file() {
                return p;
            }
            // The portable ZIP keeps the app in `app\` beside HearShape.exe.
            if p.join("app").join("app.py").is_file() {
                return p.join("app");
            }
        }
    }
    staging.to_path_buf()
}

fn copy_tree_overwrite(src: &Path, dst: &Path) -> Result<(), String> {
    fs::create_dir_all(dst)
        .map_err(|e| format!("Failed to create directory '{}': {e}", dst.display()))?;
    let entries = fs::read_dir(src)
        .map_err(|e| format!("Failed to read staged directory '{}': {e}", src.display()))?;
    for entry_res in entries {
        let entry = entry_res
            .map_err(|e| format!("Failed to read entry in '{}': {e}", src.display()))?;
        let src_path = entry.path();
        let dst_path = dst.join(entry.file_name());
        let file_type = entry
            .file_type()
            .map_err(|e| format!("Failed to inspect '{}': {e}", src_path.display()))?;
        if file_type.is_dir() {
            copy_tree_overwrite(&src_path, &dst_path)?;
        } else {
            fs::copy(&src_path, &dst_path).map_err(|e| {
                format!(
                    "Failed to overwrite '{}' (close any running HearShape window/process and retry): {e}",
                    dst_path.display()
                )
            })?;
        }
    }
    Ok(())
}

/// Installing overwrites files, so a folder that holds something else is refused.
fn check_target(install_dir: &Path, default_dir: &Path) -> Result<(), String> {
    let has = |name: &str| install_dir.join(name).is_file();
    let empty = match fs::read_dir(install_dir) {
        Ok(mut entries) => entries.next().is_none(),
        Err(e) if e.kind() == io::ErrorKind::NotFound => true,
        Err(e) => return Err(format!("Cannot read '{}': {e}", install_dir.display())),
    };
    // An install made under the previous product name: its own uninstaller beside the app.
    let older_install = has("app.py")
        && has("recognition.py")
        && fs::read_dir(install_dir).is_ok_and(|entries| {
            entries.flatten().any(|entry| {
                let name = entry.file_name().to_string_lossy().into_owned();
                name.starts_with("Uninstall-") && name.ends_with(".ps1")
            })
        });
    if empty
        || older_install
        || install_dir == default_dir
        || has("Uninstall-HearShape.ps1")
        || (has("HearShape.exe") && has("app.py"))
    {
        return Ok(());
    }
    Err(format!(
        "'{}' already has other files in it. Choose an empty folder or an existing HearShape folder.",
        install_dir.display()
    ))
}

/// A hidden or system file opens for writing, yet `fs::copy` over it fails with "access denied".
#[cfg(windows)]
fn is_hidden_or_system(path: &Path) -> bool {
    use std::os::windows::fs::MetadataExt;
    const HIDDEN: u32 = 0x2;
    const SYSTEM: u32 = 0x4;
    fs::metadata(path).is_ok_and(|meta| meta.file_attributes() & (HIDDEN | SYSTEM) != 0)
}

#[cfg(not(windows))]
fn is_hidden_or_system(_path: &Path) -> bool {
    false
}

/// Fails before the first copy if any file to be replaced is in use, read-only, hidden or system,
/// so an upgrade never leaves a mix of two versions.
fn check_writable(src: &Path, dst: &Path) -> Result<(), String> {
    let entries = fs::read_dir(src)
        .map_err(|e| format!("Failed to read staged directory '{}': {e}", src.display()))?;
    for entry in entries {
        let entry = entry.map_err(|e| format!("Failed to read entry in '{}': {e}", src.display()))?;
        let target = dst.join(entry.file_name());
        if entry.path().is_dir() {
            check_writable(&entry.path(), &target)?;
        } else if target.exists() {
            if is_hidden_or_system(&target) {
                return Err(format!(
                    "Cannot replace '{}': it is marked hidden or system. Clear that attribute and retry. Nothing was changed.",
                    target.display()
                ));
            }
            fs::OpenOptions::new().write(true).open(&target).map_err(|e| {
                format!(
                    "Cannot replace '{}' (close any running HearShape window/process and retry). Nothing was changed: {e}",
                    target.display()
                )
            })?;
        }
    }
    Ok(())
}

fn extract_archive(zip_path: &Path, install_dir: &Path) -> Result<(), String> {
    check_target(install_dir, &default_install_dir())?;
    fs::create_dir_all(install_dir).map_err(|e| format!("Failed to create install dir: {e}"))?;
    let staging = env::temp_dir().join(format!("hearshape_install_{}", std::process::id()));
    let _ = fs::remove_dir_all(&staging);
    fs::create_dir_all(&staging).map_err(|e| format!("Failed to create temp staging dir: {e}"))?;

    let script = format!(
        concat!(
            "$ErrorActionPreference = 'Stop'; ",
            "Add-Type -AssemblyName System.IO.Compression.FileSystem; ",
            "[System.IO.Compression.ZipFile]::ExtractToDirectory('{}', '{}')"
        ),
        ps_escape(&zip_path.display().to_string()),
        ps_escape(&staging.display().to_string()),
    );

    let ok = run_powershell(&script).map_err(|e| format!("PowerShell extraction failed: {e}"))?;
    if !ok {
        let _ = fs::remove_dir_all(&staging);
        return Err("Failed to extract HearShape archive.".to_string());
    }
    let copy_res = install_staged(&staging, install_dir);
    let _ = fs::remove_dir_all(&staging);
    copy_res
}

/// Installs flat (app.py beside HearShape.exe), the layout earlier installs and their settings have,
/// also from the portable ZIP, whose HearShape.exe sits one level above its `app\` folder.
fn install_staged(staging: &Path, install_dir: &Path) -> Result<(), String> {
    let payload_root = find_payload_root(staging);
    let portable_exe = (payload_root.file_name().is_some_and(|n| n == "app") && payload_root.starts_with(staging))
        .then(|| payload_root.parent().map(|top| top.join("HearShape.exe")))
        .flatten()
        .filter(|exe| exe.is_file() && !payload_root.join("HearShape.exe").is_file());
    check_writable(&payload_root, install_dir)?;
    // First, so that a running (locked) HearShape.exe stops the install before any app file changes.
    if let Some(exe) = portable_exe {
        fs::copy(&exe, install_dir.join("HearShape.exe"))
            .map_err(|e| format!("HearShape.exe is in use, close HearShape and run the installer again: {e}"))?;
    }
    copy_tree_overwrite(&payload_root, install_dir)
}

fn write_uninstaller(install_dir: &Path) -> Result<PathBuf, String> {
    let uninst = install_dir.join("Uninstall-HearShape.ps1");
    let body = concat!(
            "$ErrorActionPreference = 'SilentlyContinue'\r\n",
            "$installDir = $PSScriptRoot\r\n",
            "Remove-Item -Path (Join-Path $env:APPDATA 'Microsoft\\Windows\\Start Menu\\Programs\\HearShape') -Recurse -Force\r\n",
            "Remove-Item -Path (Join-Path ([Environment]::GetFolderPath('Desktop')) 'HearShape.lnk') -Force\r\n",
            "Remove-Item -Path 'HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\HearShape' -Recurse -Force\r\n",
            "Write-Host 'Removed shortcuts and Windows registration for HearShape.'\r\n",
            "Write-Host \"User settings (.hearshape_cache) preserved. To delete everything, remove: $installDir\"\r\n"
    );
    fs::write(&uninst, body).map_err(|e| format!("Could not write uninstaller: {e}"))?;
    Ok(uninst)
}

fn register_windows_shortcuts(install_dir: &Path, create_shortcuts: bool, uninst_path: &Path) -> Result<(), String> {
    let exe_path = install_dir.join("HearShape.exe");
    let target = if exe_path.is_file() {
        exe_path
    } else {
        install_dir.join("start.bat")
    };
    let mut script = format!(
        concat!(
            "$reg = 'HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\HearShape'; ",
            "New-Item -Path $reg -Force | Out-Null; ",
            "Set-ItemProperty -Path $reg -Name 'DisplayName' -Value 'HearShape ({ver})'; ",
            "Set-ItemProperty -Path $reg -Name 'DisplayVersion' -Value '{ver}'; ",
            "Set-ItemProperty -Path $reg -Name 'Publisher' -Value 'SSSox'; ",
            "Set-ItemProperty -Path $reg -Name 'InstallLocation' -Value '{dir}'; ",
            "Set-ItemProperty -Path $reg -Name 'UninstallString' -Value 'powershell.exe -NoProfile -ExecutionPolicy Bypass -File \"{uninst}\"'; ",
            "Set-ItemProperty -Path $reg -Name 'NoModify' -Value 1 -Type DWord; ",
            "Set-ItemProperty -Path $reg -Name 'NoRepair' -Value 1 -Type DWord; "
        ),
        ver = VERSION,
        dir = ps_escape(&install_dir.display().to_string()),
        uninst = ps_escape(&uninst_path.display().to_string()),
    );
    if create_shortcuts {
        script.push_str(&format!(
            concat!(
                "$ws = New-Object -ComObject WScript.Shell; ",
                "$smDir = Join-Path $env:APPDATA 'Microsoft\\Windows\\Start Menu\\Programs\\HearShape'; ",
                "New-Item -ItemType Directory -Path $smDir -Force | Out-Null; ",
                "$lnk = $ws.CreateShortcut((Join-Path $smDir 'HearShape.lnk')); ",
                "$lnk.TargetPath = '{target}'; ",
                "$lnk.WorkingDirectory = '{dir}'; ",
                "$lnk.Description = 'HearShape Real-time Music Recognition & Visualizer'; ",
                "$lnk.Save(); ",
                "$desk = [Environment]::GetFolderPath('Desktop'); ",
                "if ($desk -and (Test-Path $desk)) {{ ",
                "  $dlnk = $ws.CreateShortcut((Join-Path $desk 'HearShape.lnk')); ",
                "  $dlnk.TargetPath = '{target}'; ",
                "  $dlnk.WorkingDirectory = '{dir}'; ",
                "  $dlnk.Save(); ",
                "}}"
            ),
            target = ps_escape(&target.display().to_string()),
            dir = ps_escape(&install_dir.display().to_string()),
        ));
    }
    let ok = run_powershell(&script).map_err(|e| format!("Failed registering Windows shortcuts: {e}"))?;
    if !ok {
        return Err("Failed to register HearShape shortcuts/uninstall metadata.".to_string());
    }
    Ok(())
}

fn print_help() {
    println!("HearShape {VERSION} Windows 10/11 Installer");
    println!("Usage: HearShape-Setup.exe [OPTIONS]");
    println!("  --install-dir <PATH>   Target installation folder (default: %LOCALAPPDATA%\\HearShape)");
    println!("  --zip <PATH>           Install from an external HearShape ZIP archive");
    println!("  --silent               Install without interactive prompts");
    println!("  --no-shortcuts         Skip Start Menu & Desktop shortcuts");
    println!("  --no-launch            Do not launch HearShape after installing");
    println!("  --version              Show installer version");
    println!("  --help                 Show this help");
}

fn main() -> ExitCode {
    let args: Vec<String> = env::args().skip(1).collect();
    let silent = args.iter().any(|a| matches!(a.as_str(), "--silent" | "/S" | "/SILENT"));
    let (code, problem) = run(&args);
    if problem && !silent {
        // Started by double-click, the console would close before the message can be read.
        print!("Press Enter to close...");
        let _ = io::stdout().flush();
        let _ = io::stdin().read_line(&mut String::new());
    }
    ExitCode::from(code)
}

/// Returns the exit code and whether something went wrong that the user should see.
fn run(args: &[String]) -> (u8, bool) {
    let mut install_dir = default_install_dir();
    let mut external_zip: Option<PathBuf> = None;
    let mut silent = false;
    let mut create_shortcuts = true;
    let mut launch_after = true;

    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--help" | "-h" | "/?" => {
                print_help();
                return (0, false);
            }
            "--version" | "-V" => {
                println!("HearShape Installer {VERSION}");
                return (0, false);
            }
            "--silent" | "/S" | "/SILENT" => silent = true,
            "--no-shortcuts" => create_shortcuts = false,
            "--no-launch" => launch_after = false,
            "--install-dir" if i + 1 < args.len() => {
                install_dir = clean_path(&args[i + 1]);
                i += 1;
            }
            "--zip" if i + 1 < args.len() => {
                external_zip = Some(clean_path(&args[i + 1]));
                i += 1;
            }
            // Installing somewhere else than asked would be worse than not installing.
            option @ ("--install-dir" | "--zip") => {
                eprintln!("[HearShape Setup] {option} needs a path after it.");
                return (2, false);
            }
            _ => {}
        }
        i += 1;
    }

    let host_arch = env::var("PROCESSOR_ARCHITEW6432")
        .or_else(|_| env::var("PROCESSOR_ARCHITECTURE"))
        .unwrap_or_else(|_| env::consts::ARCH.to_string());

    println!("====================================================");
    println!("  HearShape {VERSION} Installer (Windows 10/11)");
    println!("  Detected architecture: {host_arch}");
    println!("  Target directory:      {}", install_dir.display());
    println!("====================================================");

    if !silent {
        print!("Press Enter to install into '{}' (or type a new path): ", install_dir.display());
        let _ = io::stdout().flush();
        let mut line = String::new();
        if io::stdin().read_line(&mut line).is_ok() {
            let typed = clean_path(&line);
            if !typed.as_os_str().is_empty() {
                install_dir = typed;
            }
        }
    }

    let temp_zip = env::temp_dir().join(format!("hearshape_payload_{}.zip", std::process::id()));
    let zip_to_use = if let Some(ext) = external_zip {
        ext
    } else if !EMBEDDED_ZIP.is_empty() {
        if let Err(err) = fs::write(&temp_zip, EMBEDDED_ZIP) {
            eprintln!("[Installer] Failed to unpack embedded payload: {err}");
            return (2, true);
        }
        temp_zip.clone()
    } else {
        eprintln!("[Installer] No embedded payload and no --zip argument provided.");
        return (2, true);
    };

    println!("[1/3] Extracting HearShape files...");
    let extract_res = extract_archive(&zip_to_use, &install_dir);
    if temp_zip.is_file() {
        let _ = fs::remove_file(&temp_zip);
    }
    if let Err(err) = extract_res {
        eprintln!("[Installer] {err}");
        return (3, true);
    }

    println!("[2/3] Writing uninstaller & Windows registration...");
    let uninst = match write_uninstaller(&install_dir) {
        Ok(p) => p,
        Err(err) => {
            eprintln!("[Installer] {err}");
            return (4, true);
        }
    };
    let mut warned = false;
    if let Err(err) = register_windows_shortcuts(&install_dir, create_shortcuts, &uninst) {
        eprintln!("[Installer] Warning: {err}");
        warned = true;
    }

    println!("[3/3] Installation complete!");
    println!("  Installed at: {}", install_dir.display());
    println!("  Launch via:   {}", install_dir.join("HearShape.exe").display());
    println!("  DSP notes:    x64 uses native Rust DLL; ARM64/x86 automatically use NumPy DSP fallback.");

    if launch_after && !silent {
        let launcher = install_dir.join("HearShape.exe");
        if launcher.is_file() {
            let _ = Command::new(&launcher).current_dir(&install_dir).spawn();
        }
    }
    (0, warned)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::{SystemTime, UNIX_EPOCH};

    /// A copy over a hidden or system file fails on Windows, so the upgrade has to stop before it starts.
    #[cfg(windows)]
    #[test]
    fn upgrade_is_refused_before_any_copy_when_a_file_is_hidden_or_system() {
        for flag in ["h", "s"] {
            let base = make_temp_dir(&format!("attr_{flag}"));
            let (staged, install) = (base.join("staged"), base.join("install"));
            fs::create_dir_all(&staged).unwrap();
            fs::create_dir_all(&install).unwrap();
            for dir in [&staged, &install] {
                fs::write(dir.join("app.py"), "x").unwrap();
            }
            let locked = install.join("app.py");
            let attrib = |set: &str| Command::new("attrib").arg(format!("{set}{flag}")).arg(&locked).status().unwrap();
            attrib("+");
            let copy = fs::copy(staged.join("app.py"), &locked);
            let check = check_writable(&staged, &install);
            attrib("-");
            let _ = fs::remove_dir_all(&base);
            assert!(copy.is_err(), "{flag}: copy was expected to fail");
            let message = check.expect_err(flag);
            assert!(message.contains("app.py") && message.contains("hidden or system"), "{message}");
        }
    }

    fn make_temp_dir(tag: &str) -> PathBuf {
        let nanos = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let dir = env::temp_dir().join(format!("hearshape_inst_test_{tag}_{nanos}"));
        fs::create_dir_all(&dir).unwrap();
        dir
    }

    #[test]
    fn a_path_pasted_with_quotes_is_read_without_them() {
        let expected = PathBuf::from(r"C:\My Apps\HearShape");
        for typed in ["\"C:\\My Apps\\HearShape\"\r\n", "'C:\\My Apps\\HearShape'", "  C:\\My Apps\\HearShape  "] {
            assert_eq!(clean_path(typed), expected, "{typed:?}");
        }
        assert_eq!(clean_path(r"C:\Bob's"), PathBuf::from(r"C:\Bob's"));
        assert!(clean_path("\"\"\n").as_os_str().is_empty());
    }

    #[test]
    fn the_portable_zip_installs_flat_over_an_older_install() {
        let base = make_temp_dir("portable");
        let staging = base.join("staged");
        let top = staging.join("HearShape-v2");
        let install = base.join("install");
        fs::create_dir_all(top.join("app").join("static")).unwrap();
        fs::write(top.join("HearShape.exe"), "NEW_EXE").unwrap();
        fs::write(top.join("app").join("app.py"), "NEW_APP").unwrap();
        fs::write(top.join("app").join("static").join("app.js"), "NEW_JS").unwrap();
        fs::create_dir_all(&install).unwrap();
        fs::write(install.join("app.py"), "OLD_APP").unwrap();
        fs::write(install.join("HearShape.exe"), "OLD_EXE").unwrap();

        install_staged(&staging, &install).unwrap();

        assert_eq!(fs::read_to_string(install.join("app.py")).unwrap(), "NEW_APP", "the launcher starts app.py beside it first");
        assert_eq!(fs::read_to_string(install.join("HearShape.exe")).unwrap(), "NEW_EXE");
        assert_eq!(fs::read_to_string(install.join("static").join("app.js")).unwrap(), "NEW_JS");
        assert!(!install.join("app").exists() && !install.join("HearShape-v2").exists(), "no nested copy of the app");
        let _ = fs::remove_dir_all(&base);
    }

    #[test]
    fn upgrade_over_existing_install_updates_static_in_place_without_nesting() {
        let base = make_temp_dir("upgrade");
        let staged = base.join("staged").join("HearShape-v0.1.0");
        let install = base.join("install");

        // Pre-existing v1 install with old static/app.js and user cache
        fs::create_dir_all(install.join("static")).unwrap();
        fs::create_dir_all(install.join(".hearshape_cache")).unwrap();
        fs::write(install.join("app.py"), "OLD_APP").unwrap();
        fs::write(install.join("static").join("app.js"), "OLD_JS").unwrap();
        fs::write(install.join(".hearshape_cache").join("app_prefs.json"), "{\"keep\":true}").unwrap();

        // New staged v2 payload
        fs::create_dir_all(staged.join("static").join("materials")).unwrap();
        fs::write(staged.join("app.py"), "NEW_APP").unwrap();
        fs::write(staged.join("static").join("app.js"), "NEW_JS").unwrap();
        fs::write(staged.join("static").join("materials").join("optics.js"), "NEW_OPTICS").unwrap();

        let root = find_payload_root(&base.join("staged"));
        assert_eq!(root, staged);
        copy_tree_overwrite(&root, &install).unwrap();

        // Verify files were overwritten in place, NO nested static/static/, and user cache survived
        assert_eq!(fs::read_to_string(install.join("app.py")).unwrap(), "NEW_APP");
        assert_eq!(fs::read_to_string(install.join("static").join("app.js")).unwrap(), "NEW_JS");
        assert_eq!(
            fs::read_to_string(install.join("static").join("materials").join("optics.js")).unwrap(),
            "NEW_OPTICS"
        );
        assert!(!install.join("static").join("static").exists(), "Must NEVER nest static/static/");
        assert_eq!(
            fs::read_to_string(install.join(".hearshape_cache").join("app_prefs.json")).unwrap(),
            "{\"keep\":true}"
        );

        let _ = fs::remove_dir_all(&base);
    }

    #[cfg(windows)]
    #[test]
    fn upgrade_fails_cleanly_when_target_exe_is_locked() {
        use std::os::windows::fs::OpenOptionsExt;

        let base = make_temp_dir("locked");
        let staged = base.join("staged");
        let install = base.join("install");
        fs::create_dir_all(&staged).unwrap();
        fs::create_dir_all(&install).unwrap();

        let locked_exe = install.join("HearShape.exe");
        fs::write(&locked_exe, b"OLD_EXE").unwrap();
        fs::write(staged.join("HearShape.exe"), b"NEW_EXE").unwrap();

        // Hold an exclusive lock on HearShape.exe (share_mode = 0) to simulate running process
        let _guard = fs::OpenOptions::new()
            .read(true)
            .write(true)
            .share_mode(0)
            .open(&locked_exe)
            .unwrap();

        let res = copy_tree_overwrite(&staged, &install);
        assert!(res.is_err(), "Locked EXE must return Err instead of silent success");
        let msg = res.unwrap_err();
        assert!(msg.contains("HearShape.exe"), "Error message should name locked file: {msg}");

        drop(_guard);
        let _ = fs::remove_dir_all(&base);
    }

    #[test]
    fn a_folder_with_other_files_is_not_installed_into() {
        let base = make_temp_dir("foreign");
        let default_dir = base.join("default");
        let foreign = base.join("project");
        fs::create_dir_all(&foreign).unwrap();
        fs::write(foreign.join("app.py"), "SOMEONE_ELSES_APP").unwrap();

        let zip = base.join("missing.zip");
        let err = extract_archive(&zip, &foreign).unwrap_err();
        assert!(err.contains("already has other files"), "{err}");

        assert!(check_target(&base.join("new"), &default_dir).is_ok());
        let older = base.join("older");
        fs::create_dir_all(&older).unwrap();
        for name in ["app.py", "recognition.py", "Uninstall-Previous.ps1"] {
            fs::write(older.join(name), "OLD").unwrap();
        }
        assert!(check_target(&older, &default_dir).is_ok(), "an older install must stay upgradable");
        fs::write(foreign.join("HearShape.exe"), b"EXE").unwrap();
        assert!(check_target(&foreign, &default_dir).is_ok());
        let _ = fs::remove_dir_all(&base);
    }

    #[cfg(windows)]
    #[test]
    fn a_locked_file_leaves_the_old_version_untouched() {
        use std::os::windows::fs::OpenOptionsExt;

        let base = make_temp_dir("preflight");
        let staged = base.join("staged");
        let install = base.join("install");
        for (dir, body) in [(&staged, "NEW"), (&install, "OLD")] {
            fs::create_dir_all(dir).unwrap();
            fs::write(dir.join("a.py"), body).unwrap();
            fs::write(dir.join("z.dll"), body).unwrap();
        }
        let guard = fs::OpenOptions::new().read(true).share_mode(1).open(install.join("z.dll")).unwrap();

        let err = check_writable(&staged, &install).unwrap_err();
        assert!(err.contains("z.dll"), "{err}");
        assert_eq!(fs::read_to_string(install.join("a.py")).unwrap(), "OLD");

        drop(guard);
        assert!(check_writable(&staged, &install).is_ok());
        let _ = fs::remove_dir_all(&base);
    }

    #[cfg(windows)]
    #[test]
    fn the_uninstaller_reads_correctly_in_windows_powershell_under_a_cyrillic_path() {
        let base = make_temp_dir("cyrillic");
        let install = base.join("Был ёж\u{2019}s папка");
        fs::create_dir_all(&install).unwrap();
        let script = write_uninstaller(&install).unwrap();
        // Parse only: running it would remove the real shortcuts and registration.
        let check = format!(
            "$e = $null; [void][System.Management.Automation.Language.Parser]::ParseFile('{}', [ref]$null, [ref]$e); exit $e.Count",
            ps_escape(&script.display().to_string()),
        );
        assert!(run_powershell(&check).unwrap(), "uninstaller must parse");
        let _ = fs::remove_dir_all(&base);
    }
}
