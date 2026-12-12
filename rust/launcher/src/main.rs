use std::env;
use std::fs;
use std::io::{self, IsTerminal, Write};
use std::path::{Path, PathBuf};
use std::process::{Command, ExitCode};

const VERSION: &str = include_str!("../../../VERSION").trim_ascii();
const CORE_IMPORT_CHECK: &str = "import aiohttp, fastapi, uvicorn, numpy, pyaudiowpatch, shazamio";
const LOCK_FILE: &str = "requirements-lock.txt";
const MIN_PYTHON: (u32, u32) = (3, 11);
const NEEDS_INTERNET: &str = "The first launch needs an internet connection: HearShape downloads its Python packages from pypi.org. Connect to the internet (or check your proxy or firewall) and start HearShape again.";

fn resolve_app_dir() -> PathBuf {
    if let Ok(exe) = env::current_exe() {
        if let Some(dir) = exe.parent() {
            if dir.join("app.py").is_file() {
                return dir.to_path_buf();
            }
            if let Some(parent) = dir.parent() {
                if parent.join("app.py").is_file() {
                    return parent.to_path_buf();
                }
            }
        }
    }
    if let Ok(local_app_data) = env::var("LOCALAPPDATA") {
        let installed = PathBuf::from(local_app_data).join("HearShape");
        if installed.join("app.py").is_file() {
            return installed;
        }
    }
    env::current_dir().unwrap_or_else(|_| PathBuf::from("."))
}

/// True for the output of `python --version` when it names Python 3.11 or newer.
fn python_version_supported(version_output: &str) -> bool {
    let Some(version) = version_output.trim().strip_prefix("Python ") else {
        return false;
    };
    let mut parts = version.split('.').map(|part| {
        part.chars().take_while(char::is_ascii_digit).collect::<String>().parse::<u32>().ok()
    });
    match (parts.next().flatten(), parts.next().flatten()) {
        (Some(major), Some(minor)) => (major, minor) >= MIN_PYTHON,
        _ => false,
    }
}

fn find_system_python() -> Option<(PathBuf, Vec<&'static str>)> {
    for (bin, args) in [("py", vec!["-3"]), ("python", Vec::new())] {
        if let Ok(out) = Command::new(bin).args(&args).arg("--version").output() {
            // Python 2 and some old builds print the version to stderr.
            let text = [out.stdout, out.stderr].concat();
            if out.status.success() && python_version_supported(&String::from_utf8_lossy(&text)) {
                return Some((PathBuf::from(bin), args));
            }
        }
    }
    None
}

/// A working `.venv` comes first: it may hold optional packages the user installed.
/// The bundled runtime in `python\` replaces a `.venv` that is missing packages or
/// no longer runs (its base Python was removed), so such an install starts without
/// a system Python or a network. Only without both is a system Python looked for.
fn find_python(app_dir: &Path) -> Option<(PathBuf, Vec<&'static str>)> {
    let local_venv = app_dir.join(".venv").join("Scripts").join("python.exe");
    let bundled = app_dir.join("python").join("python.exe");
    if local_venv.is_file() && (!bundled.is_file() || check_runtime_deps(&local_venv, &[], app_dir)) {
        return Some((local_venv, Vec::new()));
    }
    if bundled.is_file() {
        return Some((bundled, Vec::new()));
    }
    find_system_python()
}

fn check_runtime_deps(py_bin: &Path, py_args: &[&str], app_dir: &Path) -> bool {
    let check_expr = env::var("HEARSHAPE_LAUNCHER_IMPORT_CHECK")
        .ok()
        .filter(|s| !s.trim().is_empty())
        .unwrap_or_else(|| CORE_IMPORT_CHECK.to_string());
    match Command::new(py_bin)
        .args(py_args)
        .args(["-c", &check_expr])
        .current_dir(app_dir)
        .output()
    {
        Ok(out) => out.status.success(),
        Err(_) => false,
    }
}

fn interpreter_runs(py_bin: &Path, app_dir: &Path) -> bool {
    Command::new(py_bin)
        .arg("--version")
        .current_dir(app_dir)
        .output()
        .map(|o| o.status.success())
        .unwrap_or(false)
}

fn pip_works(py_bin: &Path, app_dir: &Path) -> bool {
    Command::new(py_bin)
        .args(["-m", "pip", "--version"])
        .current_dir(app_dir)
        .output()
        .map(|o| o.status.success())
        .unwrap_or(false)
}

/// The venv is worth recreating only when the environment itself is damaged.
/// A failed `pip install` on a healthy venv usually means the network or the
/// package index is unavailable; wiping the environment would not help.
fn should_recreate_venv(interpreter_ok: bool, pip_ok: bool) -> bool {
    !interpreter_ok || !pip_ok
}

/// The hashed lock pins transitive packages too. Trees without it still install from requirements.txt.
fn pip_install_args(app_dir: &Path) -> Option<Vec<&'static str>> {
    if app_dir.join(LOCK_FILE).is_file() {
        Some(vec!["-m", "pip", "install", "--require-hashes", "-r", LOCK_FILE])
    } else if app_dir.join("requirements.txt").is_file() {
        Some(vec!["-m", "pip", "install", "-r", "requirements.txt"])
    } else {
        None
    }
}

fn install_requirements(venv_py: &Path, app_dir: &Path) -> bool {
    let Some(install_args) = pip_install_args(app_dir) else {
        return false;
    };
    let pip_present = pip_works(venv_py, app_dir);
    if !pip_present {
        println!("[HearShape] Bootstrapping pip inside .venv...");
        let _ = Command::new(venv_py)
            .args(["-m", "ensurepip", "--upgrade"])
            .current_dir(app_dir)
            .status();
    }
    println!("[HearShape] Downloading and installing Python dependencies (needs internet)...");
    let pip_ok = Command::new(venv_py)
        .args(&install_args)
        .current_dir(app_dir)
        .status();
    matches!(pip_ok, Ok(s) if s.success()) && check_runtime_deps(venv_py, &[], app_dir)
}

fn dependency_list(app_dir: &Path) -> Option<Vec<u8>> {
    fs::read(app_dir.join(LOCK_FILE))
        .or_else(|_| fs::read(app_dir.join("requirements.txt")))
        .ok()
}

fn dependency_stamp(app_dir: &Path) -> PathBuf {
    app_dir.join(".venv").join("hearshape-installed-requirements.txt")
}

/// Packages that still import are not necessarily the versions this release pins.
fn dependencies_changed(app_dir: &Path) -> bool {
    dependency_list(app_dir)
        .is_some_and(|wanted| fs::read(dependency_stamp(app_dir)).ok() != Some(wanted))
}

fn record_dependencies(app_dir: &Path) {
    if let Some(list) = dependency_list(app_dir) {
        let _ = fs::write(dependency_stamp(app_dir), list);
    }
}

fn ensure_or_repair_venv(
    app_dir: &Path,
    py_bin: &Path,
    py_args: &[&str],
) -> Result<PathBuf, String> {
    let venv_py = app_dir.join(".venv").join("Scripts").join("python.exe");
    if venv_py.is_file() {
        if check_runtime_deps(&venv_py, &[], app_dir) {
            // --offline / HEARSHAPE_OFFLINE=1 skip the update. A Local-Only choice saved in the app is not visible here.
            if dependencies_changed(app_dir) && env::var("HEARSHAPE_OFFLINE").as_deref() != Ok("1") {
                println!("[HearShape] The dependency list changed; updating .venv...");
                if install_requirements(&venv_py, app_dir) {
                    record_dependencies(app_dir);
                } else {
                    eprintln!("[HearShape] Could not update the packages (no internet?). Starting with the installed versions; the next launch will try again.");
                }
            }
            return Ok(venv_py);
        }
        if pip_install_args(app_dir).is_none() {
            return Err(format!(
                "Existing .venv is incomplete (missing core packages such as aiohttp) and requirements.txt was not found in {}",
                app_dir.display()
            ));
        }
        eprintln!(
            "[HearShape] Existing .venv is incomplete (missing core packages such as aiohttp). Attempting automatic repair..."
        );
        if install_requirements(&venv_py, app_dir) {
            record_dependencies(app_dir);
            return Ok(venv_py);
        }
        // A plain install failure is reported as-is: recreating a healthy .venv on
        // a network outage would throw away a working environment. Rebuild only
        // when the interpreter or its pip cannot run at all.
        // Ask twice: an antivirus scan can hold python.exe for a moment.
        let interpreter_ok = interpreter_runs(&venv_py, app_dir) || {
            std::thread::sleep(std::time::Duration::from_secs(2));
            interpreter_runs(&venv_py, app_dir)
        };
        let pip_ok = interpreter_ok && pip_works(&venv_py, app_dir);
        if should_recreate_venv(interpreter_ok, pip_ok) {
            if let Some((sys_py, sys_args)) = find_system_python() {
                eprintln!(
                    "[HearShape] Existing .venv is damaged (interpreter or pip cannot run). Recreating it with {}...",
                    sys_py.display()
                );
                let recreated = Command::new(&sys_py)
                    .args(&sys_args)
                    .args(["-m", "venv", "--clear", ".venv"])
                    .current_dir(app_dir)
                    .status();
                if matches!(recreated, Ok(s) if s.success())
                    && venv_py.is_file()
                    && install_requirements(&venv_py, app_dir)
                {
                    record_dependencies(app_dir);
                    return Ok(venv_py);
                }
            }
        }
        return Err(format!(
            "Failed to install or repair Python dependencies in .venv. {NEEDS_INTERNET}"
        ));
    }

    if pip_install_args(app_dir).is_none() {
        return Err(format!("requirements.txt was not found in {}", app_dir.display()));
    }
    println!("[HearShape] First run: creating local Python virtual environment (.venv)...");
    let status = Command::new(py_bin)
        .args(py_args)
        .args(["-m", "venv", ".venv"])
        .current_dir(app_dir)
        .status();
    if !matches!(status, Ok(s) if s.success()) || !venv_py.is_file() {
        return Err("Could not create .venv virtual environment.".to_string());
    }
    if install_requirements(&venv_py, app_dir) {
        record_dependencies(app_dir);
        Ok(venv_py)
    } else {
        Err(format!("Failed to install Python dependencies into .venv. {NEEDS_INTERNET}"))
    }
}

/// Started by double-click, the console would close before an error can be read.
fn fail(code: u8) -> ExitCode {
    if io::stdin().is_terminal() && io::stdout().is_terminal() {
        print!("Press Enter to close...");
        let _ = io::stdout().flush();
        let _ = io::stdin().read_line(&mut String::new());
    }
    ExitCode::from(code)
}

fn print_help() {
    println!("HearShape {VERSION} — Windows Launcher");
    println!("Usage: HearShape.exe [OPTIONS]");
    println!("  --debug       Enable verbose debug and timing logs");
    println!("  --offline     Enforce strict Local-Only mode (HEARSHAPE_OFFLINE=1)");
    println!("  --privacy     Enforce Privacy Mode (HEARSHAPE_PRIVACY=1)");
    println!("  --check-env   Print resolved app directory, architecture, and Python runtime");
    println!("  --version     Show version");
    println!("  --help        Show this help");
}

fn main() -> ExitCode {
    let args: Vec<String> = env::args().skip(1).collect();
    let mut debug = false;
    let mut offline = false;
    let mut privacy = false;
    let mut check_env = false;

    for arg in &args {
        match arg.as_str() {
            "--help" | "-h" | "/?" => {
                print_help();
                return ExitCode::SUCCESS;
            }
            "--version" | "-V" => {
                println!("HearShape {VERSION}");
                return ExitCode::SUCCESS;
            }
            "--debug" => debug = true,
            "--offline" => offline = true,
            "--privacy" => privacy = true,
            "--check-env" => check_env = true,
            _ => {}
        }
    }

    if offline {
        // Before the dependency check, which reads it; the server inherits it.
        env::set_var("HEARSHAPE_OFFLINE", "1");
    }

    let app_dir = resolve_app_dir();
    let app_py = app_dir.join("app.py");
    let host_arch = env::var("PROCESSOR_ARCHITEW6432")
        .or_else(|_| env::var("PROCESSOR_ARCHITECTURE"))
        .unwrap_or_else(|_| env::consts::ARCH.to_string());

    if check_env {
        let (py_desc, deps_ready) = match find_python(&app_dir) {
            Some((p, a)) => {
                let ready = check_runtime_deps(&p, &a, &app_dir);
                (p.display().to_string(), ready)
            }
            None => ("not_found".to_string(), false),
        };
        println!("version={VERSION}");
        println!("arch={host_arch}");
        println!("app_dir={}", app_dir.display());
        println!("app_py_exists={}", app_py.is_file());
        println!("python={py_desc}");
        println!("deps_ready={deps_ready}");
        return if app_py.is_file() {
            ExitCode::SUCCESS
        } else {
            ExitCode::from(2)
        };
    }

    if !app_py.is_file() {
        eprintln!(
            "[HearShape] Could not find app.py in {}. Run the HearShape installer or place HearShape.exe next to app.py.",
            app_dir.display()
        );
        return fail(2);
    }

    let (mut py_bin, mut py_args) = match find_python(&app_dir) {
        Some(found) => found,
        None => {
            eprintln!("[HearShape] Python 3.11+ was not found on this machine.");
            eprintln!("Install Python 3.11+ from https://www.python.org/downloads/windows/ and run HearShape.exe again.");
            return fail(3);
        }
    };

    let is_embedded = py_bin.starts_with(app_dir.join("python"));
    if is_embedded {
        if !check_runtime_deps(&py_bin, &py_args, &app_dir) {
            eprintln!("[HearShape] The bundled Python runtime is missing packages; installing them...");
            if !install_requirements(&py_bin, &app_dir) {
                eprintln!("[HearShape] Could not repair the bundled Python runtime. Reinstall HearShape, or connect to the internet and start it again.");
                return fail(5);
            }
        }
    } else {
        match ensure_or_repair_venv(&app_dir, &py_bin, &py_args) {
            Ok(venv_py) => {
                py_bin = venv_py;
                py_args.clear();
            }
            Err(err) => {
                // If user explicitly relies on a system Python that already has every core package, allow running it.
                let is_local_venv = py_bin.starts_with(app_dir.join(".venv"));
                if !is_local_venv && check_runtime_deps(&py_bin, &py_args, &app_dir) {
                    eprintln!("[HearShape] Note: {err} Falling back to system Python with installed dependencies.");
                } else {
                    eprintln!("[HearShape] {err}");
                    return fail(5);
                }
            }
        }
    }

    println!("=== HearShape {VERSION} ({host_arch}) ===");
    println!("Starting local server at http://127.0.0.1:8000 ...");

    let mut cmd = Command::new(&py_bin);
    cmd.args(&py_args)
        .arg(&app_py)
        .current_dir(&app_dir)
        .env("PYTHONUTF8", "1");
    if debug {
        cmd.env("HEARSHAPE_DEBUG", "1").env("HEARSHAPE_TIMING", "1");
    }
    if privacy {
        cmd.env("HEARSHAPE_PRIVACY", "1");
    }

    match cmd.status() {
        Ok(status) if status.success() => ExitCode::SUCCESS,
        Ok(status) => {
            // The server's own message (a busy port, a traceback) must stay readable.
            let _ = fail(1);
            // ExitCode holds 8 bits; Windows codes such as 0xC0000005 need all 32.
            std::process::exit(status.code().unwrap_or(1))
        }
        Err(err) => {
            eprintln!("[HearShape] Failed to launch Python runtime: {err}");
            fail(4)
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_python_3_11_or_newer_is_accepted() {
        assert!(python_version_supported("Python 3.11.9\r\n"));
        assert!(python_version_supported("Python 3.14.0rc1"));
        assert!(python_version_supported("Python 4.0.0"));
        assert!(!python_version_supported("Python 3.10.11"));
        assert!(!python_version_supported("Python 2.7.18"));
        assert!(!python_version_supported("Python"));
        assert!(!python_version_supported(""));
    }

    #[test]
    fn a_new_dependency_list_is_noticed_until_it_is_installed() {
        let tmp = env::temp_dir().join(format!("hearshape_launcher_stamp_{}", std::process::id()));
        let _ = fs::remove_dir_all(&tmp);
        fs::create_dir_all(tmp.join(".venv")).unwrap();
        assert!(!dependencies_changed(&tmp), "nothing to install without a list");
        fs::write(tmp.join("requirements.txt"), "numpy==1").unwrap();
        assert!(dependencies_changed(&tmp));
        record_dependencies(&tmp);
        assert!(!dependencies_changed(&tmp));
        fs::write(tmp.join("requirements.txt"), "numpy==2").unwrap();
        assert!(dependencies_changed(&tmp));
        let _ = fs::remove_dir_all(&tmp);
    }

    #[test]
    fn the_bundled_python_replaces_a_venv_that_cannot_run() {
        let tmp = env::temp_dir().join(format!("hearshape_launcher_bundled_{}", std::process::id()));
        let _ = fs::remove_dir_all(&tmp);
        let venv_py = tmp.join(".venv").join("Scripts").join("python.exe");
        let bundled_py = tmp.join("python").join("python.exe");
        fs::create_dir_all(venv_py.parent().unwrap()).unwrap();
        fs::write(&venv_py, b"").unwrap();
        // Alone, even a broken .venv is returned, so that it gets repaired.
        assert_eq!(find_python(&tmp).unwrap().0, venv_py);
        fs::create_dir_all(bundled_py.parent().unwrap()).unwrap();
        fs::write(&bundled_py, b"").unwrap();
        assert_eq!(find_python(&tmp).unwrap().0, bundled_py);
        let _ = fs::remove_dir_all(&tmp);
    }

    #[test]
    fn recreates_venv_when_interpreter_cannot_run() {
        assert!(should_recreate_venv(false, false));
        assert!(should_recreate_venv(false, true));
    }

    #[test]
    fn recreates_venv_when_pip_is_unusable() {
        assert!(should_recreate_venv(true, false));
    }

    #[test]
    fn keeps_healthy_venv_when_dependency_install_fails() {
        // Interpreter and pip work: the install failure came from outside the
        // venv (network, index, requirements), so the environment must survive.
        assert!(!should_recreate_venv(true, true));
    }

    #[test]
    fn installs_from_the_hashed_lock_when_it_is_present() {
        let tmp = env::temp_dir().join(format!("hearshape_launcher_lock_{}", std::process::id()));
        let _ = fs::remove_dir_all(&tmp);
        fs::create_dir_all(&tmp).unwrap();
        assert!(pip_install_args(&tmp).is_none());
        fs::write(tmp.join("requirements.txt"), "x").unwrap();
        assert_eq!(pip_install_args(&tmp).unwrap().last(), Some(&"requirements.txt"));
        fs::write(tmp.join(LOCK_FILE), "x").unwrap();
        let args = pip_install_args(&tmp).unwrap();
        assert!(args.contains(&"--require-hashes") && args.last() == Some(&LOCK_FILE));
        let _ = fs::remove_dir_all(&tmp);
    }

    #[test]
    fn detects_missing_deps_and_fails_cleanly_without_requirements() {
        let tmp = env::temp_dir().join(format!("hearshape_launcher_test_{}", std::process::id()));
        let _ = fs::remove_dir_all(&tmp);
        fs::create_dir_all(tmp.join(".venv").join("Scripts")).unwrap();
        // A dummy python.exe placeholder that cannot satisfy core imports
        let fake_py = tmp.join(".venv").join("Scripts").join("python.exe");
        fs::write(&fake_py, b"").unwrap();
        assert!(!check_runtime_deps(&fake_py, &[], &tmp));
        let res = ensure_or_repair_venv(&tmp, &fake_py, &[]);
        assert!(res.is_err());
        let _ = fs::remove_dir_all(&tmp);
    }
}
