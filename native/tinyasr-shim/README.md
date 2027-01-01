# tinyasr-shim

Persistent JSON-lines STT server linking the pinned upstream
tinyasr staticlib (github.com/dkaraush/tinyasr commit 82df8aaa,
Apache-2.0; build from GitHub, not crates.io). No prebuilt
Windows binary exists upstream, so the installer/CI builds it:

    git clone https://github.com/dkaraush/tinyasr
    cd tinyasr && git checkout 82df8aaa
    cargo build --release --features c-api
    # Linux/macOS:
    cc -O2 -I include ../tinyasr_shim.c \
       target/release/libtinyasr.a -lpthread -ldl -lm \
       -o tinyasr-shim
    # Windows (MSVC, x86_64-pc-windows-msvc target):
    cargo build --release --features c-api \
       --target x86_64-pc-windows-msvc
    cl /O2 /I include ..\tinyasr_shim.c ^
       target\x86_64-pc-windows-msvc\release\tinyasr.lib ^
       ws2_32.lib userenv.lib bcrypt.lib ntdll.lib ^
       /Fe:tinyasr-shim.exe

Install to models/tinyasr/tinyasr-shim(.exe). Language packs
(en-ru-uk, hi-mr-ur) are consent downloads in the onboarding
manifest, never bundled. Windows target compiles in VM cross
check (x86_64-pc-windows-gnu cargo check, 2027-01-01); a real
Windows build/run is still owed before voice ships.
