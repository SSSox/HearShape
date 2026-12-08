use std::env;
use std::fs;
use std::path::PathBuf;

fn main() {
    println!("cargo:rerun-if-env-changed=HEARSHAPE_EMBED_ZIP");
    let out_dir = PathBuf::from(env::var("OUT_DIR").expect("OUT_DIR missing"));
    let dest = out_dir.join("payload.zip");
    if let Ok(zip_path) = env::var("HEARSHAPE_EMBED_ZIP") {
        let src = PathBuf::from(&zip_path);
        println!("cargo:rerun-if-changed={}", src.display());
        fs::copy(&src, &dest).expect("Failed to copy HEARSHAPE_EMBED_ZIP into OUT_DIR");
    } else {
        fs::write(&dest, b"").expect("Failed to create empty payload stub");
    }
}
