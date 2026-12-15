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

/// Where the app sits next to HearShape.exe: beside it (installer, source checkout),
/// in `app\` (portable ZIP, so that HearShape.exe is the only thing to start) or one level up.
fn app_dir_near(exe_dir: &Path) -> Option<PathBuf> {
    [Some(exe_dir.to_path_buf()), Some(exe_dir.join("app")), exe_dir.parent().map(Path::to_path_buf)]
        .into_iter()
        .flatten()
        .find(|dir| dir.join("app.py").is_file())
}

fn resolve_app_dir() -> PathBuf {
    if let Some(found) = env::current_exe().ok().as_deref().and_then(Path::parent).and_then(app_dir_near) {
        return found;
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

#[derive(Clone, Copy, PartialEq, Debug)]
enum Lang {
    En,
    Ru,
    Ko,
    Ja,
    Zh,
}

/// The few lines a first-time user must understand follow the Windows display language.
#[cfg(windows)]
fn ui_lang() -> Lang {
    #[link(name = "kernel32")]
    extern "system" {
        fn GetUserDefaultUILanguage() -> u16;
    }
    // SAFETY: takes no arguments and only reads a user setting.
    lang_from_langid(unsafe { GetUserDefaultUILanguage() })
}

#[cfg(not(windows))]
fn ui_lang() -> Lang {
    Lang::En
}

fn lang_from_langid(langid: u16) -> Lang {
    match langid & 0x3ff {
        0x19 => Lang::Ru,
        0x12 => Lang::Ko,
        0x11 => Lang::Ja,
        0x04 => Lang::Zh,
        _ => Lang::En,
    }
}

/// The console window is HearShape itself: closing it stops the app.
fn window_title(lang: Lang) -> &'static str {
    match lang {
        Lang::En => "HearShape - close this window to quit",
        Lang::Ru => "HearShape - закройте это окно, чтобы выйти",
        Lang::Ko => "HearShape - 종료하려면 이 창을 닫으세요",
        Lang::Ja => "HearShape - 終了するにはこのウィンドウを閉じてください",
        Lang::Zh => "HearShape - 关闭此窗口即可退出",
    }
}

fn running_note(lang: Lang) -> &'static str {
    match lang {
        Lang::En => "HearShape opens in your browser. Keep this window open while you use it; closing it quits HearShape.",
        Lang::Ru => "HearShape откроется в браузере. Не закрывайте это окно, пока пользуетесь программой: закрытое окно выключает HearShape.",
        Lang::Ko => "HearShape가 브라우저에서 열립니다. 사용하는 동안 이 창을 닫지 마세요. 창을 닫으면 HearShape가 종료됩니다.",
        Lang::Ja => "HearShape はブラウザーで開きます。使用中はこのウィンドウを閉じないでください。閉じると HearShape は終了します。",
        Lang::Zh => "HearShape 会在浏览器中打开。使用期间请不要关闭此窗口，关闭后 HearShape 将退出。",
    }
}

/// Explorer, 7-Zip and WinRAR start an EXE opened inside an archive from a temporary copy without the rest of it.
fn extract_first(lang: Lang) -> &'static str {
    match lang {
        Lang::En => "HearShape was started from inside the ZIP archive and cannot run there. Close this window, right-click the downloaded ZIP, choose \"Extract All\", open the extracted folder and start HearShape.exe.",
        Lang::Ru => "HearShape запущен прямо из ZIP-архива и так не работает. Закройте это окно, нажмите на скачанный архив правой кнопкой, выберите «Извлечь все», откройте получившуюся папку и запустите HearShape.exe.",
        Lang::Ko => "HearShape를 ZIP 압축 파일 안에서 실행해서 작동할 수 없습니다. 이 창을 닫고 내려받은 ZIP을 마우스 오른쪽 단추로 클릭해 \"압축 풀기\"를 선택한 다음, 풀린 폴더에서 HearShape.exe를 실행하세요.",
        Lang::Ja => "HearShape が ZIP ファイルの中から起動されたため、動作できません。このウィンドウを閉じ、ダウンロードした ZIP を右クリックして「すべて展開」を選び、展開したフォルダーの HearShape.exe を起動してください。",
        Lang::Zh => "HearShape 是直接在 ZIP 压缩包里启动的，无法运行。请关闭此窗口，右键单击下载的 ZIP，选择“全部解压缩”，然后打开解压出的文件夹并运行 HearShape.exe。",
    }
}

fn keep_in_folder(lang: Lang) -> &'static str {
    match lang {
        Lang::En => "HearShape.exe must stay in its folder, next to the \"app\" folder. Move it back, and to start HearShape from the desktop use a shortcut: right-click HearShape.exe > Send to > Desktop (create shortcut).",
        Lang::Ru => "HearShape.exe должен лежать в своей папке, рядом с папкой «app». Верните его обратно, а для запуска с рабочего стола сделайте ярлык: правая кнопка на HearShape.exe > «Отправить» > «Рабочий стол (создать ярлык)».",
        Lang::Ko => "HearShape.exe는 \"app\" 폴더 옆, 원래 폴더에 있어야 합니다. 다시 옮겨 놓고, 바탕 화면에서 실행하려면 바로 가기를 만드세요: HearShape.exe를 마우스 오른쪽 단추로 클릭 > 보내기 > 바탕 화면(바로 가기 만들기).",
        Lang::Ja => "HearShape.exe は「app」フォルダーと同じフォルダーに置いておく必要があります。元に戻し、デスクトップから起動するにはショートカットを作成してください: HearShape.exe を右クリック >「送る」>「デスクトップ (ショートカットを作成)」。",
        Lang::Zh => "HearShape.exe 必须留在原来的文件夹里，和“app”文件夹放在一起。请把它移回去；要从桌面启动，请创建快捷方式：右键单击 HearShape.exe >“发送到”>“桌面快捷方式”。",
    }
}

/// canonicalize adds the \\?\ prefix and fails for a path that is gone; Windows paths ignore case.
fn plain_path(p: &Path) -> PathBuf {
    let full = fs::canonicalize(p).unwrap_or_else(|_| p.to_path_buf());
    let text = full.to_string_lossy().to_lowercase();
    PathBuf::from(text.strip_prefix(r"\\?\").unwrap_or(&text))
}

fn started_from_temp_copy(exe: &Path) -> bool {
    plain_path(exe).starts_with(plain_path(&env::temp_dir()))
}

/// Explorer (`Temp1_name.zip`), 7-Zip (`7zO...`) and WinRAR (`Rar$EX...`) unpack an archive into %TEMP%
/// to run a file from it. HearShape can start from there, but whatever it saves is lost with the temp folder.
fn in_archive_preview(exe: &Path) -> bool {
    let exe = plain_path(exe);
    let Ok(inside_temp) = exe.strip_prefix(plain_path(&env::temp_dir())) else {
        return false;
    };
    inside_temp.components().any(|part| {
        let name = part.as_os_str().to_string_lossy().to_lowercase();
        let explorer = name
            .strip_prefix("temp")
            .and_then(|rest| rest.split_once('_'))
            .is_some_and(|(digits, _)| !digits.is_empty() && digits.chars().all(|c| c.is_ascii_digit()));
        explorer || name.starts_with("7zo") || name.starts_with("rar$")
    })
}

fn close_prompt(lang: Lang) -> &'static str {
    match lang {
        Lang::En => "Press Enter to close...",
        Lang::Ru => "Нажмите Enter, чтобы закрыть окно...",
        Lang::Ko => "Enter 키를 누르면 창이 닫힙니다...",
        Lang::Ja => "Enter キーを押すとウィンドウを閉じます...",
        Lang::Zh => "按 Enter 键关闭窗口...",
    }
}

#[cfg(windows)]
fn set_window_title(title: &str) {
    #[link(name = "kernel32")]
    extern "system" {
        fn SetConsoleTitleW(title: *const u16) -> i32;
    }
    let wide: Vec<u16> = title.encode_utf16().chain(std::iter::once(0)).collect();
    // SAFETY: `wide` is a NUL-terminated UTF-16 string that outlives the call.
    unsafe {
        SetConsoleTitleW(wide.as_ptr());
    }
}

#[cfg(not(windows))]
fn set_window_title(_title: &str) {}

/// Started by double-click, the console would close before an error can be read.
fn fail(code: u8) -> ExitCode {
    if io::stdin().is_terminal() && io::stdout().is_terminal() {
        print!("{}", close_prompt(ui_lang()));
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

    let lang = ui_lang();
    let exe = env::current_exe().unwrap_or_default();
    if in_archive_preview(&exe) {
        eprintln!("[HearShape] {}", extract_first(lang));
        return fail(2);
    }
    if !app_py.is_file() {
        let advice = if started_from_temp_copy(&exe) { extract_first(lang) } else { keep_in_folder(lang) };
        eprintln!("[HearShape] {advice}");
        eprintln!("[HearShape] app.py was not found next to {}.", exe.display());
        return fail(2);
    }
    set_window_title(window_title(lang));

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
    println!("{}", running_note(lang));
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
    fn finds_the_app_beside_the_exe_or_in_the_portable_app_folder() {
        let tmp = env::temp_dir().join(format!("hearshape_launcher_layout_{}", std::process::id()));
        let _ = fs::remove_dir_all(&tmp);
        let top = tmp.join("HearShape-v1");
        fs::create_dir_all(top.join("app")).unwrap();
        assert_eq!(app_dir_near(&top), None, "HearShape.exe copied away from the app finds nothing");
        fs::write(top.join("app").join("app.py"), "").unwrap();
        assert_eq!(app_dir_near(&top), Some(top.join("app")), "portable ZIP: HearShape.exe + app\\");
        fs::write(top.join("app.py"), "").unwrap();
        assert_eq!(app_dir_near(&top), Some(top.clone()), "installer and source tree: app.py beside the exe");
        let _ = fs::remove_dir_all(&tmp);
    }

    #[test]
    fn an_exe_run_from_an_archive_preview_is_recognised() {
        let zip_preview = env::temp_dir().join("Temp1_HearShape-v1-portable.zip").join("HearShape-v1").join("HearShape.exe");
        assert!(started_from_temp_copy(&zip_preview));
        assert!(!started_from_temp_copy(Path::new(r"C:\Users\someone\Downloads\HearShape-v1\HearShape.exe")));
    }

    #[test]
    fn an_archive_tool_unpacking_into_temp_is_recognised_even_with_the_app_beside_it() {
        let tmp = env::temp_dir();
        for preview in ["Temp1_HearShape-v1-portable.zip", "Temp12_x.zip", "7zO8C3A1B2F", "Rar$EXa1234.5678"] {
            let exe = tmp.join(preview).join("HearShape-v1").join("HearShape.exe");
            assert!(in_archive_preview(&exe), "{preview}");
        }
        // A folder of one's own under %TEMP% (a test build, an unpacked copy) is not an archive preview.
        assert!(!in_archive_preview(&tmp.join("hearshape_build").join("HearShape-v1").join("HearShape.exe")));
        assert!(!in_archive_preview(Path::new(r"C:\Users\someone\Downloads\Temp1_x.zip\HearShape.exe")));
    }

    #[test]
    fn the_close_prompt_speaks_the_same_language_as_the_advice() {
        assert_eq!(close_prompt(Lang::En), "Press Enter to close...");
        assert!(close_prompt(Lang::Ru).contains("Enter"));
        assert_ne!(close_prompt(Lang::Ru), close_prompt(Lang::En));
        assert_ne!(close_prompt(Lang::Ja), close_prompt(Lang::En));
    }

    #[test]
    fn launcher_messages_follow_the_windows_display_language() {
        assert_eq!(lang_from_langid(0x0419), Lang::Ru);
        assert_eq!(lang_from_langid(0x0412), Lang::Ko);
        assert_eq!(lang_from_langid(0x0411), Lang::Ja);
        assert_eq!(lang_from_langid(0x0804), Lang::Zh);
        assert_eq!(lang_from_langid(0x0409), Lang::En);
        assert_eq!(lang_from_langid(0x0407), Lang::En, "languages without a translation get English");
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
