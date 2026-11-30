# Build and install CarrierSchedulePC

## Install on another Windows PC

1. Extract the release ZIP to a writable folder (for example, `C:\CarrierSchedulePC`).
2. Run `install_requirements.bat` once. It installs Python 3.12 if needed, installs the exact direct package versions listed in `requirements.txt`, and installs Playwright Chromium. Internet access is required.
3. Run `Schedule_GUI.pyw`. You can also use `Schedule_GUI.exe` if it is included in the build output.

`requirements.txt` pins the direct Python dependencies used by the scripts. Their transitive dependencies are resolved by pip, so this is not a complete lockfile of every transitive package. To reproduce an entire environment byte-for-byte, generate and test a full lockfile in a dedicated Python 3.12 environment.

## Build the GUI distribution

On a Windows build machine with Python 3 and internet access, run `build_exe.bat`. It creates `dist\CarrierSchedulePC`, containing `Schedule_GUI.exe`, the carrier scripts, workbooks, and setup files. Distribute that folder as a ZIP; do not include local profile, cookie, log, raw-data, or backup folders.

**Important:** `Schedule_GUI.exe` is only a frozen GUI launcher, not a fully standalone application. The carrier scripts are separate Python files and are launched by the GUI using the installed Python interpreter. The target PC must run `install_requirements.bat` first. The Playwright browser, Chrome where needed, and network access are external requirements; this build does not bundle them.

## Clear browser cache

Run `clean_cache.bat` from the directory containing the profiles, or pass the work-folder path as its first argument. It defaults to the script's own directory, removes only named browser cache directories, and does not delete cookies or sessions. Close browser windows opened by the scripts first.
